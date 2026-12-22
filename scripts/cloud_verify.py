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
    def test_branch(self):
        s='(1234)|2026/12/21|2|1|3|1'
        self.assertEqual(c.rows(s,'1234','20261106','20261221'),[['20261221',2,1,1]])
        for wrong in ('(1235)','(1234)|2026/12/22|2|1|3|1','(1234)|2026/12/21|2|1|3|3'):
            with self.assertRaises(ValueError): c.rows(wrong,'1234','20261106','20261221')

if __name__=='__main__':
    unittest.main()
