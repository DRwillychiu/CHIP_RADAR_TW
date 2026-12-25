"""2026-12-25 three gaps of the person-page reader (made-up names and numbers, column layout of query6_1): the private-placement
column, the rows of preferred shares, and one holding filed as two people when its name is written in two ways.
    python tests/test_v39806_filing_reader.py
The seven tests named GAP fail on the reader before 2026-12-25 (READER_ROOT = a folder with the old two files)."""
import importlib.util, json, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
BASE = Path(os.environ.get("READER_ROOT") or REPO)


def load(name, rel):
    sp = importlib.util.spec_from_file_location(name, BASE / rel)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


M = load("fix_insider_monthly", "src/fetchers/insider_monthly.py")


def row(role, name, kind="普通股", prev=0, inc=(0, 0, 0), dec=(0, 0, 0), private_end=0):
    end = prev + sum(inc) - sum(dec)
    td = lambda v: "<td>" + "<br> ".join(f"{x:,}" for x in v) + "</td>"
    return (f"<tr><td>{role}</td><td>{name}</td><td>{kind}</td>{td([prev, prev, 0, 0, 0])}{td([*inc, 0, 0])}{td([*dec, 0, 0])}"
            f"{td([end, 0, 0, 0, private_end])}</tr>")


def people(page):
    return M.parse_query6_1(page, "9999", "202611")


class Private(unittest.TestCase):
    page = row("董事本人", "甲乙丙投資股份有限公司", prev=1000, dec=(0, 100, 200))

    def test_GAP_the_change_is_the_real_change(self):
        r = people(self.page)[0]
        self.assertEqual(r["delta_shares"], -300)
        self.assertEqual(1000 + r["delta_shares"], r["end_shares"])

    def test_GAP_the_official_decrease_is_found(self):
        self.assertEqual(M.decrease(people(self.page)[0]), 300)

    def test_never_a_market_trade(self):
        r = people(self.page)[0]
        self.assertEqual((r["market_buy"], r["market_sell"], r["other_buy"], r["other_sell"]), (0, 0, 0, 100))


class Preferred(unittest.TestCase):
    page = row("董事本人", "甲乙丙投資股份有限公司", prev=500) + row("董事本人", "甲乙丙投資股份有限公司", "特別股", prev=400, dec=(0, 400, 0)) \
        + row("監察人本人", "王大明", prev=10) + row("監察人本人", "王大明", "特別股")

    def test_GAP_read_apart(self):
        r = M.parse_preferred(self.page, "9999", "202611")
        self.assertEqual([(x["holder"], M.decrease(x), x["end_shares"], x["share"]) for x in r], [("甲乙丙投資股份有限公司", 400, 0, "特別股")])

    def test_not_in_the_common_shares(self):
        self.assertEqual([(x["holder"], x["end_shares"], x["other_sell"]) for x in people(self.page)], [("甲乙丙投資股份有限公司", 500, 0), ("王大明", 10, 0)])


class CutName(unittest.TestCase):
    sale = dict(prev=9000, dec=(500, 0, 0))

    def names(self, *rows):
        return [(r["role"], r["holder"], r["market_sell"]) for r in people("".join(rows))]

    def test_GAP_cut_at_another_length(self):
        self.assertEqual(self.names(row("董事本人", "ＦＩＣＴＩＯＮ（ＦＡＲＡＷＡＹ）ＬＴＤ", **self.sale), row("大股東本人", "ＦＩＣＴＩＯＮ（ＦＡＲ", **self.sale)),
                         [("董事", "ＦＩＣＴＩＯＮ（ＦＡＲＡＷＡＹ）ＬＴＤ", 500)])

    def test_GAP_full_width_and_two_spellings(self):
        a, b, c = "FICTION HOLDINGS LIMITED", "FICTION HOLDING LIMITED", "ＦＩＣＴＩＯＮ ＨＯＬＤＩＮＧ"
        for order in ((a, c, b), (a, b, c), (c, a, b)):
            self.assertEqual(self.names(*(row(f"{x}本人", n, **self.sale) for x, n in zip(("董事長", "董事", "大股東"), order))), [("董事長", order[0], 500)])

    def test_GAP_nominee_then_holder(self):
        rows = [row("董事長本人", "王大明", prev=7), row("董事長利用他人名義持有者", "英屬維京群島商ＦＩＣＴＩＯＮ", **self.sale),
                row("大股東本人", "英屬維京群島商ＦＩＣＴＩＯＮ ＶＥＮＴＵＲＥ", **self.sale)]
        self.assertEqual(sum(r["market_sell"] for r in people("".join(rows))), 500)

    def test_other_numbers_stay_two(self):
        self.assertEqual(len(self.names(row("董事本人", "甲乙丙丁投資", prev=9000), row("董事本人", "甲乙丙丁投資二號", prev=9001))), 2)

    def test_two_companies_with_the_same_numbers_stay_two(self):
        self.assertEqual(len(self.names(row("董事本人", "甲乙丙丁投資公司", **self.sale), row("董事本人", "戊己庚辛投資公司", **self.sale))), 2)

    def test_people_never_join(self):
        self.assertEqual(len(self.names(row("董事本人", "林大", **self.sale), row("監察人本人", "林大明", **self.sale))), 2)

    def test_empty_holdings_stay(self):
        self.assertEqual(len(self.names(row("董事本人", "甲乙丙丁投資"), row("董事本人", "甲乙丙丁投資二號"))), 2)


class Build(unittest.TestCase):
    """the month file through build_insider_people.main()"""

    def run_it(self):
        B = load("fix_build_insider_people", "scripts/build_insider_people.py")
        B.M = M
        page = row("董事本人", "甲乙丙投資股份有限公司", prev=5000000, dec=(0, 1000000, 2000000)) + row("大股東本人", "丁戊己投資股份有限公司", prev=1) \
            + row("大股東本人", "丁戊己投資股份有限公司", "特別股", prev=4000000, dec=(0, 4000000, 0))
        with tempfile.TemporaryDirectory() as td:
            r = Path(td)
            for p, t in (("data/insider_q61_raw/9999_202611.html", page), ("data/insider_q61_raw/9998_202611.html", "查無所需資料"),
                         ("data/insider_people_queue.json", "[]"),
                         ("data/insider_monthly/202611.json", json.dumps({"transfers": [
                             {"code": "9999", "role": "董事本人", "name": "甲乙丙投資股份有限公司", "shares": 3000000},
                             {"code": "9999", "role": "大股東本人", "name": "丁戊己投資股份有限公司", "shares": 4000000},
                             {"code": "9999", "role": "大股東本人", "name": "庚辛壬投資股份有限公司", "shares": 5000000}]}))):
                (r / p).parent.mkdir(parents=True, exist_ok=True)
                (r / p).write_text(t, encoding="utf-8")
            out = []
            with mock.patch.object(B, "ROOT", r), mock.patch("builtins.print", side_effect=lambda *a, **k: out.append(" ".join(map(str, a)))):
                self.assertEqual(B.main(), 0)
            return json.loads((r / "data/insider_people/202611.json").read_text(encoding="utf-8")), "\n".join(out)

    def test_GAP_official_table_matches(self):
        self.assertIn("2/3 transfers found", self.run_it()[1])

    def test_month_file_keeps_its_shape(self):
        m = self.run_it()[0]
        self.assertEqual((list(m["pages"]), m["blank"], len(m["people"]), [x["shares"] for x in m["exits"]]), (["9999"], ["9998"], 2, [5000000]))
        self.assertTrue(all("share" not in r for r in m["people"]))


if __name__ == "__main__":
    unittest.main()
