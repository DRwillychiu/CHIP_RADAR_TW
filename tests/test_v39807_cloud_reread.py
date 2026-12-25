"""2026-12-25 the cloud copy of the monthly filings: the companies the reader before counted twice are asked again, once. No network.
    python tests/test_v39807_cloud_reread.py"""
import sys, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import cloud_radar as C


def row(name, end, sell=0, role="董事"):
    return dict(role=role, name=name, holder=name, kind="本人", market_buy=0, market_sell=sell, other_buy=0, other_sell=0, end_shares=end, pledge_shares=0)


TWICE = [row("ＦＩＣＴＩＯＮ（ＦＡＲＡＷＡＹ）ＬＴＤ", 9000, 500), row("ＦＩＣＴＩＯＮ（ＦＡＲ", 9000, 500, "大股東"), row("王大明", 10)]
FINE = [row("王大明", 10), row("林大明", 10), row("甲乙丙丁投資", 7), row("戊己庚辛投資", 7)]


class Cloud(unittest.TestCase):
    def run_it(self, old, answers):
        """filings() with the saved month `old`; -> (companies asked, what was saved)"""
        asked, saved = [], {}

        class Client:
            n = 0
        def request(client, form):
            client.n += 1; asked.append(form["co_id"]); return form["co_id"].encode()
        with mock.patch.multiple(C, load=lambda n: old if n == "monthly" else {}, save=lambda n, o: saved.__setitem__(n, dict(o)), expected=lambda q, m: q,
                                 previous=lambda d: "202611", person_request=request, identity=lambda *a: True), \
             mock.patch.object(C.F, "picker_form", return_value=None), mock.patch.object(C.M, "parse_query6_1", side_effect=lambda t, c, ym: answers[c]):
            C.filings(Client(), None)
        return asked, saved

    def old(self, **more):
        return {"ym": "202611", "month": {"ym": "202611"}, "queue": {"1111": 1, "2222": 1, "3333": 1}, "people": {"1111": FINE, "2222": TWICE, "3333": FINE}, **more}

    def test_only_the_company_counted_twice_is_asked_again(self):
        asked, saved = self.run_it(self.old(), {"2222": TWICE[:1] + TWICE[2:]})
        self.assertEqual(asked, ["2222"])
        self.assertEqual([len(saved["monthly"]["people"][c]) for c in ("1111", "2222", "3333")], [4, 2, 4])
        self.assertEqual(saved["monthly"]["reader"], C.READER)

    def test_once(self):
        self.assertEqual(self.run_it(self.old(reader=C.READER), {})[0], [])

    def test_nothing_to_do(self):
        o = self.old(); o["people"]["2222"] = FINE
        self.assertEqual(self.run_it(o, {})[0], [])


if __name__ == "__main__":
    unittest.main()
