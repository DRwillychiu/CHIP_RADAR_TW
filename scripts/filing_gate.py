"""Offline checks for the filing pipeline. No names or codes in logs."""
import json
import re
import datetime as dt

def identity(text,code,ym):
    fields=dict(re.findall(r"""name=['"]([^'"]+)['"]\s+value=['"]([^'"]*)['"]""",text,re.I))
    if 'co_id' not in fields:
        return fields.get('Q1V')==code and fields.get('Q2V')==str(int(ym[:4])-1911)+ym[4:]
    return (fields.get('co_id')==code and fields.get('year')==str(int(ym[:4])-1911)
            and fields.get('month','').zfill(2)==ym[4:])

def need(text):
    return not text or '\u8eab\u4efd\u5225' not in text

def both(got,ym):
    return {'sii_'+ym,'otc_'+ym}.issubset(got or ())

def coverage(queue,ym,people):
    expected={c for p,m,c in queue if p in (1,2,3,4) and m==ym and not c.startswith('T56:')}
    return len(expected),len(expected & {r['code'] for r in people})

def load(path):
    return json.loads(path.read_text(encoding='utf8'))

def month_ready(root,ym):
    d=root/'data'
    try:
        status=load(d/'insider_update_status.json')
        if status.get('target')!=ym or status.get('ok') is not True:
            return False
        if status.get('published') is False:
            return (not (d/'insider_monthly'/f'{ym}.json').exists()
                    and status.get('checked_at','')[:10]==dt.date.today().isoformat())
        m=load(d/'insider_monthly'/f'{ym}.json')
        if m['ym']!=ym or not all(m['published'].get(k) for k in ('sii','otc')):
            return False
        expected,valid=coverage(load(d/'insider_people_queue.json'),ym,load(d/'insider_people'/f'{ym}.json')['people'])
        return expected>0 and expected==valid
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return False
