"""Local rekordbox touch surface for macOS."""
import errno
import argparse
import json
import math
import secrets
import subprocess
import sys
import tempfile
import threading
import time

DECK_DISPLAY = False
DECK_LAST_INTEREST = 0.0
DECK_VALUE_KEYS = ('0/Track Title','0/Deck BPM','1/Track Title','1/Deck BPM')
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
from factory_routes import BUILD, DEVICE, FILE as PROFILE_FILE, installed_mapping
from portable_profiles import Registry, MAX_JSON
PROFILES=None
FACTORY=None
FACTORY_BYTES=b''
HELD_FACTORY=set()
PAD_FACTORY=set()
MIDI_DEVICE=DEVICE

TOKEN = secrets.token_urlsafe(24)
LOCK = threading.Lock()
FX_HELD = {}
PAD_DOWN = {}
PAD_RELEASE = set()
MIN_PAD_HOLD = .075
FX_LEASE = 3.1
CLICK_LOCK = threading.Lock()
CAPTURE_LOCK = threading.Lock()
CAPTURE_CACHE = None
EVENT_SLOTS = threading.BoundedSemaphore(8)
EVENT_MIN_INTERVAL = 1 / 55
EVENT_HEARTBEAT = 10
METER_TIMEOUT = 0.65

BUTTONS = ['Play/Pause','Cue','Sync','Loop','Loop /2','Loop ×2','FX','Headphone Cue'] + ['Hot Cue '+c for c in 'ABCDEFGH'] + ['Load','Browse ↑','Browse ↓','Jog −','Jog +']
SLIDERS = ['Trim','High','Mid','Low','Filter','Volume','Tempo','Crossfader']
BUTTONS += ['Loop In','Loop Out','Memory','Jog Cutter','Master','FX select','FX channel','FX beat −','FX beat +'] + [mode+' '+str(i) for mode in ('Sampler','Beat Jump','Pad FX') for i in range(1,9)]
# Append-only: the virtual Learn map is independent of native hardware MIDI.
BUTTONS += ['Mode Hot Cue','Mode Pad FX','Mode Beat Jump','Mode Sampler','Release FX']
BUTTONS += ['Stem Vocal','Stem Instrumental','Stem Drums','Stem Bass']
BUTTONS += ['Loop 4 Beats', 'Merge Previous', 'Merge Next', 'Merge Toggle', 'Merge Abort']
JOG_CC = {'scratch':0x22, 'pitch':0x23, 'wheel':0x21, 'search':0x29}
KEYBOARD_FALLBACK = False
KEYBOARD_KEYS = [
    {'Jog −':13,'Jog +':14,'Loop In':2,'Loop Out':3,'Loop':5,'Loop /2':2,'Loop ×2':5},
    {'Jog −':32,'Jog +':34,'Loop In':40,'Loop Out':37,'Loop':41,'Loop /2':40,'Loop ×2':41},
]
FX_CHOICES = {'FX channel 1':0x1C,'FX channel 2':0x1D,'FX channel 3':0x1E,'FX channel 4':0x1F,'FX channel Master':0x14,
              'FX target 1':0x70,'FX target 2':0x71,'FX target 3':0x72}
BUTTONS += list(FX_CHOICES)
MERGE_NOTES = {'Merge Previous':0x30, 'Merge Next':0x2F, 'Merge Toggle':0x2E, 'Merge Abort':0x31}
SLIDERS += ['Merge amount','Master level','Booth level','FX depth']
BUTTONS += ['Memory Delete','Memory Previous','Memory Next','FX BPM Auto','FX BPM Tap','FX Previous','FX Channel Previous']
BUTTONS += ['Hot Cue Delete '+c for c in 'ABCDEFGH']
GLOBAL_SLIDERS = {'Master level','Booth level','FX depth','Crossfader'}
RELEASE_STATUS, RELEASE_NOTE = 0x90, 36 + BUTTONS.index('Release FX')

def tempo_midi(value):
    # Both sides keep 64 fixed, independent of fader direction.
    return round(127-63*value/64) if value<=64 else round(64-64*(value-64)/63)
demo = '--demo' in sys.argv
feedback = {}
feedback_lock = threading.RLock()
feedback_condition = threading.Condition(feedback_lock)
feedback_version = 0

def feedback_changed():
    global feedback_version
    feedback_version += 1
    feedback_condition.notify_all()

meter_times = {}
physical = {}
physical_source = None

def snapshot():
    with feedback_lock:
        now = time.monotonic()
        result = {**physical, **feedback}
        for key in physical:
            if key not in feedback:
                continue
            # A physical movement and app feedback both describe the same
            # slider. If present, the newest signal takes precedence.
            if control_times.get(('physical', key), 0) > control_times.get(('feedback', key), 0):
                result[key] = physical[key]
        for key, stamp in meter_times.items():
            if now - stamp >= METER_TIMEOUT:
                result[key] = 0
        return result

control_times = {}
# Pioneer DDJ-FLX6 List of MIDI messages, sections 1, 3 and 5:
# https://www.pioneerdj.com/-/media/pioneerdj/software-info/controller/ddj-flx6/ddj-flx6_midi_message_list_e1.pdf/
PAD_MODES = {0x1B:'Hot Cue', 0x1E:'Pad FX', 0x20:'Beat Jump', 0x22:'Sampler'}
OBSERVED_BUTTONS = {0x0B:'Play/Pause', 0x0C:'Cue', 0x54:'Headphone Cue'}


def receive_physical(event, _):
    message, _delta = event
    if len(message) != 3:
        return
    status, number, value = message
    deck, kind = status & 15, status & 240
    name = None
    if status in (0x94, 0x95) and value == 0x7F:
        effect_channel = {0x1C:'CH 1', 0x1D:'CH 2', 0x1E:'CH 3', 0x1F:'CH 4', 0x14:'MST'}.get(number)
        fx_button = {0x06:'FX beat −', 0x07:'FX beat +', 0x43:'Release FX', 0x47:'FX', 0x48:'FX', 0x49:'FX'}.get(number)
        if effect_channel or fx_button:
            with feedback_lock:
                if effect_channel: physical['0/Observed FX Channel'] = effect_channel
                if fx_button:
                    key = f'0/Observed Press:{fx_button}'
                    physical[key] = physical.get(key, 0) + 1
                feedback_changed()
            return
    if status in (0xB4, 0xB5) and number in (0x02, 0x04, 0x06) and 0 <= value <= 127:
        with feedback_lock:
            physical['0/FX depth'] = value
            control_times[('physical', '0/FX depth')] = time.monotonic()
            feedback_changed()
        return
    if deck < 4 and kind == 0xB0 and number in (0x21,0x22,0x23) and 0 <= value <= 127:
        key = f'{deck}/Jog Touch Angle'
        with feedback_lock:
            # MIDI is a relative difference count, not a physical angle;
            # represent it with a visual sensitivity of 2° per count.
            physical[key] = (physical.get(key, 0) + (value - 0x40) * 2) % 360
            feedback_changed()
        return
    if deck < 4 and kind == 0x90 and 0 < value <= 127:
        with feedback_lock:
            if number in PAD_MODES:
                physical[f'{deck}/Observed Pad Mode'] = PAD_MODES[number]
            elif number in OBSERVED_BUTTONS:
                key = f'{deck}/Observed Press:{OBSERVED_BUTTONS[number]}'
                physical[key] = physical.get(key, 0) + 1
            feedback_changed()
        return
    if kind == 0xB0 and deck < 4:
        name = {0x04:'Trim',0x07:'High',0x0B:'Mid',0x0F:'Low',0x13:'Volume',0x00:'Tempo'}.get(number)
    elif status == 0xB6:
        if 0x17 <= number <= 0x1A:
            deck, name = number - 0x17, 'Filter'
        else:
            deck = 0
            name = {0x08:'Master level',0x09:'Booth level',0x1F:'Crossfader'}.get(number)
    if name and 0 <= value <= 127:
        key = f'{deck}/{name}'
        with feedback_lock:
            physical[key] = tempo_midi(value) if name=='Tempo' else value
            control_times[('physical', key)] = time.monotonic()
            feedback_changed()

STEM_NOTES = {'Stem Vocal':0x20, 'Stem Instrumental':0x21, 'Stem Drums':0x23, 'Stem Bass':0x22}
STEM_CHANNELS = (7,9,11,13)

def receive_midi(event, _):
    message, _delta = event
    if len(message) != 3:
        return
    status, number, value = message
    deck, kind = status & 15, status & 240
    if status == 0xBB and 0 <= number < 4 and 0 <= value <= 0x48:
        with feedback_lock:
            feedback[f'{number}/Jog Position'] = value
            feedback_changed()
        return
    if status in (0xB4, 0xB5) and number == 0x64:
        beat = {3:'¼',4:'½',5:'1',6:'2',7:'4',8:'8',9:'16',10:'32'}.get(value)
        if beat:
            with feedback_lock:
                feedback['0/FX Beat Display'] = beat
                feedback_changed()
        return
    if FACTORY is not None and kind in (0x80,0x90):
        mapped=FACTORY.feedback.get(f'{0x90+deck:02X}{number:02X}')
        if mapped:
            with feedback_lock:
                feedback[mapped]=value if kind==0x90 else 0
                control_times[('feedback',mapped)]=time.monotonic()
                feedback_changed()
            return
    if FACTORY is not None and status==0x9F and 4<=number<=7:
        with feedback_lock:
            feedback[f'{number-4}/Loop Active']=value
            feedback_changed()
        return
    if kind in (0x80,0x90) and deck in STEM_CHANNELS and 0x10<=number<=0x17:
        with feedback_lock:
            feedback[f'{STEM_CHANNELS.index(deck)}/LED:Pad FX {number-0x0F}'] = value if kind==0x90 else 0
            feedback_changed()
        return
    if kind in (0x80,0x90) and deck in STEM_CHANNELS and number in STEM_NOTES.values():
        stem = next(name for name, note in STEM_NOTES.items() if note == number)
        with feedback_lock:
            feedback[f'{STEM_CHANNELS.index(deck)}/LED:{stem}'] = value if kind == 0x90 else 0
            feedback_changed()
        return
    if deck > 3:
        return
    if kind == 0xB0 and number == 0x02 and 0 <= value <= 127:
        key = f'{deck}/Meter'
        with feedback_lock:
            feedback[key] = value
            meter_times[key] = time.monotonic()
            feedback_changed()
        return
    if kind in (0x80, 0x90) and number in PAD_MODES:
        name = 'LED:' + PAD_MODES[number]
        value = value if kind == 0x90 else 0
    elif kind in (0x80, 0x90) and number in (0x0B, 0x0C):
        name = 'Play/Pause' if number == 0x0B else 'LED:Cue'
        value = value if kind == 0x90 else 0
    elif kind == 176 and 16 <= number < 16 + len(SLIDERS):
        name = SLIDERS[number-16]
        if name=='Tempo': value=tempo_midi(value)
    elif kind in (128,144) and 36 <= number < 36+len(BUTTONS):
        control=BUTTONS[number-36]
        name = 'Play/Pause' if number == 36 else 'LED:'+control.removeprefix('Mode ')
        value = value if kind == 144 else 0
    else:
        return
    with feedback_lock:
        key = f'{deck}/{name}'
        feedback[key] = value
        control_times[('feedback', key)] = time.monotonic()
        feedback_changed()

midi = None
Q = None

def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('Netinkama valdiklio reikšmė')
    return value

def native_packets(data):
    deck=integer(data['deck'],0,3)
    name=data['control']
    if not isinstance(name,str):raise ValueError('Neteisinga komanda')
    if name=='Jog Relative':
        v=integer(data.get('value'),-252,252)
        mode=data.get('mode','scratch')
        if not isinstance(mode,str) or mode not in JOG_CC:raise ValueError('Neatpažintas jog režimas')
        r,(st,cc)=FACTORY.resolve('Jog '+mode,deck)
        out=[]
        while v:
            step=min(63,max(-63,v));out.append([st,cc,64+step]);v-=step
        return out
    r,(st,note)=FACTORY.resolve(name,deck)
    if name in ('Browse ↑','Browse ↓'):
        return [[st,note,127 if name.endswith('↑') else 1]]
    kind=r[2]
    if kind=='KnobSliderHiRes':
        v=integer(data.get('value'),0,127)
        if name=='Tempo':v=tempo_midi(v)
        return [[st,note,v],[st,note+32,0]] if note<96 else [[st,note,v]]
    if kind in ('RotaryAsKnob','Value'):
        return [[st,note,integer(data.get('value'),0,127)]]
    if name.startswith(('Pad FX ','Release FX','Jog Touch')):
        v=integer(data.get('value'),0,1)
        return [[st,note,127 if v else 0]]
    return [[st,note,127],[st,note,0]]

def packets(data):
    if FACTORY is not None:return native_packets(data)
    deck = integer(data['deck'], 0, 3)
    name = data['control']
    if name == 'Jog Touch':
        value = integer(data['value'],0,1)
        return [[0x90+deck,0x36,0x7F if value else 0]]
    if name == 'Jog Relative':
        value = integer(data['value'],-252,252)
        mode = data.get('mode','scratch')
        if not isinstance(mode, str) or mode not in JOG_CC:
            raise ValueError('Neatpažintas jog režimas')
        result=[]
        while value:
            step = min(63, max(-63,value))
            result.append([0xB0+deck,JOG_CC[mode],0x40+step])
            value -= step
        return result
    if name.startswith('FX on slot ') or name.startswith('FX depth slot '):
        index=integer(int(name.rsplit(' ',1)[1]),2,6)-1
        bank,slot=divmod(index,3)
        if name.startswith('FX on'):
            return [[0x94+bank,0x47+slot,127],[0x94+bank,0x47+slot,0]]
        v=integer(data['value'],0,127)
        cc=2+2*slot
        return [[0xB4+bank,cc,v],[0xB4+bank,cc+0x20,0]]
    bank=1 if name.endswith(' bank 2') else 0
    base=name.removesuffix(' bank 2')
    if base in FX_CHOICES:
        code = FX_CHOICES[base] if base != 'FX target 1' else 36 + BUTTONS.index('FX select')
        status = 0x94+bank if base != 'FX target 1' else 0x90
        return [[status,code,0x7F],[status,code,0]]
    if base.startswith('FX target ') and base.rsplit(' ',1)[-1] in ('4','5','6'):
        code=0x70+int(base[-1])-4
        return [[0x95,code,127],[0x95,code,0]]
    if bank and base in ('FX beat −','FX beat +','FX BPM Auto','FX BPM Tap'):
        code={'FX beat −':0x06,'FX beat +':0x07,'FX BPM Auto':0x08,'FX BPM Tap':0x09}[base]
        return [[0x95,code,127],[0x95,code,0]]
    if name in MERGE_NOTES:
        status = 0x94 + deck % 2
        return [[status,MERGE_NOTES[name],0x7F],[status,MERGE_NOTES[name],0]]
    if name == 'Merge amount':
        status = 0xB4 + deck % 2
        value = integer(data['value'],0,127)
        return [[status,0x08,value],[status,0x28,0]]
    if name in STEM_NOTES:
        status = 0x90 | STEM_CHANNELS[deck]
        return [[status,STEM_NOTES[name],127],[status,STEM_NOTES[name],0]]
    if name in ('Browse ↑','Browse ↓'):
        return [[0xB6,0x40,0x7F if name == 'Browse ↑' else 0x41]]
    if name in ('Release FX','Release FX bank 2'):
        status,note=(RELEASE_STATUS,RELEASE_NOTE) if name=='Release FX' else (0x95,0x43)
        if data.get('value') is not None:
            v=integer(data['value'],0,1)
            return [[status,note,127 if v else 0]]
        return [[status,note,127],[status,note,0]]
    if name in SLIDERS:
        status=0xB0+(0 if name in GLOBAL_SLIDERS else deck)
        cc=16+SLIDERS.index(name)
        value=integer(data['value'],0,127)
        return [[status,cc,tempo_midi(value) if name=='Tempo' else value],[status,cc+0x20,0]]
    if name in tuple(f'Pad FX {i}' for i in range(1,9)):
        status=0x90|STEM_CHANNELS[deck]
        note=0x0F+int(name[-1])
        if data.get('value') is not None:
            held=integer(data['value'],0,1)
            return [[status,note,0x7F if held else 0]]
        return [[status,note,0x7F],[status,note,0]]
    note = 36 + BUTTONS.index(name)
    return [[144+deck,note,127],[128+deck,note,0]]

def batch_packets(data):
    if not isinstance(data, list) or not 1 <= len(data) <= 64:
        raise ValueError('Reikia nuo 1 iki 64 MIDI komandų')
    return [packet for command in data for packet in packets(command)]

def transmit(messages):
    if not midi:
        return
    for status,note,value in messages:
        controlled=((status&0xF0)==0x90 and (status&15) in STEM_CHANNELS and 0x10<=note<=0x17) or (0x90<=status<=0x93 and note==0x36) or (status,note) in ((RELEASE_STATUS,RELEASE_NOTE),(0x95,0x43))
        if FACTORY is not None:controlled=(status,note) in HELD_FACTORY
        if not controlled:
            midi.send_message([status,note,value])
            continue
        key=(status,note)
        is_pad = key in PAD_FACTORY if FACTORY is not None else (
            (status & 0xF0) == 0x90 and (status & 15) in STEM_CHANNELS and 0x10 <= note <= 0x17
        )
        now = time.monotonic()
        if value:
            if key in PAD_RELEASE:
                midi.send_message([status,note,0])
                PAD_RELEASE.discard(key)
                FX_HELD.pop(key,None)
            if key not in FX_HELD:
                midi.send_message([status,note,value])
                if is_pad: PAD_DOWN[key] = now
            FX_HELD[key]=now+FX_LEASE  # renewal does not retrigger
        else:
            minimum = PAD_DOWN.get(key)
            if is_pad and minimum is not None and now < minimum + MIN_PAD_HOLD:
                PAD_RELEASE.add(key)
                FX_HELD[key] = minimum + MIN_PAD_HOLD
            else:
                midi.send_message([status,note,0])
                FX_HELD.pop(key,None)  # keep watchdog recovery if send failed
                PAD_DOWN.pop(key,None)
                PAD_RELEASE.discard(key)

def release_expired_holds(now=None, all_holds=False):
    """Retry failed release packets on the next watchdog tick."""
    if now is None:
        now = time.monotonic()
    with LOCK:
        for (status,note),until in list(FX_HELD.items()):
            if all_holds or now >= until:
                if midi:
                    try:
                        midi.send_message([status,note,0])
                    except RuntimeError:
                        continue
                FX_HELD.pop((status,note),None)
                PAD_DOWN.pop((status,note),None)
                PAD_RELEASE.discard((status,note))

def fx_watchdog():
    while True:
        release_expired_holds()
        time.sleep(.025)

def window():
    if demo:
        raise ValueError('Demo režimas. Gyvam vaizdui paleisk Mac versiją.')
    windows = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly,0)
    candidates = [w for w in windows if str(w.get('kCGWindowOwnerName','')).lower()=='rekordbox'
                  and w['kCGWindowLayer']==0 and w['kCGWindowBounds']['Width']>400]
    if not candidates:
        raise ValueError('Atverk pagrindinį rekordbox langą ir palik jį išskleistą.')
    return max(candidates,key=lambda w:w['kCGWindowBounds']['Width']*w['kCGWindowBounds']['Height'])

def capture():
    w=window()
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'frame.jpg'
        subprocess.run(['/usr/sbin/screencapture','-x','-o','-t','jpg','-l'+str(w['kCGWindowNumber']),str(path)],check=True,timeout=4)
        return path.read_bytes(), str(w['kCGWindowNumber'])

def cached_capture():
    global CAPTURE_CACHE
    with CAPTURE_LOCK:
        now = time.monotonic()
        if CAPTURE_CACHE and now - CAPTURE_CACHE[0] < 0.15:
            return CAPTURE_CACHE[1]
        result = capture()
        CAPTURE_CACHE = (time.monotonic(), result)
        return result

def require_accessibility():
    preflight = getattr(Q, 'CGPreflightPostEventAccess', None)
    if preflight is None:
        preflight = getattr(Q, 'AXIsProcessTrusted', None)
    if preflight is not None and not preflight():
        raise PermissionError('Mac: Privacy & Security → Accessibility → Terminal. Įjunk leidimą, perkrauk Terminalą ir tiltą.')

def press_shortcut(data):
    if not KEYBOARD_FALLBACK or demo:
        raise PermissionError('Paleidžiant tiltą nenurodyta --keyboard-fallback')
    deck = integer(data['deck'],0,1)
    name = data['control']
    key = KEYBOARD_KEYS[deck].get(name)
    if key is None:
        raise ValueError('Nėra numatytojo klavišo šiam veiksmui')
    w = window()
    require_accessibility()
    for down in (True,False):
        event = Q.CGEventCreateKeyboardEvent(None,key,down)
        if name in ('Loop /2','Loop ×2'):
            Q.CGEventSetFlags(event,Q.kCGEventFlagMaskShift)
        Q.CGEventPostToPid(w['kCGWindowOwnerPID'],event)

def deck_display_loop():
    from deck_meta import read_decks
    while True:
        values = {}
        if time.monotonic() - DECK_LAST_INTEREST < 12:
            try:
                jpeg, _window = cached_capture()
                values = read_decks(jpeg)
            except Exception:
                # A hidden/closed window needs no popup or private log.
                pass
        with feedback_lock:
            changed = False
            for key in DECK_VALUE_KEYS:
                if key in values and feedback.get(key) != values[key]:
                    feedback[key] = values[key]
                    changed = True
                elif key not in values and key in feedback:
                    del feedback[key]
                    changed = True
            if changed:
                feedback_changed()
        time.sleep(2)

def click(data):
    w=window()
    require_accessibility()

    if str(w['kCGWindowNumber'])!=data['window']:
        raise ValueError('Langas pasikeitė. Atnaujink vaizdą.')
    bounds=w['kCGWindowBounds']
    xy=[float(data[k]) for k in ('x','y')]
    if not all(math.isfinite(n) and 0<=n<=1 for n in xy):
        raise ValueError('Taškas už lango ribų')
    point=(bounds['X']+xy[0]*bounds['Width'],bounds['Y']+xy[1]*bounds['Height'])
    for count in range(1,integer(data['count'],1,2)+1):
        for kind in (Q.kCGEventLeftMouseDown,Q.kCGEventLeftMouseUp):
            event=Q.CGEventCreateMouseEvent(None,kind,point,Q.kCGMouseButtonLeft)
            Q.CGEventSetIntegerValueField(event,Q.kCGMouseEventClickState,count)
            Q.CGEventPostToPid(w['kCGWindowOwnerPID'],event)
            time.sleep(.015)

def profile_capabilities():
    decks=[[] for _ in range(4)]
    if not FACTORY:
        return decks
    for deck,out in enumerate(decks):
        for name in sorted(FACTORY.routes):
            if name.startswith('Filter '):
                if name!=f'Filter {deck+1}':continue
                name='Filter'
            if name.startswith('Merge '):
                if not name.endswith(f' {deck%2+1}'):continue
                name=name.rsplit(' ',1)[0]
            cmd=name
            if name in ('Jog scratch','Jog pitch','Jog wheel','Jog search'):
                cmd='Jog Relative:'+name[4:]
                try:_,wire=FACTORY.resolve(name,deck)
                except ValueError:continue
            else:
                try:_,wire=FACTORY.resolve(name,deck)
                except ValueError:continue
            if wire[0]&0xF0 in (0x80,0x90,0xB0) and wire[1]<=127:
                out.append(cmd)
    return decks

def install_profile(mapping):
    """Call only under LOCK or before starting worker threads."""
    global FACTORY, FACTORY_BYTES
    FACTORY=mapping
    FACTORY_BYTES=mapping.csv() if mapping else b''
    HELD_FACTORY.clear()
    PAD_FACTORY.clear()
    if mapping:
        for deck in range(4):
            for name in mapping.routes:
                if name.startswith(('Pad FX ','Release FX','Jog Touch')):
                    try:
                        wire=mapping.resolve(name,deck)[1]
                        HELD_FACTORY.add(wire)
                        if name.startswith('Pad FX '): PAD_FACTORY.add(wire)
                    except ValueError:pass

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def log_message(self,*args): pass
    def reply(self,status,body,mime='text/plain; charset=utf-8',extra=None):
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers()
        try: self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError): pass
    def stream_events(self):
        global DECK_LAST_INTEREST
        DECK_LAST_INTEREST = time.monotonic()
        if not EVENT_SLOTS.acquire(blocking=False):
            return self.reply(503,b'Per daug atidarytu srautu')
        try:
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream; charset=utf-8')
            self.send_header('Cache-Control','no-store, no-transform')
            self.send_header('X-Accel-Buffering','no')
            self.end_headers()
            self.connection.settimeout(4)
            last = None
            sent_snapshot = 0.0
            last_write = time.monotonic()
            version = -1
            expiry = float('inf')
            end = last_write + 300
            while time.monotonic() < end:
                with feedback_condition:
                    now = time.monotonic()
                    due = (feedback_version != version or now >= expiry)
                    can_send = now >= sent_snapshot + EVENT_MIN_INTERVAL
                    if due and can_send:
                        version = feedback_version
                        current = snapshot()
                        expiry = min((ts+METER_TIMEOUT for ts in meter_times.values() if ts+METER_TIMEOUT > now), default=float('inf'))
                        send = current != last
                    else:
                        send = False
                    if not send and now < last_write + EVENT_HEARTBEAT:
                        next_time = min(end, last_write+EVENT_HEARTBEAT,
                            sent_snapshot+EVENT_MIN_INTERVAL if due and not can_send else expiry)
                        feedback_condition.wait(max(0, next_time-now))
                        continue
                if send:
                    self.wfile.write(('data: '+json.dumps(current,separators=(',',':'))+'\n\n').encode())
                    last = current
                    sent_snapshot = time.monotonic()
                else:
                    self.wfile.write(b': heartbeat\n\n')
                self.wfile.flush()
                last_write = time.monotonic()
                DECK_LAST_INTEREST = last_write
        except (OSError, TimeoutError):
            pass
        finally:
            EVENT_SLOTS.release()

    def authorized(self):
        return secrets.compare_digest(self.headers.get('X-Session',''),TOKEN)
    def do_GET(self):
        global DECK_LAST_INTEREST
        if self.path=='/':
            return self.reply(200,(ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
        if not self.authorized(): return self.reply(403,b'Sesija negalioja')
        if self.path=='/profiles' and PROFILES is not None:
            with LOCK:
                payload=PROFILES.status()
            return self.reply(200,json.dumps(payload).encode(),'application/json')
        if self.path=='/events':
            return self.stream_events()
        if self.path=='/feedback':
            DECK_LAST_INTEREST = time.monotonic()
            return self.reply(200,json.dumps(snapshot()).encode(),'application/json')
        if self.path=='/profile.csv' and FACTORY is not None:
            return self.reply(200,FACTORY_BYTES,'text/csv; charset=utf-8',{'Content-Disposition':f'attachment; filename="{PROFILE_FILE}"'})
        if self.path=='/profile-capabilities':
            with LOCK:
                payload=dict(active=PROFILES.active if PROFILES else 'default',decks=profile_capabilities())
            return self.reply(200,json.dumps(payload).encode(),'application/json')
        if self.path=='/profile-status':
            with LOCK:
                payload=FACTORY.saved_profile() if FACTORY else dict(state='missing',checks={},coverage={},audio_verified=False)
            return self.reply(200,json.dumps(payload).encode(),'application/json')
        if self.path=='/info':
            return self.reply(200,json.dumps(dict(build=BUILD,midi_device=MIDI_DEVICE,factory=FACTORY is not None,stems=bool(FACTORY and FACTORY.stems),demo=demo,buttons=BUTTONS,sliders=SLIDERS,physical_source=physical_source,events=True,midi_batch=True,sse=True,batch=True,jog_relative=True,keyboard_fallback=KEYBOARD_FALLBACK)).encode(),'application/json')
        if self.path=='/frame':
            try:
                frame,wid=cached_capture()
                return self.reply(200,frame,'image/jpeg',{'X-Window':wid})
            except Exception as e: return self.reply(409,str(e).encode())
        self.reply(404,b'')
    def do_POST(self):
        if not self.authorized(): return self.reply(403,b'Sesija negalioja')
        try:
            limit = MAX_JSON if self.path == '/profiles/import' else 12544 if self.path == '/midi-batch' else 1024
            length=integer(int(self.headers.get('Content-Length',0)),1,limit)
            data=json.loads(self.rfile.read(length))
            if self.path in ('/profiles/import','/profiles/select') and PROFILES is not None:
                if not isinstance(data,dict):
                    raise ValueError('Expected JSON object.')
                with LOCK:
                    if self.path.endswith('/import'):
                        payload=PROFILES.upload(data)
                    else:
                        # Release against old map before changing routes.
                        for st,note in tuple(FX_HELD):
                            if midi:midi.send_message([st,note,0])
                            FX_HELD.pop((st,note),None)
                            PAD_DOWN.pop((st,note),None)
                            PAD_RELEASE.discard((st,note))
                        install_profile(PROFILES.choose(data.get('id')))
                        payload=PROFILES.status()
                return self.reply(200,json.dumps(payload).encode(),'application/json')
            if self.path in ('/midi', '/midi-batch'):
                # Validate the whole request before any MIDI side effect.
                with LOCK:
                    selected=self.headers.get('X-Profile')
                    if selected is not None and selected != (PROFILES.active if PROFILES else 'default'):
                        return self.reply(409,b'Active MIDI profile changed.')
                    if not demo and PROFILES is not None and FACTORY is None:
                        raise ValueError("Select or import a rekordbox MIDI profile first.")
                    messages=batch_packets(data) if self.path == '/midi-batch' else packets(data)
                    transmit(messages)
                return self.reply(200,json.dumps(messages).encode(),'application/json')
            if self.path == '/keys':
                with CLICK_LOCK:
                    press_shortcut(data)
                return self.reply(202,b'Keyboard event posted')
            if self.path == '/click':
                with CLICK_LOCK:
                    click(data)
                return self.reply(202,b'Click event posted')
            self.reply(404,b'')
        except PermissionError as e: self.reply(403,str(e).encode())
        except Exception as e: self.reply(400,str(e).encode())

if __name__=='__main__':
    parser = argparse.ArgumentParser(description='DJ Remote bridge')
    parser.add_argument('--demo', action='store_true')
    parser.add_argument('--bind', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--observe-flx6', action='store_true', help='Read one native FLX6 MIDI source without forwarding messages')
    parser.add_argument('--keyboard-fallback',action='store_true',help='Opt in to targeted official Performance 1 shortcuts')
    parser.add_argument('--deck-display', action='store_true', help='Opt-in local Vision OCR for two calibrated decks')
    parser.add_argument('--profiles-file',type=Path,default=ROOT/'.local-midi-profiles.json',help='Local private settings; never distribute this file')
    args = parser.parse_args()
    DECK_DISPLAY = bool(args.deck_display and not args.demo)
    KEYBOARD_FALLBACK = args.keyboard_fallback
    demo = args.demo
    if not demo and sys.platform != 'darwin':
        parser.error('Gyvas tiltas reikalauja macOS. Praktikai naudok --demo.')
    try:
        server=ThreadingHTTPServer((args.bind,args.port),Handler)
    except OSError as err:
        if err.errno==errno.EADDRINUSE:
            parser.exit(2, f'Prievadas {args.port} jau užimtas. Sustabdyk ankstesnį FLX6 tiltą ir paleisk šį iš naujo.\n')
        raise
    default=None
    if not demo:
        try:
            default=installed_mapping()
        except (OSError,ValueError):
            print('No local FLX6 factory profile. Import a compatible rekordbox MIDI CSV in the browser.',flush=True)
    PROFILES=Registry(args.profiles_file,default)
    install_profile(PROFILES.mapping())
    if not demo:
        import Quartz as Q
        import rtmidi
        if FACTORY:
            print(f'V{BUILD}: choose “{DEVICE}” and import the profile CSV from the browser.',flush=True)
        midi=rtmidi.MidiOut()
        midi.open_virtual_port(MIDI_DEVICE)
        # Give the virtual source and destination a matching name so that
        # apps with name-based port pairing can route output to this device.
        # Keep the older explicit feedback name as a compatibility alias.
        midi_feedback=rtmidi.MidiIn(name=MIDI_DEVICE)
        midi_feedback.open_virtual_port(MIDI_DEVICE)
        midi_feedback.set_callback(receive_midi)
        if args.observe_flx6:
            try:
                hardware = rtmidi.MidiIn()
                ports = [(i, n) for i, n in enumerate(hardware.get_ports()) if 'DDJ-FLX6' in n.upper()]
                if len(ports) != 1:
                    print('Fizinis FLX6 stebėjimas neįjungtas: reikia vieno atpažinto DDJ-FLX6 MIDI prievado.', file=sys.stderr)
                else:
                    hardware.open_port(ports[0][0], 'DJ Remote — FLX6 input')
                    hardware.set_callback(receive_physical)
                    physical_source = ports[0][1]
            except (RuntimeError, ValueError) as err:
                print(f'Fizinio FLX6 stebėjimo nepavyko įjungti: {err}', file=sys.stderr)
    ip='127.0.0.1'
    if not demo and args.bind == '0.0.0.0':
        for interface in ['en0','en1','en2','en3']:
            addr=subprocess.run(['/usr/sbin/ipconfig','getifaddr',interface],capture_output=True,text=True).stdout.strip()
            if addr:
                ip=addr
                break
    if args.bind != '0.0.0.0': ip=args.bind
    url=f'http://{ip}:{server.server_port}/#{TOKEN}'
    print(url,flush=True)
    if not demo:
        import qrcode
        qr=qrcode.QRCode(border=2)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    if not demo:
        threading.Thread(target=fx_watchdog,daemon=True).start()
    if DECK_DISPLAY:
        threading.Thread(target=deck_display_loop, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if not demo:
            release_expired_holds(all_holds=True)
        server.server_close()
