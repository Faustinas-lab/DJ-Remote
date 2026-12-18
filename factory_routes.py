"""Generate a virtual DDJ-FLX6 profile from the locally installed rekordbox."""
import csv, io, re, sys, time
from pathlib import Path
BUILD='0.1 Beta'
DEVICE='DJ Remote Bridge'
FILE='DJ-Remote-Bridge.csv'
FACTORY_MAP='DDJ-FLX6.midi.csv'
RESOURCE_DIR=Path('/Applications/rekordbox 7/rekordbox.app/Contents/Resources/MidiMappings')
USER_DIRS=(Path.home()/'Library/Application Support/Pioneer/rekordbox6/MidiMappings',
           Path.home()/'Library/Application Support/Pioneer/rekordbox/MidiMappings')
HEX=re.compile(r'^[89ABCDEF][0-9A-F]{3}$')
def read_csv(path):
    with open(path,encoding='utf-8-sig',newline='') as f:return list(csv.reader(f))
def canonical(row):
    return [*row[:15],*(['']*max(0,15-len(row)))]
def code(row,deck,offset=3):
    root, part=row[offset],row[offset+deck+1]
    result=part if len(part)==4 else (root[0]+format(int(part),'X')+root[2:] if len(part)<=2 and part.isdecimal() and len(root)==4 and int(part)<16 else root if not any(row[offset+1:offset+5]) or not part else '')
    if not part and any(row[offset+1:offset+5]):result=''
    return result.upper() if HEX.fullmatch(result.upper()) and not result.upper().startswith('F') else ''
def serial(rows):
    f=io.StringIO(newline='');csv.writer(f,lineterminator='\r\n').writerows(rows);return f.getvalue().encode()
class Mapping:
 def __init__(self,factory=None,custom=None,user_dirs=None,*,profile_rows=None):
    raw=read_csv(factory) if profile_rows is None else profile_rows
    if profile_rows is None and raw[0][:3]!=['@file','1','DDJ-FLX6']:raise ValueError('Tai ne gamyklinis DDJ-FLX6 žemėlapis.')
    self.rows=[canonical(r) for r in raw[1:] if r and r[0] and (r[0]=='#name' or not r[0].startswith('#'))]
    self.user_dirs=USER_DIRS if user_dirs is None else user_dirs
    self.routes={}
    self.feedback={}
    self._saved_at=0
    self._saved={}
    self._last={}
    # Preserve the physical device as-is. Put personalized stems at distinct,
    # virtual-only note addresses so they don't collide with ordinary Beat Jump.
    cc={r[0]:canonical(r) for r in read_csv(custom)[1:] if r and r[0]} if custom and custom.is_file() else {}
    stems={'Vocal':'ActivePartVocal','Instrumental':'ActivePartInst','Drums':'ActivePartDrums','Bass':'ActivePartBass'}
    used={code(r,d,o) for r in self.rows for d in range(4) for o in (3,8)}
    for j,(label,ident) in enumerate(stems.items()):
        r=cc.get(ident)
        if not r:continue
        wires=[f'9F{0x60+j*4+d:02X}' for d in range(4)]
        if any(c in used for c in wires): raise ValueError('Pasirinkti „Stems“ adresai jau užimti.')
        r[3:13]=['',*wires,'',*wires]
        self.rows.append(r)
        self.alias('Stem '+label,ident)
    for label,ident in stems.items():
        if 'Stem '+label not in self.routes:self.alias('Stem '+label,ident)
    self.stems=all('Stem '+k in self.routes for k in stems)
    def aliases(items):
        for action,key in items.items():
            name,_,fn=key.partition('|');self.alias(action,name,fn)
    aliases({
      'Play/Pause':'PlayPause|PlayPause','Cue':'Cue','Jump Track Start':'JumpToTrackStart','Sync':'Sync','Master':'Master','Tempo Range':'TempoRange',
      'Loop In':'LoopIn','Loop Out':'LoopOut','Loop':'ReloopExit','Active Loop':'ActiveLoop','Loop /2':'LoopHalf','Loop ×2':'LoopDouble','Loop 4 Beats':'4BeatLoopLongPress',
      'Memory':'Memory','Memory Delete':'Delete','Memory Previous':'Parameter1Left_HotCue','Memory Next':'Parameter1Right_HotCue',
      'Jog Cutter':'JogCutterMode','Vinyl':'Vinyl','Jog Touch':'JogTouch|JogTouch','Jog Touch Search':'JogTouch|JogTouch+Shift',
      'Jog scratch':'JogScratch','Jog pitch':'JogPitchBend','Jog wheel':'WheelPitchBend','Jog search':'JogSearch',
      'Load':'Load','Browse ↑':'Browse','Browse ↓':'Browse','Browse Enter':'Forward','Browse Back':'Back',
      'View':'SwitchActiveWindow','Tag Track':'AddToTagList','Related Tracks':'RelatedTracks',
      'Trim':'Gain','High':'EQHigh','Mid':'EQMid','Low':'EQLow','Tempo':'TempoSlider|TempoSlider','Volume':'ChannelFader','Crossfader':'CrossFader',
      'Headphone Cue':'HeadphoneCue','Tap Deck BPM':'TapBpm','Deck4/Sampler':'SamplerRoutingSwitch',
    })
    for d,ident in enumerate(('CFXParameterCH1','CFXParameterCH2','CFXParameterCH3','CFXParameterCH4')):
        self.alias(f'Filter {d+1}',ident)
    for pos in range(2):
        bank=pos+1;suffix=' bank 2' if pos else ''
        for action,ident in {'FX beat −':'BeatDown','FX beat +':'BeatUp','FX BPM Auto':'AutoBeat','FX BPM Tap':'TapBeat','Release FX':'ReleaseFXOn'}.items():
            self.alias(action+suffix,f'FX{bank}{ident}')
        for d in ('1','2','3','4','Master'):
            self.alias('FX channel '+d+suffix, f'FX{bank}Assign.'+('MASTER' if d=='Master' else 'CH'+d))
        for slot in range(1,4):
            k=pos*3+slot
            self.alias(f'FX target {k}',f'Fx{bank}-{slot}_BeatTarget')
            self.alias('FX' if k==1 else f'FX on slot {k}',f'FX{bank}-{slot}On')
            self.alias('FX depth' if k==1 else f'FX depth slot {k}',f'FX{bank}-{slot}')
        for command,fn in {'Next':'SelectUp','Previous':'SelectDown','Toggle':'On','Abort':'Abort','amount':''}.items():
            if fn:self.alias(f'Merge {command} {bank}',f'MFX{bank}{fn}')
            else:
                r=next((x for x in self.rows if x[0]==f'MFX{bank}'),None)
                if r:self.routes[f'Merge amount {bank}']=r
    for mode,ident in {'Hot Cue':'HotCue','Beat Jump':'BeatJump','Sampler':'Sampler','Pad FX':'PadFx1','Beat Loop':'BeatLoop','Keyboard':'Keyboard','Sample Scratch':'SampleScratch','Key Shift':'KeyShift'}.items():
        self.alias('Mode '+mode,ident)
        for i in range(1,9):
            action=f'Hot Cue {"ABCDEFGH"[i-1]}' if mode=='Hot Cue' else f'{mode} {i}'
            self.alias(action,f'PAD{i}_{ident}')
            if mode=='Hot Cue':self.alias('Hot Cue Delete '+"ABCDEFGH"[i-1],f'PAD{i}_HotCue+Shift')
            if mode=='Sampler':self.alias(f'Sampler Stop {i}',f'PAD{i}_Sampler+Shift')
            if mode=='Pad FX':self.alias(f'Pad FX {i+8}',f'PAD{i+8}_PadFx1')
    self.alias('Beat Jump Size Down','Parameter2Left_BeatJump')
    self.alias('Beat Jump Size Up','Parameter2Right_BeatJump')
    self.alias('Keyboard Down','Parameter1Left_Keyboard');self.alias('Keyboard Up','Parameter1Right_Keyboard')
    self.alias('Key Shift Down','Parameter1Left_KeyShift');self.alias('Key Shift Up','Parameter1Right_KeyShift')
    self.alias('Active Stem Deck','Stems')
    if 'Active Stem Deck' not in self.routes and 'Stems' in cc:
        r=cc['Stems'];wires=[f'9F{0x70+d:02X}' for d in range(4)]
        if any(c in used for c in wires):raise ValueError('„Stems“ režimo MIDI adresai jau užimti.')
        r[3:13]=['',*wires,'',*wires];self.rows.append(r)
        self.alias('Active Stem Deck','Stems')
    self._populate_feedback()
    required=('Play/Pause','Loop','Hot Cue A','Beat Jump 5','Sampler 1','Pad FX 1','Jog scratch','FX BPM Auto')
    if profile_rows is None and any(n not in self.routes for n in required):raise ValueError('Gamyklinio DDJ-FLX6 failo formatas neatpažintas.')
 def alias(self,action,name,fn=''):
    r=next((x for x in self.rows if x[0]==name and (not fn or x[1]==fn)),None)
    if r:self.routes[action]=r
 def _populate_feedback(self):
    for action,r in self.routes.items():
        global_code=not any(r[9:13])
        for deck in range(1 if global_code else 4):
            out=code(r,deck,8)
            if not out:continue
            if action=='Play/Pause': name=action
            elif action.startswith('Mode '):name='LED:'+action[5:]
            elif re.match(r'^(Hot Cue [A-H]|Sampler [1-8]|Beat Jump [1-8]|Pad FX [1-8]|Stem .+|Loop In|Loop Out|Cue|Sync|Master|Headphone Cue|FX|FX on slot [2-6])$',action):name='LED:'+action
            else:continue
            self.feedback[out]=f'{deck}/{name}'
 def csv(self):return serial([['@file','1',DEVICE],*self.rows])
 def resolve(self,name,deck):
    if name=='Filter':name=f'Filter {deck+1}'
    if name.startswith('Merge '):name+=f' {deck%2+1}'
    if name not in self.routes:raise ValueError(f'Gamykliniame žemėlapyje komandos nėra: {name}')
    r=self.routes[name]; wire=code(r,deck)
    if not wire:raise ValueError(f'Nėra MIDI priskyrimo: {name} (Deck {deck+1})')
    return r,tuple(bytes.fromhex(wire))
 def saved_profile(self,force=False):
    if not force and time.monotonic()-self._saved_at<2:return self._saved
    self._saved_at=time.monotonic(); candidates=[p/(DEVICE+'.midi.csv') for p in self.user_dirs]
    p=next((q for q in candidates if q.is_file()),None)
    try: rows=[canonical(r) for r in read_csv(p) if r and r[0] and not r[0].startswith(('#','@'))] if p else []
    except (OSError,ValueError):rows=[]
    by_key={}
    for row in rows:
        by_key.setdefault(tuple(row[:3]),[]).append(row)
    checks={'Play':'Play/Pause','Hot Cue':'Hot Cue A','Beat Jump':'Beat Jump 5','Sampler':'Sampler 1',
            'Pad FX':'Pad FX 1','Pad FX P1':'Pad FX 1','Pad FX P8':'Pad FX 8','Kilpa':'Loop',
            'Beat FX Auto':'FX BPM Auto','Beat FX On':'FX','Beat FX Depth':'FX depth',
            'Beat FX Channel 1':'FX channel 1','Beat FX Channel Master':'FX channel Master',
            'Beat FX 2 On':'FX on slot 4','Beat FX 2 Depth':'FX depth slot 4',
            'Beat FX 2 Channel 1':'FX channel 1 bank 2','Release FX':'Release FX',
            'Release FX 2':'Release FX bank 2','Scratch':'Jog scratch','Merge FX':'Merge Toggle 1'}
    def check(action):
        src=self.routes.get(action)
        expected={}
        if src:
            for d in range(1 if not any(src[4:8]) else 4):
                wire=code(src,d)
                if wire:expected[d+1]=wire
        matching=[d for d,wire in expected.items() if any(code(row,d-1)==wire for row in by_key.get(tuple(src[:3]),()))]
        return dict(expected=list(expected),matched=matching,global_route=bool(src and not any(src[4:8])))
    coverage={label:check(action) for label,action in checks.items()}
    matches={label:bool(v['expected']) and v['matched']==v['expected'] for label,v in coverage.items()}
    all_coverage=[check(action) for action in self.routes]
    expected=sum(len(v['expected']) for v in all_coverage)
    matched=sum(len(v['matched']) for v in all_coverage)
    self._saved={'rows':len(rows),'expected':len(self.rows)-1,'checks':matches,'coverage':coverage,
                 'recognized_assignments':expected,'matched_assignments':matched,'audio_verified':False,
                 'state':'saved' if expected and matched==expected else 'partial' if rows else 'missing'}
    return self._saved

def installed_mapping():
    versions=[RESOURCE_DIR/'DDJ-FLX6.midi.csv',Path('/Applications/rekordbox.app/Contents/Resources/MidiMappings')/FACTORY_MAP,
              *Path('/Applications').glob('rekordbox */rekordbox.app/Contents/Resources/MidiMappings/DDJ-FLX6.midi.csv')]
    factory=next((p for p in versions if p.is_file()),None)
    if not factory: raise FileNotFoundError('Nerastas „rekordbox“ gamyklinis DDJ-FLX6 profilis. Patikrink, ar „rekordbox 7“ įdiegtas Applications aplanke.')
    custom=next((p/FACTORY_MAP for p in USER_DIRS if (p/FACTORY_MAP).is_file()),None)
    return Mapping(factory,custom)
if __name__=='__main__':
    m=installed_mapping()
    if '--check' in sys.argv:
        info=m.saved_profile(); print(f'{DEVICE}: {info["rows"]} išsaugotų eilučių.')
        for name,ok in info['checks'].items():print(('✓ ' if ok else '· ')+name)
        print('Tai failo, ne gyvos muzikos reakcijos patikra.')
    else:
        p=Path(__file__).with_name(FILE);p.write_bytes(m.csv());print(f'Sukurtas {p.name}.')
