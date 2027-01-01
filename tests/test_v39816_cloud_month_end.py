"""2027-01-01 the cloud copy of the monthly filings: a company that joins the list after the calendar month changed is still fetched,
and the evening check asks for the companies that joined at the same close before it judges. No network.
    python tests/test_v39816_cloud_month_end.py"""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import cloud_radar as C  # noqa: E402

ROW = [dict(role="董事", name="王大明", holder="王大明", kind="本人", market_buy=0, market_sell=0, other_buy=0, other_sell=0, end_shares=10, pledge_shares=0)]
NOVEMBER = {"ym": "202611", "month": {"ym": "202611"}, "queue": {"1111": 1, "2222": 0}, "people": {"1111": ROW, "2222": ROW}, "reader": C.READER}


class Client:
    n = 0


class MonthEnd(unittest.TestCase):
    def go(self, db, wanted, run, answers=None, fail=()):
        """runs `run` with the saved files `db` and the list `wanted`; -> the companies that answered"""
        asked = []

        def request(client, form):
            client.n += 1
            if form["co_id"] in fail:
                raise C.Halt("HTTP 503")
            asked.append(form["co_id"])
            return form["co_id"].encode()
        with mock.patch.multiple(C, load=lambda n: db.get(n, {}), save=lambda n, o: db.__setitem__(n, dict(o)), expected=lambda q, m: dict(wanted),
                                 person_request=request, identity=lambda *a: True), \
             mock.patch.object(C.F, "picker_form", return_value=None), \
             mock.patch.object(C.M, "parse_query6_1", side_effect=lambda t, c, ym: (answers or {}).get(c, ROW)):
            run()
        return asked

    def test_first_of_january_asks_the_newcomers_of_december_31(self):
        db, later = {"monthly": dict(NOVEMBER)}, []
        with mock.patch.object(C, "new_month", lambda client, today, ym, old: later.append((ym, old["ym"], len(old["people"])))):
            asked = self.go(db, {"1111": 1, "2222": 0, "3333": 0}, lambda: C.filings(Client(), dt.date(2027, 1, 1)))
        self.assertEqual(asked, ["3333"])
        self.assertTrue(C.covered({"1111": 1, "2222": 0, "3333": 0}, db["monthly"]["people"]))
        self.assertEqual(db["monthly"]["ym"], "202611")
        self.assertEqual(later, [("202612", "202611", 2)])      # the new month is asked first

    def test_a_stop_on_the_old_month_keeps_what_came_and_does_not_hold_up_the_new_one(self):
        db, later = {"monthly": dict(NOVEMBER)}, []
        with mock.patch.object(C, "new_month", lambda *a: later.append(a[2])), self.assertRaises(C.Halt):
            self.go(db, {"1111": 1, "2222": 0, "3333": 0, "4444": 0}, lambda: C.filings(Client(), dt.date(2027, 1, 1)), fail={"4444"})
        self.assertEqual(later, ["202612"])
        self.assertIn("3333", db["monthly"]["people"])
        self.assertTrue(C.covered(db["monthly"]["queue"], db["monthly"]["people"]))  # the saved month stays whole

    def test_a_bad_page_of_the_old_month_does_not_stop_the_new_month(self):
        """new_month() for real (review 2027-01-01): an error stops the site for the run, as Client.ask does."""
        table = {m + t: (["20270118"], []) if t == "IRB140" else ("20270118", {c: {"issued": 1}}) for m, c in (("sii", "1111"), ("otc", "2222"))
                 for t in ("IRB110", "IRB140")}
        db = {"monthly": dict(NOVEMBER), "pending": {"ym": "202612", "tables": table, "people": {}}}
        stopped, asked = [], []

        def request(client, form):
            if stopped:
                raise C.Halt("host stopped")
            asked.append((form["co_id"], form["month"]))
            if (form["co_id"], form["month"]) == ("3333", "11"):
                stopped.append(1)
                raise C.Halt("HTTP 503")
            return form["co_id"].encode()
        wanted = {"202611": {"1111": 1, "2222": 0, "3333": 0}, "202612": {"1111": 1, "2222": 1}}

        with mock.patch.multiple(C, load=lambda n: db.get(n, {}), save=lambda n, o: db.__setitem__(n, dict(o)), expected=lambda q, m: wanted[m["ym"]],
                                 person_request=request, identity=lambda *a: True), \
             mock.patch.object(C.F, "picker_form", return_value=None), mock.patch.object(C.M, "parse_query6_1", return_value=ROW), \
             mock.patch.object(C.F, "build_queue", return_value=[(1, "202612", "1111"), (1, "202612", "2222")]):
            C.filings(Client(), dt.date(2027, 1, 20))
        self.assertEqual(db["monthly"]["ym"], "202612")
        self.assertEqual(asked, [("1111", "12"), ("2222", "12")])

    def real(self, day, status):
        """filings() with the real Client and the real new_month(): the table address answers `status`, a company page answers 200.
        -> (what was asked, the saved files, the error)"""
        db, asked, error = {"monthly": dict(NOVEMBER)}, [], None

        def answer(method, url, data=None, **kw):
            asked.append(data["co_id"] if data else "table")
            return mock.Mock(status_code=200 if data else status, content=b"x")
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.multiple(C, load=lambda n: db.get(n, {}), save=lambda n, o: db.__setitem__(n, dict(o)), CACHE=Path(tmp), identity=lambda *a: True,
                                 expected=lambda q, m: {"1111": 1, "2222": 0, "3333": 0}), \
             mock.patch.object(C.time, "sleep"), mock.patch.object(C.requests, "request", side_effect=answer), \
             mock.patch.object(C.F, "picker_form", return_value=None), mock.patch.object(C.M, "parse_query6_1", return_value=ROW):
            try:
                C.filings(C.Client(), dt.date(2027, 1, day))
            except C.Halt as exc:
                error = str(exc)
        return asked, db, error

    def test_before_the_tables_are_due_only_the_newcomers_are_asked(self):
        """GitHub run 2027-01-01 13:49: the table of December answered 404 on January 1 and ended the run before the newcomers."""
        asked, db, error = self.real(1, 404)
        self.assertEqual((asked, error), (["3333"], None))
        self.assertIn("3333", db["monthly"]["people"])

    def test_a_table_that_is_not_out_yet_is_one_request_and_no_error_until_it_is_overdue(self):
        self.assertEqual(self.real(18, 404)[0::2], (["table"], None))
        self.assertEqual(self.real(22, 404)[0::2], (["table"], "publication overdue"))
        for status in (403, 429, 503):
            self.assertEqual(self.real(18, status)[0::2], (["table"], f"HTTP {status}"))

    def test_nothing_else_is_asked_after_a_stop(self):
        for blocked, calls in ((set(), 1), ({"host"}, 0)):
            client = mock.Mock(blocked=blocked)
            with mock.patch.multiple(C, Client=lambda: client, filings=mock.Mock(), archive=mock.Mock(), now=lambda: dt.datetime(2027, 1, 18, 9, tzinfo=C.TW)), \
                 mock.patch.dict(C.os.environ, {"TASK": "filings", "UPSTREAM": ""}), mock.patch.object(sys, "argv", ["cloud_radar.py"]):
                C.main()
                self.assertEqual(C.archive.call_count, calls)

    def test_a_refusal_on_the_tables_ends_the_run(self):
        """the real Client and the real new_month(): the tables and the company pages are one site, one refusal = no more requests."""
        db, answer = {"monthly": dict(NOVEMBER)}, mock.Mock(status_code=403, content=b"x")
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.multiple(C, load=lambda n: db.get(n, {}), save=lambda n, o: db.__setitem__(n, dict(o)), CACHE=Path(tmp),
                                 expected=lambda q, m: {"1111": 1, "2222": 0, "3333": 0}), \
             mock.patch.object(C.time, "sleep"), mock.patch.object(C.requests, "request", return_value=answer) as sent, \
             self.assertRaisesRegex(C.Halt, "HTTP 403"):
            C.filings(C.Client(), dt.date(2027, 1, 20))
        self.assertEqual(sent.call_count, 1)

    def test_a_full_batch_whose_missing_companies_were_all_tried_is_an_error(self):
        db, client = {"monthly": dict(NOVEMBER, attempts={"3333": 2})}, Client()
        client.n = 540
        with self.assertRaises(C.Halt):
            self.go(db, {"1111": 1, "2222": 0, "3333": 0}, lambda: C.top_up(client))

    def test_a_bad_company_goes_to_the_end_of_the_next_run(self):
        db, wanted = {"monthly": dict(NOVEMBER)}, {"1111": 1, "2222": 0, "3333": 0, "4444": 0}
        with self.assertRaises(C.Halt):
            self.go(db, wanted, lambda: C.top_up(Client()), fail={"3333"})
        self.assertNotIn("4444", db["monthly"]["people"])
        with self.assertRaises(C.Halt):
            self.go(db, wanted, lambda: C.top_up(Client()), fail={"3333"})
        self.assertIn("4444", db["monthly"]["people"])

    def test_an_empty_answer_is_not_saved_and_is_reported(self):
        db = {"monthly": dict(NOVEMBER)}
        with self.assertRaises(C.Halt):
            self.go(db, {"1111": 1, "2222": 0, "3333": 0}, lambda: C.top_up(Client()), answers={"3333": []})
        self.assertNotIn("3333", db["monthly"]["people"])
        self.assertEqual(db["monthly"]["attempts"], {"3333": 1})

    def test_a_full_batch_goes_on_next_time(self):
        db, client = {"monthly": dict(NOVEMBER)}, Client()
        client.n = 540
        self.assertEqual(self.go(db, {"1111": 1, "2222": 0, "3333": 0}, lambda: C.top_up(client)), [])
        self.assertEqual(db["monthly"], NOVEMBER)

    def test_the_audit_tops_up_first_and_stays_strict(self):
        order = []
        for stopped in (False, True):
            def top(client):
                order.append("top_up")
                if stopped:
                    raise C.Halt("HTTP 503")
            with mock.patch.multiple(C, top_up=top, audit=lambda day, strict: order.append((day, strict)), is_scheduled_open=lambda d: True,
                                     now=lambda: dt.datetime(2026, 12, 31, 23, 50, tzinfo=C.TW)), \
                 mock.patch.dict(C.os.environ, {"TASK": "audit", "UPSTREAM": ""}), mock.patch.object(sys, "argv", ["cloud_radar.py"]):
                C.main()
        self.assertEqual(order, ["top_up", ("20261231", True)] * 2)

    def test_the_jobs_that_write_the_month_never_run_together(self):
        text = (ROOT / ".github/workflows/cloud-radar.yml").read_text(encoding="utf-8")
        line = next(x for x in text.splitlines() if x.strip().startswith("group: cloud-radar-"))
        self.assertNotIn("'audit'", line)
        self.assertTrue(line.rstrip().endswith("|| 'filings' }}"))


if __name__ == "__main__":
    unittest.main()
