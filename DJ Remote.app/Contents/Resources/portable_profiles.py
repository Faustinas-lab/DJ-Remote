"""Private, local rekordbox controller profile registry."""
import csv
import io
import json
import os
import re
import secrets
from factory_routes import Mapping, canonical, code

MAX_CSV = 256 * 1024
MAX_JSON = 2 * MAX_CSV
MAX_ROWS = 1500
MAX_PROFILES = 12
# Validated as MIDI channel-voice note/CC only; no SysEx or device-address fields.
WIRE = re.compile(r'(?:[89B][0-9A-F][0-7][0-9A-F])\Z', re.I)
ROW_WORD = re.compile(r'[A-Za-z0-9_.+ /()\-]{0,100}\Z')
LIMIT = re.compile(r'[0-9A-Za-z]{24}\Z')

def parse_profile(source, base=None):
    if not isinstance(source, str) or not source or len(source.encode()) > MAX_CSV:
        raise ValueError('CSV too large or missing.')
    try:
        rows=list(csv.reader(io.StringIO(source.removeprefix('\ufeff'), newline=''), strict=True))
    except csv.Error as err:
        raise ValueError('Invalid CSV.') from err
    rows=[r for r in rows if any(r)]
    if not 3 <= len(rows) <= MAX_ROWS or rows[0][:2] != ['@file','1']:
        raise ValueError('Expected rekordbox MIDI export (@file,1).')
    if rows[1][0]!='#name':
        names={'ActivePartVocal':0,'ActivePartInst':1,'ActivePartDrums':2,'ActivePartBass':3,'Stems':4}
        if base is None or rows[0][2:3]!=['DDJ-FLX6'] or any(r[0] not in names for r in rows[1:]) or len({r[0] for r in rows[1:]})!=len(rows)-1:
            raise ValueError('A partial DDJ-FLX6 override needs a local full FLX6 profile.')
        overrides=rows[1:]
        head=base.rows[0]
        if head[0]!='#name':
            raise ValueError('Invalid base profile.')
        used={code(r,d,o) for r in base.rows[1:] for d in range(4) for o in (3,8) if r[0] not in names}
        combined=[r for r in base.rows[1:] if r[0] not in {x[0] for x in overrides}]
        for raw in overrides:
            r=canonical(raw)
            if r[2]!=('Button' if r[0]=='Stems' else 'DdjSxPad') or not any(code(r,d) for d in range(4)):
                raise ValueError('Invalid FLX6 Stems override.')
            # The physical personalized notes can overlap Beat Jump. Keep them intact
            # in rekordbox's physical profile; put the new virtual routes on clean notes.
            wires=[f'9F{0x60+4*names[r[0]]+d:02X}' for d in range(4)]
            if used.intersection(wires):
                raise ValueError('The selected FLX6 base uses the reserved virtual Stems notes.')
            r[3:13]=['',*wires,'',*wires]
            combined.append(r)
        rows=[rows[0],head,*combined]
    if rows[1][:8] != ['#name','function','type','input','deck1','deck2','deck3','deck4']:
        raise ValueError('Unrecognized rekordbox MIDI export header.')
    safe=[['@file','1','Local profile'],canonical(rows[1])]
    for row in rows[2:]:
        if not row[0] or row[0].startswith('#'):
            continue
        if not 8 <= len(row) <= 24:
            raise ValueError('Invalid MIDI row width.')
        r=canonical(row)
        if r[2]=='Parameter' and r[3] in ('FFF1','FFF2','FFF3'):
            continue  # controller metadata, not a MIDI route
        if not r[0] or not all(ROW_WORD.fullmatch(x) for x in r[:3]):
            raise ValueError('Invalid MIDI feature, function or type.')
        for off in (3,8):
            if r[off] and not WIRE.fullmatch(r[off]):
                raise ValueError('Only MIDI note and control-change addresses are supported.')
            if any(x and not WIRE.fullmatch(x) and not (r[off] and x.isascii() and x.isdigit() and len(x)<=2 and int(x)<=15) for x in r[off+1:off+5]):
                raise ValueError('Invalid MIDI deck address.')
        r[14]=''  # do not retain arbitrary comments/export IDs
        if len(r[13]) > 120 or not re.fullmatch(r'[A-Za-z0-9;=.,_+ -]*',r[13]):
            raise ValueError('Invalid MIDI row options.')
        safe.append(r)
    return normalized_profile(safe)

def normalized_profile(rows):
    mapping=Mapping(profile_rows=rows)
    routable={id(r) for r in mapping.routes.values() if any(code(r,d) for d in range(4))}
    if not routable:
        raise ValueError('No supported input controls in this export.')
    return mapping, {'recognized':len(routable),'unrecognized':len(rows)-2-len(routable)}

class Registry:
    def __init__(self,path,default):
        self.path=path
        self.default=default
        self.active='default'
        self.profiles={}
        if path.is_file():
            try:
                if path.stat().st_size>MAX_JSON*MAX_PROFILES:
                    raise ValueError('Registry too large.')
                blob=json.loads(path.read_text(encoding='utf-8'))
                for entry in blob['profiles'][:MAX_PROFILES]:
                    if not LIMIT.fullmatch(entry['id']):
                        continue
                    mapping,diag=normalized_profile(entry['rows'])
                    self.profiles[entry['id']]=(entry['name'],entry['model'],mapping,diag)
                if blob.get('active') in self.profiles:
                    self.active=blob['active']
            except (OSError,ValueError,TypeError,KeyError):
                self.active='default'
                self.profiles={}

    def public(self,key):
        if key=='default':
            return dict(id=key,name='Default',model='DDJ-FLX6',rows=len(self.default.rows)-1 if self.default else 0)
        name,model,_,diag=self.profiles[key]
        return dict(id=key,name=name,model=model,rows=diag['recognized'])

    def status(self):
        return dict(active=self.active,profiles=[self.public(x) for x in ('default',*self.profiles)])

    def save(self,active,profiles):
        rows=[dict(id=k,name=n,model=m,rows=[['@file','1','Local profile'],*mp.rows]) for k,(n,m,mp,_) in profiles.items()]
        tmp=self.path.with_name(self.path.name+'.'+secrets.token_hex(8))
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w',encoding='utf-8') as f:
                json.dump(dict(active=active,profiles=rows),f,ensure_ascii=False)
            os.replace(tmp,self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def upload(self,data):
        label=[]
        for key in ('name','model'):
            x=data.get(key)
            if not isinstance(x,str) or not x.strip() or len(x.strip())>64 or not x.isprintable():
                raise ValueError('Enter a profile name and model (max. 64 characters).')
            label.append(x.strip())
        if len(self.profiles)>=MAX_PROFILES:
            raise ValueError('Local MIDI profile limit reached.')
        mapping,diag=parse_profile(data.get('csv'),self.default if data.get('model')=='DDJ-FLX6' else None)
        key=secrets.token_hex(12)
        profiles={**self.profiles,key:(*label,mapping,diag)}
        self.save(self.active,profiles)
        self.profiles=profiles
        return dict(profile=self.public(key),diagnostics=diag)

    def choose(self,key):
        if not isinstance(key,str) or (key!='default' and key not in self.profiles):
            raise ValueError('Unknown local MIDI profile.')
        self.save(key,self.profiles)
        self.active=key
        return self.mapping()

    def mapping(self):
        return self.default if self.active=='default' else self.profiles[self.active][2]
