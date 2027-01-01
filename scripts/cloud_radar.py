"""Cloud data collection. Only authenticated ciphertext is staged."""
import collections
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse

import requests
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.pipelines.crawler_output import encrypt_data,decrypt_data
from src.core.dj_sites import answer_code
from src.core.fubon_codec import decode_fubon
from src.core.fubon_pacing import note_request  # project rule: every Fubon caller goes through fubon_pacing
from src.core.trading_calendar import is_scheduled_open
from src.fetchers import insider_monthly as M
from scripts import fetch_insider_people as F
from scripts.filing_gate import identity

DATA=ROOT/'data'
OUT=DATA/'cloud'
CACHE=Path(os.environ.get('RUNNER_TEMP',tempfile.gettempdir()))/'radar_raw'
TW=dt.timezone(dt.timedelta(hours=8))
WRITTEN=set()
TABLE_DAY=15  # the monthly tables came out on the 17th at the earliest (47 months to 2026-11); before that the address answers 404
STARTED=time.monotonic()  # both months share the 150 minutes of one run (the job ends at 175)
ALLOWED={'monthly','declarations','branches','audit','pending','partial','history','input'}
READER='20261225'  # the person-page reader the saved rows came from; a new one = see twice()
class Halt(Exception): pass

def now(): return dt.datetime.now(TW)
def read(f): return json.loads(f.read_text(encoding='utf8'))
def session(t): return (t-dt.timedelta(hours=17)).date()
def catchup(t,latest,stored):
    return 6<=t.hour<17 and latest==session(t).strftime('%Y%m%d') and stored<latest
def previous(d): return (d.replace(day=1)-dt.timedelta(days=1)).strftime('%Y%m')
def complete(d): return all(k in d for k in ('sii','otc'))
def covered(q,p): return bool(q) and all(p.get(c) for c in q)
def fresh(day,summary,days): return bool(days) and summary==day and max(days)==day
def current_rows(data,day):
    return bool(data) and sum(bool(rs and rs[-1][0]==day) for rs in data.values())>=0.3*len(data)
def twice(rs):
    """2026-12-25: the reader before READER saved one holding as two people when its name was written in two ways."""
    return bool(M._one_holder([[r['role'],r.get('holder') or '','','',f"{r['market_buy']} {r['other_buy']}",
        f"{r['market_sell']} {r['other_sell']}",f"{r['end_shares']} {r.get('pledge_shares') or 0}"] for r in rs]))
def usable(old):
    """the saved companies of the month; only the ones the old reader counted twice are asked again, once."""
    return {c:rs for c,rs in old['people'].items() if old.get('reader')==READER or not twice(rs)}
def check(ok,msg):
    if not ok: raise Halt(msg)
def key():
    k=os.environ.get('CHIP_RADAR_PASSWORD')
    check(k,'missing key')
    return k

def save(name,obj):
    check(name in ALLOWED or name in ('input','sample'),'invalid output')
    OUT.mkdir(exist_ok=True,parents=True)
    plain=json.dumps([name,obj],separators=(',',':'),ensure_ascii=False)
    enc=encrypt_data(plain,key(),iterations=600000)
    check(decrypt_data(enc,key(),600000)==plain,'round trip')
    f=OUT/(name+'.enc')
    tmp=f.with_suffix('.tmp')
    tmp.write_text(enc,encoding='ascii')
    tmp.replace(f)
    WRITTEN.add(name)

def load(name):
    f=OUT/(name+'.enc')
    if not f.exists(): return {}
    label,data=json.loads(decrypt_data(f.read_text('ascii'),key(),600000))
    check(label==name,'wrong envelope')
    return data

def stage():
    manifest=CACHE/'outputs'
    if not manifest.exists(): return
    names=set(read(manifest))
    check(names<=ALLOWED,'invalid output list')
    for n in names:
        p=OUT/(n+'.enc')
        check(p.is_file() and not p.is_symlink() and re.fullmatch('[A-Za-z0-9+/]{58,}={0,2}',p.read_text('ascii')),'invalid ciphertext')
        subprocess.run(['git','add','-f','--',str(p)],cwd=ROOT,check=True)

class Client:
    def __init__(self):
        self.last={}
        self.blocked=set()
        self.calls=collections.deque(maxlen=7)
        self.n=0
    def ask(self,url,form=None,headers=None):
        h=urllib.parse.urlsplit(url).hostname
        check(h not in self.blocked,'host stopped')
        mops=h.endswith('twse.com.tw')
        hkey='mops' if mops else h
        delay=self.last.get(hkey,-100)+5.1-time.monotonic()
        if mops and len(self.calls)==7:
            delay=max(delay,self.calls[0]+92.0-time.monotonic())
        if delay>0: time.sleep(delay)
        if mops: self.calls.append(time.monotonic())
        self.n+=1
        if h.endswith('fbs.com.tw'): note_request()
        try:
            r=requests.request('POST' if form is not None else 'GET',url,data=form,headers=headers or F.HEAD,timeout=35,allow_redirects=False)
        except requests.RequestException:
            self.blocked.add(h)
            raise Halt('transport')
        self.last[hkey]=time.monotonic()
        CACHE.mkdir(exist_ok=True,parents=True)
        (CACHE/f'{time.time_ns()}.raw').write_bytes(r.content)
        code=answer_code(r)   # 403 for a firewall's refusal page sent with status 200; it counted as one bad row and the site was asked on
        if code!=200:
            self.blocked.add(h)
            raise Halt('HTTP '+str(code))
        return r.content

def expand(queue,month,stocks,floor):
    check(floor>0,'invalid coverage setting')
    result=dict(queue)
    n=0
    for c,company in month['companies'].items():
        prices={d:r['close'] for d,r in (stocks.get(c,{}).get('daily') or {}).items() if r.get('close')}
        if len(c)==4 and prices and prices[max(prices)]*(company.get('issued') or 0)>=floor:
            result.setdefault(c,0)
            n+=1
    check(n,'no eligible issuers')
    return result

def expected(queue,month):
    return expand(queue,month,read(DATA/'stock_history.json')['stocks'],load('scope')['minimum'])

def person_request(client,form):
    for attempt in range(3):
        try:
            return client.ask(M.Q61_URL,form)
        except Halt as exc:
            if str(exc)!='transport' or attempt==2: raise
            time.sleep(45*(attempt+1))
            client.blocked.discard(urllib.parse.urlsplit(M.Q61_URL).hostname)

def person_rows(client,c,ym):
    raw=person_request(client,M.q61_form(c,ym))
    picker=F.picker_form(raw,c)
    if picker: raw=person_request(client,picker)
    t=raw.decode('utf8')
    if '\u67e5\u7121' in t: return []
    check(identity(t,c,ym),'identity mismatch')
    return M.parse_query6_1(t,c,ym)

def top_up(client):
    """2027-01-01: the list grows with every close (market value), the saved month did not grow after the calendar month changed,
    so a company that came in on the last trading day stayed missing until the next month was complete. Asks only the missing ones;
    every answer goes into the saved month, whose own list stays covered when a run stops half way."""
    old=load('monthly')
    if not old: return
    ym=old['ym']
    queue=expected(old['queue'],old['month'])
    people=usable(old)
    missing=[c for c in queue if not people.get(c)]
    if not missing:
        print('monthly verified',ym,len(queue))
        return
    attempts=dict(old.get('attempts') or {})
    limit=540 if os.getenv('GITHUB_EVENT_NAME')=='push' else 180
    until=STARTED+150*60
    got,cut={},False
    try:
        for c in sorted(missing,key=lambda x:attempts.get(x,0)):
            if client.n>=limit or time.monotonic()>=until:
                cut=True
                break
            attempts[c]=attempts.get(c,0)+1  # before the request: a company whose page is bad goes to the end of the next run
            rs=person_rows(client,c,ym)
            if rs: got[c]=rs
    finally:
        done=len(got)==len(missing)
        print('monthly top-up',ym,len(got),len(missing))
        if got or attempts!=(old.get('attempts') or {}):
            save('monthly',dict(old,queue=queue if done else old['queue'],people={**old['people'],**got},attempts={} if done else attempts,
                                verified=now().isoformat(),reader=READER if done else old.get('reader')))
    check(done or (cut and any(c not in attempts for c in missing)),'monthly incomplete')

def collect_people(client,state,month,queue):
    ym=month['ym']
    people=state['people']
    attempts=state.setdefault('attempts',{})
    limit=540 if os.getenv('GITHUB_EVENT_NAME')=='push' else 180
    until=STARTED+150*60
    for c in sorted(queue,key=lambda x:attempts.get(x,0)):
        if people.get(c): continue
        if client.n>=limit or time.monotonic()>=until: break
        attempts[c]=attempts.get(c,0)+1
        rs=person_rows(client,c,ym)
        if rs:
            people[c]=rs
            if len(people)%50==0:
                save('pending',state)
                print('verified companies',len(people))
    count=sum(bool(people.get(c)) for c in queue)
    print('monthly coverage',ym,count,len(queue))
    if not covered(queue,people):
        check(client.n>=limit and any(c not in attempts for c in queue if not people.get(c)),'monthly incomplete')
        print('checkpoint saved; more batches required')
        return
    save('monthly',dict(ym=ym,month=month,queue=queue,people={c:people[c] for c in queue},verified=now().isoformat(),reader=READER))
    state.clear()

def filings(client,today):
    ym=previous(today)
    old=load('monthly')
    late=None
    # the new month first: an error stops the site for the whole run, so a bad page of the month before would hold up the new one
    for step in ([lambda: new_month(client,today,ym,old)] if old.get('ym')!=ym else [])+[lambda: top_up(client)]:
        try:
            step()
        except Exception as exc:  # both are tried, the first error is reported at the end
            late=late or exc
        if getattr(client,'blocked',None): break  # the tables and the company pages are one site: refused once = no more requests
    if late: raise late

def new_month(client,today,ym,old):
    state=load('pending')
    if state.get('ym')!=ym:
        state={'ym':ym,'tables':{},'people':{}}
    tables=state['tables']
    if len(tables)!=4 and today.day<TABLE_DAY:
        print('tables not due',ym)
        return
    try:
        for mkt,table,parser in [(m,t,p) for m in ('sii','otc') for t,p in (('IRB110',M.parse_irb110),('IRB140',M.parse_irb140))]:
            k=mkt+table
            if k in tables: continue
            try:
                text=M.decode(client.ask(M.url(table,mkt,ym)))
            except Halt as exc:
                if str(exc)!='HTTP 404': raise
                print('table not published',ym)  # no file yet: this run asks nothing more; overdue from the 22nd
                break
            if '\u5c1a\u672a\u516c\u544a' in text: continue
            got=parser(text)
            check(got and got[0] and (table=='IRB140' or got[1]),'invalid monthly table')
            tables[k]=got
        print('tables',ym,len(tables))
        if len(tables)!=4:
            check(today.day<22,'publication overdue')
            return
        month={'ym':ym,'companies':{},'published':{},'transfers':[]}
        for mkt in ('sii','otc'):
            pub,rows0=tables[mkt+'IRB110']
            month['published'][mkt]=pub
            month['companies'].update({c:dict(r,market=mkt) for c,r in rows0.items()})
            pub,trans=tables[mkt+'IRB140']
            month['transfers'].extend(dict(r,market=mkt,published=pub) for r in trans)
        prior=previous(dt.datetime.strptime(ym,'%Y%m').date())
        prev=old.get('month') if old.get('ym')==prior else read(DATA/'insider_monthly'/(prior+'.json'))
        with tempfile.TemporaryDirectory() as tmp:
            for doc in (prev,month):
                (Path(tmp)/(doc['ym']+'.json')).write_text(json.dumps(doc),encoding='utf8')
            queue={c:p for p,m,c in F.build_queue(tmp,DATA/'price_history',False,ym,ym) if p in (1,2,3,4) and m==ym}
        check(queue,'no expected companies')
        collect_people(client,state,month,expected(queue,month))
    finally:
        save('pending',state)

def archive(client):
    st=load('history')
    if not st or covered(st['queue'],st['people']): return
    ym=st['ym']
    people=st['people']
    try:
        for code in st['queue']:
            if people.get(code): continue
            if client.n>=80: break
            body=client.ask(M.Q61_URL,M.q61_form(code,ym))
            pf=F.picker_form(body,code)
            if pf: body=client.ask(M.Q61_URL,pf)
            text=body.decode('utf8')
            if '\u67e5\u7121' in text: continue
            check(identity(text,code,ym),'invalid archived identity')
            parsed=M.parse_query6_1(text,code,ym)
            if parsed: people[code]=parsed
            if client.n%7==0: print('archive coverage',ym,len(people),len(st['queue']))
        check(covered(st['queue'],people),'history incomplete')
        st['verified']=now().isoformat()
    finally:
        print('archive coverage',ym,len(people),len(st['queue']))
        save('history',st)

def declarations(client,day,persist=True):
    ym=day[:6]
    markets={}
    for m in ('sii','otc'):
        raw=client.ask(M.T56_URL,M.t56_form(m,ym),F.HEAD_T56)
        t=raw.decode('utf8')
        check(F.page_ok(raw,True),'invalid transfer response')
        rs=M.parse_t56sb21(t)
        check(rs or '\u67e5\u7121' in t or '\u7533\u5831\u65e5\u671f' in t or F.NO_TRANSFER in t,'no table')
        check(all(x['declared_on'][:6]==ym for x in rs),'wrong declaration month')
        markets[m]=rs
    check(complete(markets),'missing market')
    if persist: save('declarations',dict(day=day,markets=markets,checked=now().isoformat()))
    print('declarations',day,len(markets))

def rows(html,c,start,end):
    s=re.sub(r'<script.*?</script>',' ',html,flags=re.S|re.I)
    s=re.sub(r'\|+','|',re.sub(r'\s+','',re.sub(r'<[^>]+>','|',s)))
    if '('+c+')' not in s: raise ValueError('wrong stock')
    result=[]
    for d,b,x,total,n in re.findall(r'\|(\d{4}/\d{1,2}/\d{1,2})\|([\d,]+)\|([\d,]+)\|([\d,]+)\|(-?[\d,]+)',s):
        day=dt.datetime.strptime(d,'%Y/%m/%d').strftime('%Y%m%d')
        buy,sell,net=[int(v.replace(',','')) for v in (b,x,n)]
        if not start<=day<=end or abs(buy-sell-net)>1: raise ValueError('bad daily row')
        result.append([day,buy,sell,net])
    if not result and not ('\u67e5\u7121' in s and '\u4e3b\u529b\u5238\u5546' in s and '\u7121\u8cc7\u6599' in html): raise ValueError('no table')
    if len(result)!=len({r[0] for r in result}): raise ValueError('duplicate day')
    return sorted(result)

HOSTS=['5850web.moneydj.com','concords.moneydj.com','just.honsec.com.tw',
       'stock.capital.com.tw','djinfo.cathaysec.com.tw','fubon-ebrokerdj.fbs.com.tw']

def label_ok(text,label,b):
    if not label: return False
    if label+' \u5c0d ' in text: return True
    return (label+'(\u505c) \u5c0d ' in text and
            re.search(r'(?<![a-z0-9])'+re.escape(b)+r'(?![a-z0-9])',text,re.I) is not None)

def branch_page(client,host,item,start,d):
    c,b,h,label=item
    def fmt(v): return f'{v.year}-{v.month}-{v.day}'
    params=urllib.parse.urlencode(dict(A=c,BHID=h,b=b.lower(),C=1,D=fmt(start),E=fmt(d),ver='V3'))
    url='https://'+host+'/z/zc/zco/zco0/zco0.djhtm?'+params
    raw=client.ask(url,headers={'User-Agent':'Mozilla/5.0'})
    text=decode_fubon(raw)
    if not label_ok(text,label,b): raise Halt('branch identity mismatch')
    return rows(text,c,start.strftime('%Y%m%d'),d.strftime('%Y%m%d'))

def probe(client):
    # Sample the most recent completed session without publishing a current-day result.
    d=dt.datetime.strptime(max(read(DATA/'stock_history.json')['dates']),'%Y%m%d').date()
    item=(load('candidate') or load('input'))['items'][0]
    start=d-dt.timedelta(days=45)
    ok=0
    for host in HOSTS:
        try:
            rs=branch_page(client,host,item,start,d)
            check(rs and rs[-1][0]==d.strftime('%Y%m%d'),'not current')
            ok+=1
            print('branch probe',host,'ok')
        except (ValueError,Halt) as ex:
            print('branch probe',host,str(ex) if isinstance(ex,Halt) else 'invalid')
    check(ok>0,'no source available')

def branches(client,d):
    day=d.strftime('%Y%m%d')
    cfg=load('candidate') or load('input')
    items=cfg['items']
    check(items and len(items)==len({tuple(x[:2]) for x in items}),'invalid roster')
    done=load('branches')
    if done.get('day')==day and done.get('version')==cfg['version'] and len(done.get('data',{}))==len(items):
        print('branches already complete',day,len(items))
        return
    start=d-dt.timedelta(days=45)
    state=load('partial')
    excluded=set(state.get('blocked',state.get('stopped',[]))) if state.get('day')==day else set()
    if 'blocked' not in state and excluded==set(HOSTS) and len(HOSTS)>1:
        # Legacy checkpoints combined a single row's identity errors with site failures.
        excluded={h for h in excluded if h.endswith('fbs.com.tw')}
    if state.get('day')!=day or state.get('version')!=cfg['version']:
        state={'day':day,'version':cfg['version'],'data':{}}
    data=state['data']
    state['blocked']=sorted(excluded)
    sources=collections.deque(h for h in HOSTS if h not in excluded)
    begin=time.monotonic()
    try:
        for i,item in enumerate(items):
            if str(i) in data: continue
            remaining=len(sources)
            while sources and remaining:
                remaining-=1
                check(time.monotonic()-begin<145*60,'time budget; checkpoint retained')
                host=sources.popleft()
                try:
                    rs=branch_page(client,host,item,start,d)
                except (ValueError,Halt) as ex:
                    if isinstance(ex,ValueError) or str(ex)=='branch identity mismatch':
                        sources.append(host)
                        continue
                    excluded.add(host)
                    state['stopped']=sorted(excluded)
                    state['blocked']=sorted(excluded)
                    print('source stopped',host,str(ex) if isinstance(ex,Halt) else 'invalid response')
                    if isinstance(ex,Halt) and str(ex).startswith(('HTTP 403','HTTP 429','HTTP 5')):
                        raise
                    continue
                sources.append(host)
                if i==0: check(rs and rs[-1][0]==day,'market data not ready')
                data[str(i)]=rs
                if len(data)%100==0: print('progress',len(data),len(items))
                break
            check(sources,'sources unavailable')
            if str(i) not in data: print('unresolved row',i)
        check(len(data)==len(items),'incomplete branches')
        if not current_rows(data,day):
            state['data']={i:rs for i,rs in data.items() if rs and rs[-1][0]==day}
            raise Halt('stale branch batch')
        if load('input').get('version')!=cfg['version']: save('input',cfg)
        save('branches',state)
        print('branches',day,len(data))
        state={}
    finally:
        save('partial',state)

def audit(day,strict):
    daily=read(DATA/'daily_summary.json')
    history=read(DATA/'stock_history.json')
    dates=history['dates']
    decl=load('declarations')
    pair=load('branches')
    cfg=load('input')
    m=load('monthly')
    trade_day=dt.datetime.strptime(day,'%Y%m%d').date()
    due=previous(trade_day if trade_day.day>=22 else trade_day.replace(day=1)-dt.timedelta(days=1))
    status={'summary':fresh(day,daily['trade_date'],dates),
            'declarations':decl.get('day')==day and complete(decl.get('markets',{})),
            'branches':pair.get('day')==day and pair.get('version')==cfg['version'] and len(pair.get('data',{}))==len(cfg['items']) and current_rows(pair['data'],day),
            'filings':bool(m) and covered(expected(m['queue'],m['month']),m['people']) and m['ym']>=due}
    board=read(DATA/'insider_radar_private.json')
    status['board']=json.loads(decrypt_data(board['data'],key(),board.get('iterations'))).get('board',{}).get('day')==day
    save('audit',dict(day=day,checked=now().isoformat(),checks=status))
    print('audit',day,status)
    check(not strict or all(status.values()),'daily incomplete')

def main():
    if '--stage' in sys.argv:
        stage()
        return
    slots={'40 0,4,8,16 * * *':'filings','30 11 * * 1-5':'branches','58 12 * * 1-5':'declarations',
           '30 14 * * 1-5':'retry','50 15 * * 1-5':'audit','10 22 * * 1-5':'audit'}
    task=os.getenv('TASK') or slots.get(os.getenv('SLOT'),'verify')
    t=now()
    if os.getenv('UPSTREAM'):
        if not (t.hour>=20 or (t.hour==19 and t.minute>=30) or t.hour<6):
            print('outside evening session')
            return
        task='branches'
    d=session(t)
    day=d.strftime('%Y%m%d')
    print('task',task,t.isoformat())
    client=Client()
    if task=='verify':
        cfg=load('input')
        check(cfg.get('items'),'missing input')
        m=load('monthly')
        check(m and covered(m['queue'],m['people']),'missing monthly')
        print('verified encrypted roster and monthly snapshot',len(cfg['items']),len(m['queue']))
        print('monthly coverage target',len(expected(m['queue'],m['month'])))
        if os.environ.get('GITHUB_EVENT_NAME')=='push':
            latest=max(read(DATA/'stock_history.json')['dates'])
            if catchup(t,latest,load('branches').get('day','')) and is_scheduled_open(d):
                print('catch up',day)
                branches(client,d)
            else:
                probe(client)
            c=next(iter(m['queue']))
            ym=m['ym']
            body=client.ask(M.Q61_URL,M.q61_form(c,ym))
            form=F.picker_form(body,c)
            if form: body=client.ask(M.Q61_URL,form)
            text=body.decode('utf8')
            check(identity(text,c,ym) and M.parse_query6_1(text,c,ym),'live page invalid')
            print('live monthly check passed')
            declarations(client,t.date().strftime('%Y%m%d'),False)
            archive(client)
        return
    if task=='filings':
        filings(client,t.date())
        if not client.blocked: archive(client)
        return
    if not is_scheduled_open(d):
        print('closed',day)
        return
    if task=='branches':
        if os.getenv('UPSTREAM','').startswith('1.') and load('declarations').get('day')!=day:
            declarations(client,day)
        branches(client,d)
    elif task=='declarations':
        if load('declarations').get('day')!=day: declarations(client,day)
    elif task=='retry':
        if load('declarations').get('day')!=day: declarations(client,day)
        branches(client,d)
        audit(day,False)
    elif task=='audit':
        try:
            top_up(client)  # a company whose value passed the line at this close is on the list tonight
        except Exception as e:
            print('top-up stopped',str(e) if isinstance(e,Halt) else type(e).__name__)
        audit(day,True)
    else: raise Halt('unknown task')

if __name__=='__main__':
    try:
        main()
    except Exception as e:
        print('::error::'+(str(e) if isinstance(e,Halt) else type(e).__name__))
        sys.exit(1)
    finally:
        if WRITTEN:
            CACHE.mkdir(parents=True,exist_ok=True)
            (CACHE/'outputs').write_text(json.dumps(sorted(WRITTEN)))
