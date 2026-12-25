import argparse, json, os, time, sys, csv, io
import logging
import ntpath
import posixpath
from pricing import load_prices, cost
from pathlib import Path
from datetime import datetime, timedelta, timezone
from collections import Counter, defaultdict

KEYS = ('input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens')
UTC = timezone.utc
LOG = logging.getLogger('codex_monitor')
LOG.addHandler(logging.NullHandler())
LOG.propagate = False

TRACE = 5
logging.addLevelName(TRACE, 'TRACE')

def configure_logging(enabled, path, trace=False):
    if not (enabled or trace):
        return
    LOG.setLevel(TRACE if trace else logging.DEBUG)
    LOG.propagate = False
    formatter = logging.Formatter('%(asctime)s %(levelname)s %(message)s')
    for handler in (logging.StreamHandler(sys.stderr), logging.FileHandler(path, encoding='utf-8')):
        handler.setFormatter(formatter)
        LOG.addHandler(handler)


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
        self.started = self.activity = self.last_usage_time = None
        self.first_prompt = self.last_prompt = None
        self.prompt_count = 0
        self.last_usage = self.context_window = None
        self.last_model = self.last_effort = None
        self.pwds = set()
        LOG.debug('Discovered session file: %s', path)
    def read(self):
        with self.path.open('rb') as f:
            if self.path.stat().st_size < self.offset:
                self.q['truncated file'] += 1
                LOG.warning('Truncated file: %s', self.path)
                self.offset = 0
                self.total = (0,)*4
            f.seek(self.offset)
            while line := f.readline():
                if not line.endswith(b'\n'):
                    LOG.log(TRACE, 'Incomplete line at %s:%d', self.path, self.offset)
                    break
                self.offset = f.tell()
                try:
                    r = json.loads(line); p = r.get('payload') or {}; t = r.get('type')
                    if r.get('timestamp'):
                        observed = timestamp(r['timestamp'])
                        self.started = min(self.started or observed, observed)
                        self.activity = max(self.activity or observed, observed)
                    if t == 'session_meta':
                        self.sid = p.get('id',self.sid); self.pwd = p.get('cwd',self.pwd)
                        self.pwds.add(self.pwd)
                        if p.get('timestamp'): self.started = min(self.started or timestamp(p['timestamp']), timestamp(p['timestamp']))
                    elif t == 'turn_context':
                        self.pwd = p.get('cwd',self.pwd); self.model = p.get('model','?'); self.effort = p.get('effort',p.get('reasoning_effort','?'))
                        self.pwds.add(self.pwd)
                    elif t == 'event_msg' and p.get('type') == 'user_message':
                        message = p.get('message')
                        if isinstance(message,str):
                            if self.first_prompt is None: self.first_prompt = message
                            self.last_prompt = message
                            self.prompt_count += 1
                    elif t == 'event_msg' and p.get('type') == 'token_count':
                        info = p.get('info')
                        if not info: continue
                        ts = timestamp(r['timestamp']); total = usage(info['total_token_usage'])
                        delta = tuple(a-b for a,b in zip(total,self.total))
                        if not any(delta):
                            self.q['duplicate counter'] += 1
                            LOG.log(TRACE, 'Duplicate counter: %s:%d', self.path, self.offset)
                            continue
                        self.total = total
                        self.last_usage_time = ts
                        self.last_model, self.last_effort = self.model, self.effort
                        self.last_usage = usage(info['last_token_usage']) if info.get('last_token_usage') else None
                        self.context_window = info.get('model_context_window')
                        if min(delta)<0:
                            self.q['counter reset (skipped)'] += 1
                            LOG.warning('Counter reset: %s:%d', self.path, self.offset)
                            continue
                        if info.get('last_token_usage') and delta != usage(info['last_token_usage']): self.q['last/total mismatch'] += 1
                        if delta[1]>delta[0] or delta[3]>delta[2]: self.q['invalid delta'] += 1; continue
                        LOG.log(TRACE, 'Usage event time=%s session=%s model=%s effort=%s delta=%s', ts.isoformat(), self.sid, self.model, self.effort, delta)
                        yield dict(time=ts.isoformat(),session=self.sid,pwd=self.pwd,model=self.model,effort=self.effort,**dict(zip(KEYS,delta)))
                except (ValueError,TypeError,KeyError,AttributeError) as exc:
                    self.q['invalid record'] += 1
                    LOG.warning('Invalid record at %s:%d (%s)', self.path, self.offset, type(exc).__name__)

def discover(roots, archive=False):
    return sorted({p.resolve() for root in roots for folder in (('sessions','archived_sessions') if archive else ('sessions',)) for p in (root/folder).rglob('*.jsonl')})

def aggregate(rows):
    return dict(events=len(rows),**{k:sum(r[k] for r in rows) for k in KEYS},usd=sum(r['usd'] for r in rows if r['usd'] is not None) if any(r['usd'] is not None for r in rows) else None,priced=sum(r['usd'] is not None for r in rows))

def report(rows,q,start,end):
    def esc(x): return str(x).replace('|','\\|').replace('\n',' ')
    out=['# Codex usage report',f'Period (UTC): {start} — {end}','API-equivalent estimates, not subscription charges. Events are not verified request counts.','## Summary']
    out += [f'- {k}: {v}' for k,v in aggregate(rows).items()]
    for key in ('pwd','model','effort','session','day','hour'):
        out += [f'## By {key}','| Group | Events | Input | Cached | Output | Reasoning | Known USD | Priced |','|---|---:|---:|---:|---:|---:|---:|---:|']
        for name,a in groups(rows,key): out.append('| '+' | '.join(map(esc,[name,a['events'],*(a[k] for k in KEYS),round(a['usd'],6) if a['usd'] is not None else 'N/A',a['priced']]))+' |')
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
    return sorted(((k,aggregate(v)) for k,v in g.items()),key=lambda x:(-(x[1]['usd'] or 0),x[0]))

def normalize_pwd(value):
    # Windows paths remain comparable even when logs are inspected on Linux.
    if ntpath.splitdrive(value)[0] or value.startswith('\\\\'):
        return ntpath.normcase(ntpath.normpath(value))
    return posixpath.normpath(value)

def latest_thread(roots, pwd, prices):
    target = normalize_pwd(pwd)
    best = None
    for path in discover(roots, True):
        q = Counter()
        session = Session(path,q)
        rows = []
        try:
            for row in session.read():
                row['usd'] = cost(row,prices)
                rows.append(row)
        except OSError:
            LOG.warning('Cannot read %s',path)
            continue
        if session.activity is None or not any(normalize_pwd(x)==target for x in session.pwds if isinstance(x,str)):
            continue
        if best is not None and (session.activity,str(path)) <= best[0]:
            continue
        totals = aggregate(rows)
        totals['total_tokens'] = totals['input_tokens'] + totals['output_tokens']
        totals['uncached_input_tokens'] = totals['input_tokens'] - totals['cached_input_tokens']
        totals['unpriced_events'] = totals['events'] - totals['priced']
        last = dict(zip(KEYS,session.last_usage)) if session.last_usage is not None else {}
        data = dict(thread_id=session.sid,pwd=pwd,last_pwd=session.pwd,source=str(path),
                    started=session.started.isoformat(),last_activity=session.activity.isoformat(),
                    first_prompt=session.first_prompt,last_prompt=session.last_prompt,
                    prompt_count=session.prompt_count,last_model=session.last_model,
                    last_effort=session.last_effort,
                    last_usage_time=session.last_usage_time.isoformat() if session.last_usage_time else None,
                    last_context_tokens=last.get('input_tokens'),
                    last_cached_tokens=last.get('cached_input_tokens'),
                    context_window=session.context_window,lifetime=totals,data_quality=dict(q))
        best = ((session.activity,str(path)),data)
    return best[1] if best else None

def format_thread(data):
    lines = ['Thread report (UTC)']
    for key,value in data.items():
        if key in ('first_prompt','last_prompt','lifetime','data_quality'): continue
        lines.append(f'{key}: {value if value is not None else "N/A"}')
    for key in ('first_prompt','last_prompt'):
        lines.extend(['',key+':',data[key] if data[key] is not None else 'N/A'])
    lines.extend(['','Lifetime usage (API-equivalent USD, not subscription charges):'])
    lines.extend(f'{k}: {v if v is not None else "N/A"}' for k,v in data['lifetime'].items())
    lines.extend(['','Data quality: '+str(data['data_quality']),
                  'Cached tokens are from the last recorded usage, not live server cache.'])
    return '\n'.join(lines)

def main():
    p=argparse.ArgumentParser(); p.add_argument('mode',nargs='?',choices=['monitor','stats','report','thread'],default='monitor'); p.add_argument('--root',action='append'); p.add_argument('--pricing',type=Path); p.add_argument('--pwd'); p.add_argument('--model'); p.add_argument('--effort'); p.add_argument('--by',choices=['pwd','model','effort','session','day','hour'],default='pwd'); p.add_argument('--format',choices=['text','json','csv'],default='text'); p.add_argument('--output',type=Path)
    period=p.add_mutually_exclusive_group(); period.add_argument('--today',action='store_true'); period.add_argument('--yesterday',action='store_true'); period.add_argument('--week',action='store_true'); period.add_argument('--month',action='store_true'); period.add_argument('--last'); period.add_argument('--from',dest='since'); p.add_argument('--to'); p.add_argument('--debug',action='store_true'); p.add_argument('--trace',action='store_true'); p.add_argument('--debug-log',type=Path,default=Path('codex-monitor.log')); a=p.parse_args()
    configure_logging(a.debug,a.debug_log,a.trace)
    LOG.debug('Starting mode=%s',a.mode)
    roots=[Path(x).expanduser() for x in (a.root or [os.getenv('CODEX_ROOT') or os.getenv('CODEX_HOME') or str(Path.home()/'.codex')])]; prices=load_prices(a.pricing); q=Counter(); states={}
    LOG.debug('Roots: %s; pricing models: %s', roots, list(prices))
    now=datetime.now(UTC); midnight=now.replace(hour=0,minute=0,second=0,microsecond=0); start=midnight; end=now
    if a.yesterday: start,end=midnight-timedelta(days=1),midnight
    elif a.week: start=midnight-timedelta(days=midnight.weekday())
    elif a.month: start=midnight.replace(day=1)
    elif a.last: start=now-timedelta(hours=int(a.last[:-1])*(24 if a.last.endswith('d') else 1))
    elif a.since: start=timestamp(a.since)
    if a.to: end=timestamp(a.to)
    LOG.debug('Period UTC: %s .. %s',start,end)
    def scan(archive=False):
        for path in discover(roots,archive):
            if path not in states: states[path]=Session(path,q)
            s=states[path]
            try:
                for r in s.read():
                    if any(getattr(a,k) is not None and getattr(a,k)!=r[k] for k in ('pwd','model','effort')): continue
                    r['usd']=cost(r,prices)
                    LOG.log(TRACE, 'Priced event time=%s model=%s usd=%s',r['time'],r['model'],r['usd'])
                    yield r
            except OSError as exc:
                q['unreadable file']+=1
                LOG.warning('Cannot read %s: %s',path,type(exc).__name__)
    if a.mode=='thread':
        if a.format == 'csv': p.error('thread supports text and json only')
        if any((a.today,a.yesterday,a.week,a.month,a.last,a.since,a.to,a.model,a.effort)): p.error('thread reports lifetime usage; period/model/effort filters are not supported')
        data = latest_thread(roots,a.pwd or os.getcwd(),prices)
        if data is None: p.exit(1,'No matching thread found\n')
        result = json.dumps(data,ensure_ascii=False,indent=2) if a.format=='json' else format_thread(data)
        if a.output: a.output.write_text(result,encoding='utf-8')
        else: print(result)
        return
    if a.mode=='monitor':
        for _ in scan(): pass
        print('TIME SESSION MODEL EFFORT INPUT CACHE OUTPUT REASON USD PWD',flush=True)
        try:
            while True:
                for r in scan(): print(r['time'],r['session'],r['model'],r['effort'],*(r[k] for k in KEYS),r['usd'] if r['usd'] is not None else 'N/A',r['pwd'],flush=True)
                time.sleep(.5)
        except KeyboardInterrupt:
            LOG.debug('Monitor stopped')
            return
    rows=[]; outside=0
    for r in scan(True):
        accepted=start<=timestamp(r['time'])<end
        LOG.log(TRACE,'Period filter time=%s accepted=%s',r['time'],accepted)
        if accepted: rows.append(r)
        else: outside+=1
    LOG.debug('Events outside period: %d',outside)
    LOG.debug('Historical scan complete: events=%d quality=%s',len(rows),dict(q))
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
