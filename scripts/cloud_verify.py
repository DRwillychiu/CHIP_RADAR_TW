"""Offline contract tests. Run from the repository root."""
import unittest
import datetime as dt
import tempfile
from pathlib import Path
from unittest.mock import patch
import cloud_radar as c

class TestCloud(unittest.TestCase):
    def test_wrong_day(self):
        self.assertFalse(c.fresh('20261221','20261218',['20261221']))
        self.assertFalse(c.fresh('20261221','20261221',['20261218']))
        self.assertTrue(c.fresh('20261221','20261221',['20261221']))
    def test_missing_market(self):
        self.assertFalse(c.complete({'otc':[]}))
        self.assertTrue(c.complete({'otc':[],'sii':[]}))
    def test_valid_pages(self):
        q={'01':1,'02':1}
        self.assertFalse(c.covered(q,{'01':[1],'02':[]}))
        self.assertFalse(c.covered(q,{'01':[1],'03':[2]}))
        self.assertFalse(c.covered({},{}))
        self.assertTrue(c.covered(q,{'01':[1],'02':[2]}))
    def test_block(self):
        for status in (403,429,500,502,503):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp, patch.object(c,'CACHE',Path(tmp)), patch.object(c.requests,'request') as req:
                req.return_value.status_code=status
                req.return_value.content=b'x'
                r=c.Client()
                with self.assertRaises(c.Halt): r.ask('https://example.org/test')
                with self.assertRaises(c.Halt): r.ask('https://example.org/test')
                self.assertEqual(req.call_count,1)
    def test_vault(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(c,'OUT',Path(tmp)), patch.dict(c.os.environ,CHIP_RADAR_PASSWORD='unit-test-only'):
            c.save('sample',{'rows':['private-test-only']})
            self.assertEqual(c.load('sample')['rows'],['private-test-only'])
            self.assertNotIn('private-test-only',(Path(tmp)/'sample.enc').read_text())
            (Path(tmp)/'sample.enc').write_text('bad')
            with self.assertRaises(Exception): c.load('sample')
    def test_session(self):
        self.assertEqual(c.session(dt.datetime(2026,12,22,1,30)),dt.date(2026,12,21))
        self.assertEqual(c.session(dt.datetime(2026,12,22,19,30)),dt.date(2026,12,22))
    def test_late_schedule(self):
        tw=c.TW
        # 22:10 UTC Mon slot = Tue 06:10 Taipei; GitHub started it at Tue 10:08 Taipei. Session must stay Monday.
        late=dt.datetime(2026,12,23,10,8,tzinfo=tw)
        self.assertEqual(c.due('10 22 * * 1-5',late),dt.datetime(2026,12,23,6,10,tzinfo=tw))
        self.assertEqual(c.session(c.due('10 22 * * 1-5',late)),dt.date(2026,12,22))
        on_time=dt.datetime(2026,12,23,6,12,tzinfo=tw)
        self.assertEqual(c.session(c.due('10 22 * * 1-5',on_time)),dt.date(2026,12,22))
        self.assertEqual(c.due('40 0,8 * * *',dt.datetime(2026,12,23,14,30,tzinfo=tw)),dt.datetime(2026,12,23,8,40,tzinfo=tw))
        # 1-5 is Mon-Fri in UTC: Saturday 22:10 UTC is not a slot, so a Sunday run goes back to Friday 22:10 UTC (Sat 06:10 Taipei).
        self.assertEqual(c.due('10 22 * * 1-5',dt.datetime(2026,12,27,9,0,tzinfo=tw)),dt.datetime(2026,12,26,6,10,tzinfo=tw))
        self.assertEqual(c.due(None,late),late)
    def test_branch_failover(self):
        class Fake:
            def __init__(self): self.blocked=set(); self.seen=[]
            def ask(self,url,form=None,headers=None):
                h=c.urllib.parse.urlsplit(url).hostname
                self.seen.append(h)
                if h==c.HOSTS[0]:
                    self.blocked.add(h)
                    raise c.Halt('HTTP 403')
                return b'ok'
        f=Fake()
        self.assertEqual(c.fetch_branch(f,0,'/x'),b'ok')
        self.assertEqual(f.seen,[c.HOSTS[0],c.HOSTS[1]])
        self.assertEqual(c.fetch_branch(f,4,'/x'),b'ok')
        self.assertEqual(f.seen[-1],c.HOSTS[1])
        class Down(Fake):
            def ask(self,url,form=None,headers=None):
                self.blocked.add(c.urllib.parse.urlsplit(url).hostname)
                raise c.Halt('HTTP 403')
        with self.assertRaises(c.Halt) as e: c.fetch_branch(Down(),0,'/x')
        self.assertIn('all branch hosts refused',str(e.exception))
        class Bad(Fake):
            def ask(self,url,form=None,headers=None): raise c.Halt('branch identity mismatch')
        with self.assertRaises(c.Halt) as e: c.fetch_branch(Bad(),0,'/x')
        self.assertEqual(str(e.exception),'branch identity mismatch')
    def test_branch(self):
        s='(1234)|2026/12/21|2|1|3|1'
        self.assertEqual(c.rows(s,'1234','20261106','20261221'),[['20261221',2,1,1]])
        for wrong in ('(1235)','(1234)|2026/12/22|2|1|3|1','(1234)|2026/12/21|2|1|3|3'):
            with self.assertRaises(ValueError): c.rows(wrong,'1234','20261106','20261221')

if __name__=='__main__':
    unittest.main()
