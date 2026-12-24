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
        t=dt.datetime(2026,12,24,14,0)
        self.assertTrue(c.catchup(t,'20261223','20261221'))
        self.assertFalse(c.catchup(t,'20261223','20261223'))
        self.assertFalse(c.catchup(t,'20261222','20261221'))
        self.assertFalse(c.catchup(t.replace(hour=21),'20261223','20261221'))
        self.assertEqual(c.session(dt.datetime(2026,12,22,1,30)),dt.date(2026,12,21))
        self.assertEqual(c.session(dt.datetime(2026,12,24,10,25)),dt.date(2026,12,23))
        self.assertEqual(c.session(dt.datetime(2026,12,22,19,30)),dt.date(2026,12,22))
        self.assertEqual(c.session(dt.datetime(2026,12,22,15,0)),dt.date(2026,12,21))
    def test_stop_and_resume(self):
        calls=[]
        db={'input':{'version':'v1','items':[[str(i),'b','h',''] for i in range(6)]}}
        def fetch(client,host,item,start,d):
            calls.append(host)
            if host=='stop': raise c.Halt('HTTP 403')
            return [['20261223',1,1,0]]
        with patch.object(c,'HOSTS',['ok','stop','standby']),patch.object(c,'branch_page',fetch),patch.object(c,'load',lambda n:db.get(n,{})),patch.object(c,'save',lambda k,v:db.update({k:v})):
            with self.assertRaises(c.Halt): c.branches(c.Client(),dt.date(2026,12,23))
            self.assertEqual(len(calls),2)
            self.assertEqual(len(db['partial']['data']),1)
            c.branches(c.Client(),dt.date(2026,12,23))
            self.assertEqual(calls.count('stop'),1)
            self.assertEqual(len(db['branches']['data']),6)
            count=len(calls)
            c.branches(c.Client(),dt.date(2026,12,23))
            self.assertEqual(len(calls),count)
    def test_incomplete_preserves_good(self):
        db={'input':{'version':'v1','items':[['1','b','h','']]},'branches':{'day':'20261222'}}
        with patch.object(c,'HOSTS',['one']),patch.object(c,'branch_page',side_effect=c.Halt('HTTP 429')),patch.object(c,'load',lambda n:db.get(n,{})),patch.object(c,'save',lambda k,v:db.update({k:v})):
            with self.assertRaises(c.Halt): c.branches(c.Client(),dt.date(2026,12,23))
            self.assertEqual(db['branches']['day'],'20261222')
            self.assertEqual(db['partial']['stopped'],['one'])
            c.branch_page.reset_mock()
            with self.assertRaises(c.Halt): c.branches(c.Client(),dt.date(2026,12,23))
            c.branch_page.assert_not_called()
    def test_branch(self):
        s='(1234)|2026/12/21|2|1|3|1'
        self.assertEqual(c.rows(s,'1234','20261106','20261221'),[['20261221',2,1,1]])
        for wrong in ('(1235)','(1234)|2026/12/22|2|1|3|1','(1234)|2026/12/21|2|1|3|3'):
            with self.assertRaises(ValueError): c.rows(wrong,'1234','20261106','20261221')

if __name__=='__main__':
    unittest.main()
