"""v3.98.01 the insider filings stay complete on their own - offline, temp folders only.
  (a) an answer without a filing, given before the filings were due, is asked again after the due day; a real filing never
  (b) such an answer is not a page of that month: it is no proof that nobody traded"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BLANK = "<html><body>查無所需資料</body></html>"


def put(f, text, day):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    t = dt.datetime.strptime(day + " 12:00", "%Y-%m-%d %H:%M").timestamp()
    os.utime(f, (t, t))
    return f


class TestAskAgain(unittest.TestCase):
    def test_blank_before_due_is_asked_again(self):
        from scripts.fetch_insider_people import settled
        with tempfile.TemporaryDirectory() as td:
            f = put(Path(td) / "1101_202611.html", BLANK, "2026-12-01")
            self.assertTrue(settled(f, "202611", dt.date(2026, 12, 15)))       # still being filed: one ask is enough
            self.assertFalse(settled(f, "202611", dt.date(2026, 12, 16)))      # due day over: ask again
            put(f, BLANK, "2026-12-16")
            self.assertTrue(settled(f, "202611", dt.date(2026, 12, 19)))
            self.assertFalse(settled(f, "202611", dt.date(2026, 12, 20)))      # late filers: once more
            put(f, BLANK, "2026-12-20")
            self.assertTrue(settled(f, "202611", dt.date(2027, 3, 1)))         # after that 查無 is the answer
            self.assertFalse(settled(Path(td) / "none.html", "202611"))

    def test_december_is_due_in_january(self):
        from scripts.fetch_insider_people import settled
        with tempfile.TemporaryDirectory() as td:
            f = put(Path(td) / "1101_202612.html", BLANK, "2027-01-02")
            self.assertTrue(settled(f, "202612", dt.date(2027, 1, 15)))
            self.assertFalse(settled(f, "202612", dt.date(2027, 1, 16)))

    def test_a_real_filing_is_never_asked_again(self):
        from scripts.fetch_insider_people import settled
        with tempfile.TemporaryDirectory() as td:
            f = put(Path(td) / "1101_202611.html", "<table>身份別" + "x" * 24000 + "查無</table>", "2026-12-02")
            self.assertTrue(settled(f, "202611", dt.date(2026, 12, 25)))
            f = put(Path(td) / "1102_202611.html", "<table>身份別</table>", "2026-12-02")
            self.assertTrue(settled(f, "202611", dt.date(2026, 12, 25)))

    def test_the_fetcher_uses_the_rule(self):
        s = (ROOT / "scripts" / "fetch_insider_people.py").read_text(encoding="utf-8")
        self.assertIn("if not settled(raw_path(raw, x[1], x[2]), x[1])]", s)
        self.assertNotIn("if not raw_path(raw, x[1], x[2]).exists()]", s)


class TestBlankIsNoPage(unittest.TestCase):
    def test_build(self):
        from scripts import build_insider_people as B
        with tempfile.TemporaryDirectory() as td:
            r = Path(td)
            put(r / "data/insider_q61_raw/1101_202611.html", "page with rows", "2026-12-17")
            put(r / "data/insider_q61_raw/2330_202611.html", BLANK, "2026-12-01")
            put(r / "data/insider_people_queue.json", "[]", "2026-12-17")
            row = {"code": "1101", "name": "x", "market_buy": 1000, "market_sell": 0, "other_buy": 0, "other_sell": 0}
            with mock.patch.object(B, "ROOT", r), mock.patch.object(B.M, "parse_query6_1", side_effect=lambda t, c, ym: [dict(row)] if "rows" in t else []):
                self.assertEqual(B.main(), 0)
            m = json.loads((r / "data/insider_people/202611.json").read_text(encoding="utf-8"))
        self.assertEqual(list(m["pages"]), ["1101"])
        self.assertEqual(m["blank"], ["2330"])
        self.assertEqual(len(m["people"]), 1)


if __name__ == "__main__":
    unittest.main()
