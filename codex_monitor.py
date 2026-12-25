import argparse, json, os, time, sys, csv, io
from pathlib import Path
from datetime import datetime, timedelta, timezone
from collections import Counter, defaultdict

KEYS = ('input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens')
UTC = timezone.utc

def timestamp(s):
    d = datetime.fromisoformat(s.replace('Z','+00:00'))
    return d.astimezone(UTC)

def usage(d):
    v = tuple(d[k] for k in KEYS)
    if any(type(x) is not int or x < 0 for x in v) or v[1]>v[0] or v[3]>v[2]:
        raise ValueError('invalid usage')
    return v

class Session:
    def __init__(self, path, quality):
        self.path, self.q = path, quality
        self.sid, self.pwd, self.model, self.effort = path.stem, '?', '?', '?'
        self.total = (0,)*4
        self.offset = 0
    def read(self):
        with self.path.open('rb') as f:
            if self.path.stat().st_size < self.offset:
                self.q['truncated file'] += 1
                self.offset = 0
                self.total = (0,)*4
            f.seek(self.offset)
            while line := f.readline():
                if not line.endswith(b'\n'): break
                self.offset = f.tell()
                try:
                    r = json.loads(line); p = r.get('payload') or {}; t = r.get('type')
                    if t == 'session_meta':
                        self.sid = p.get('id',self.sid); self.pwd = p.get('cwd',self.pwd)
                    elif t == 'turn_context':
                        self.pwd = p.get('cwd',self.pwd); self.model = p.get('model','?'); self.effort = p.get('effort',p.get('reasoning_effort','?'))
                    elif t == 'event_msg' and p.get('type') == 'token_count':
                        info = p.get('info')
                        if not info: continue
                        ts = timestamp(r['timestamp']); total = usage(info['total_token_usage'])
                        delta = tuple(a-b for a,b in zip(total,self.total))
                        if not any(delta): self.q['duplicate counter'] += 1; continue
                        self.total = total
                        if min(delta)<0:
                            self.q['counter reset (skipped)'] += 1; continue
                        if info.get('last_token_usage') and delta != usage(info['last_token_usage']): self.q['last/total mismatch'] += 1
                        if delta[1]>delta[0] or delta[3]>delta[2]: self.q['invalid delta'] += 1; continue
                        yield dict(time=ts.isoformat(),session=self.sid,pwd=self.pwd,model=self.model,effort=self.effort,**dict(zip(KEYS,delta)))
                except (ValueError,TypeError,KeyError,AttributeError): self.q['invalid record'] += 1

def discover(roots, archive=False):
    return sorted({p.resolve() for root in roots for folder in (('sessions','archived_sessions') if archive else ('sessions',)) for p in (root/folder).rglob('*.jsonl')})

def cost(r, prices):
    p = prices.get(r['model'])
    if p is None: return None
    i,c,o,_ = (r[k] for k in KEYS)
    return ((i-c)*p[0]+c*p[1]+o*p[2])/1e6

def aggregate(rows):
    return dict(events=len(rows),**{k:sum(r[k] for r in rows) for k in KEYS},usd=sum(r['usd'] for r in rows if r['usd'] is not None),priced=sum(r['usd'] is not None for r in rows))

def report(rows,q,start,end):
    def esc(x): return str(x).replace('|','\\|').replace('\n',' ')
    out=['# Codex usage report',f'Period (UTC): {start} — {end}','API-equivalent estimates, not subscription charges. Events are not verified request counts.','## Summary']
    out += [f'- {k}: {v}' for k,v in aggregate(rows).items()]
    for key in ('pwd','model','effort','session','day','hour'):
        out += [f'## By {key}','| Group | Events | Input | Cached | Output | Reasoning | Known USD | Priced |','|---|---:|---:|---:|---:|---:|---:|---:|']
        for name,a in groups(rows,key): out.append('| '+' | '.join(map(esc,[name,a['events'],*(a[k] for k in KEYS),round(a['usd'],6),a['priced']]))+' |')
    out += ['## Diagnostics','Heuristic warnings, not proof of inefficiency.']
    for r in rows:
        i,c,o,z=(r[k] for k in KEYS); flags=[]
        if i>100000: flags.append('large input')
        if i>=10000 and c/i<.5: flags.append('low cache ratio')
        if o>=1000 and z/o>.9: flags.append('high reasoning ratio')
        if r['usd'] is not None and r['usd']>.1: flags.append('expensive event')
        if flags: out.append(f"- {esc(r['time'])} / {esc(r['session'])} / {esc(r['pwd'])}: {', '.join(flags)}")
    out += ['## Data quality (all scanned records)']+[f'- {k}: {v}' for k,v in sorted(q.items())]
    out += [f'- Unknown price: {sum(r["usd"] is None for r in rows)}',f'- Unknown PWD: {sum(r["pwd"]=="?" for r in rows)}','- Rate limits and tool failures: N/A (not implemented).']
    return '\n\n'.join(out)+'\n'

def groups(rows,key):
    g=defaultdict(list)
    for r in rows: g[r['time'][:10] if key=='day' else r['time'][:13] if key=='hour' else r[key]].append(r)
    return sorted(((k,aggregate(v)) for k,v in g.items()),key=lambda x:(-x[1]['usd'],x[0]))

def main():
    p=argparse.ArgumentParser(); p.add_argument('mode',nargs='?',choices=['monitor','stats','report'],default='monitor'); p.add_argument('--root',action='append'); p.add_argument('--pricing',type=Path); p.add_argument('--pwd'); p.add_argument('--model'); p.add_argument('--effort'); p.add_argument('--by',choices=['pwd','model','effort','session','day','hour'],default='pwd'); p.add_argument('--format',choices=['text','json','csv'],default='text'); p.add_argument('--output',type=Path)
    period=p.add_mutually_exclusive_group(); period.add_argument('--today',action='store_true'); period.add_argument('--yesterday',action='store_true'); period.add_argument('--week',action='store_true'); period.add_argument('--month',action='store_true'); period.add_argument('--last'); period.add_argument('--from',dest='since'); p.add_argument('--to'); a=p.parse_args()
    roots=[Path(x).expanduser() for x in (a.root or [os.getenv('CODEX_ROOT') or os.getenv('CODEX_HOME') or str(Path.home()/'.codex')])]; prices=json.loads(a.pricing.read_text()) if a.pricing else {}; q=Counter(); states={}
    now=datetime.now(UTC); midnight=now.replace(hour=0,minute=0,second=0,microsecond=0); start=midnight; end=now
    if a.yesterday: start,end=midnight-timedelta(days=1),midnight
    elif a.week: start=midnight-timedelta(days=midnight.weekday())
    elif a.month: start=midnight.replace(day=1)
    elif a.last: start=now-timedelta(hours=int(a.last[:-1])*(24 if a.last.endswith('d') else 1))
    elif a.since: start=timestamp(a.since)
    if a.to: end=timestamp(a.to)
    def scan(archive=False):
        for path in discover(roots,archive):
            s=states.setdefault(path,Session(path,q))
            try:
                for r in s.read():
                    if any(getattr(a,k) is not None and getattr(a,k)!=r[k] for k in ('pwd','model','effort')): continue
                    r['usd']=cost(r,prices); yield r
            except OSError: q['unreadable file']+=1
    if a.mode=='monitor':
        for _ in scan(): pass
        print('TIME SESSION MODEL EFFORT INPUT CACHE OUTPUT REASON USD PWD',flush=True)
        try:
            while True:
                for r in scan(): print(r['time'],r['session'],r['model'],r['effort'],*(r[k] for k in KEYS),r['usd'] if r['usd'] is not None else 'N/A',r['pwd'],flush=True)
                time.sleep(.5)
        except KeyboardInterrupt: return
    rows=[r for r in scan(True) if start<=timestamp(r['time'])<end]
    if a.mode=='report': result=report(rows,q,start,end)
    else:
        data=[dict(group=k,**v) for k,v in groups(rows,a.by)]
        if a.format=='json': result=json.dumps(data,indent=2)
        elif a.format=='csv':
            buf=io.StringIO(); w=csv.DictWriter(buf,fieldnames=['group','events',*KEYS,'usd','priced']); w.writeheader(); w.writerows(data); result=buf.getvalue()
        else: result='\n'.join(str(x) for x in data)
    if a.output: a.output.write_text(result,encoding='utf-8')
    else: print(result)

if __name__=='__main__': main()
