"""2026-12-25: the website's list of splits, reductions and stock dividends (src/fetchers/corporate_actions.py) - offline, mocked.
It asked the official tables for one day instead of three months, did not know the date 115年01月06日, and took two closes with days missing
between them for a split: 348 of 371 guesses were wrong, and 62 stocks had the wrong class of margin maintenance (2314: 162 % for 74 %)."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.analyzers import margin_maintenance as M  # noqa: E402
from src.fetchers import corporate_actions as C  # noqa: E402

DAYS = [f"202612{d:02d}" for d in range(1, 21)]


def row(day, code, pre, ref, **more):
    return [day, code, "x", pre, ref] + [more.get(f"c{i}", "") for i in range(5, 21)]


FULL = {"TWT49U": {"data": [row("115年08月06日", "1519", "110", "100", c6="權", c10="100"), row("115年08月07日", "2330", "1,000", "995", c6="息", c10="995"),
                            row("115年08月10日", "6834", "100", "96", c6="權", c10="100")]},
        "exDailyQ": {"tables": [{"data": [row("115/08/28", "8932", "112", "93", c8="除權息", c14="192.20000000"),
                                          row("115/08/28", "5704", "29.4", "26.9", c8="除權", c14="0.00000000")]}]},
        "TWTAUU": {"data": [row("115/12/21", "6141", "26.75", "33.69")]}, "revivt": {"tables": [{"data": [row("1151130", "8291", "25.50", "52.04")]}]},
        "TWTB8U": {"stat": "很抱歉，沒有符合條件的資料!"}, "pvChgRslt": {"tables": [{"data": [row("1150309", "8932", "199.50", "99.75")]}]},
        "TWTCAU": {"data": [["115/12/08", "0053", "元大科技市值", "分割", "214.75", "26.84", "29.52", "24.16", "26.84"]]}}


class Website(unittest.TestCase):
    def setUp(self):
        self.asked, self.tables = [], FULL
        get = lambda u, **k: (self.asked.append(u), next((v for n, v in self.tables.items() if f"/{n}?" in u), None))[1]
        for name, value in (("GAP_SECONDS", 0), ("_get_json", get)):
            p = mock.patch.object(C, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_the_seven_official_tables_are_asked_for_the_whole_span(self):
        ev, silent = C.fetch_official("20261001", "20261225")
        self.assertEqual((silent, len(self.asked)), ([], 7))                    # a table without an event has answered too
        self.assertIn("startDate=20261001&endDate=20261225", self.asked[0])
        self.assertIn("startDate=2026/10/01&endDate=2026/12/25", self.asked[1])
        self.assertFalse([u for u in self.asked if "?date=" in u or "&date=" in u])
        self.assertEqual({(e["code"], e["date"]): e["factor"] for e in ev},     # no cash dividend, no right to buy new shares
                         {("1519", "20260806"): 1.1, ("8932", "20260828"): 1.1922, ("6141", "20261221"): round(26.75 / 33.69, 6),
                          ("8291", "20261130"): round(25.5 / 52.04, 6), ("8932", "20260309"): 2.0, ("0053", "20261208"): round(214.75 / 26.84, 6)})

    def test_a_hole_in_the_days_is_no_split(self):
        many = {f"{1000 + i}": {"daily": {d: {"close": 100.0} for d in DAYS}} for i in range(20)}
        hole = {d: {"close": 100.0 if d < "20261208" else 80.0} for d in DAYS if not "20261208" <= d < "20261212"}
        real = {d: {"close": 100.0 if d < "20261208" else 50.0} for d in DAYS}
        sh = {"stocks": {**many, "2314": {"daily": hole}, "8932": {"daily": real}}}
        self.tables = {}                                                        # no table answers: a guess is all there is
        m = C.build_action_map(sh, months=1)
        self.assertEqual((list(m["actions"]), m["stats"]["inferred"], len(m["stats"]["silent"])), (["8932"], 1, 7))
        self.assertEqual(M.compute_n_day_avg_close("2314", sh, corporate_actions=m["actions"])["avg"], round((100 * 7 + 80 * 9) / 16, 2))
        self.assertEqual(M.compute_n_day_avg_close("8932", sh, corporate_actions=m["actions"])["avg"], 50.0)
        self.tables = FULL                                                      # every table answers: nothing is guessed
        m = C.build_action_map(sh, months=1)
        self.assertEqual((m["stats"]["inferred"], m["stats"]["silent"], "2314" in m["actions"]), (0, [], False))
        self.tables = {k: v for k, v in FULL.items() if k != "revivt"}
        self.assertEqual(C.build_action_map(sh, months=1)["stats"]["silent"], ["TPEX_revivt"])

    def test_the_months_asked_for_cross_the_year(self):
        class Day(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2027, 1, 4, 23, 0, tzinfo=tz)
        with mock.patch.object(C, "datetime", Day):
            C.build_action_map(None, months=3)
            C.build_action_map({"stocks": {"7812": {"daily": {"20261020": {"close": 60}, "20270104": {"close": 47}}}, "1111": {}}}, months=3)
        self.assertIn("startDate=20261101&endDate=20270104", self.asked[0])
        self.assertIn("startDate=20261020&endDate=20270104", self.asked[7])     # 30 closes of a stock with holes reach further back


if __name__ == "__main__":
    unittest.main()
