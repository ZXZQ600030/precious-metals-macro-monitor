import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from monitor import bls, collector, fed, macro_fred, metals
from monitor.common import SourceError, et_time, instant, iso


def clock(value):
    return datetime.fromisoformat(value)


class SourceTests(unittest.TestCase):
    def test_america_new_york_rules(self):
        self.assertEqual(et_time(date(2026, 3, 6), 8, 30), "2026-03-06T13:30:00Z")
        self.assertEqual(et_time(date(2026, 3, 13), 8, 30), "2026-03-13T12:30:00Z")
        self.assertEqual(et_time(date(2026, 10, 30), 8, 30), "2026-10-30T12:30:00Z")
        self.assertEqual(et_time(date(2026, 11, 6), 8, 30), "2026-11-06T13:30:00Z")

    def test_bls_schedule_crosses_year_and_uses_reference_month(self):
        schedule = '''
        <table class="outer"><tr><td><table class="release-list">
        <tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>
        <tr><td>December 2026</td><td>Jan. 08, 2027</td><td>08:30 AM</td></tr>
        <tr><td>February 2027</td><td>Mar. 12, 2027</td><td>08:30 AM</td></tr>
        <tr><td>March 2027</td><td>Apr. 02, 2027</td><td>08:30 AM</td></tr>
        </table></td></tr></table>
        '''
        events = bls.calendar("nfp", lambda _: (schedule, {}))
        self.assertEqual(events[0], {"period": "2026-12", "scheduled_at": "2027-01-08T13:30:00Z"})
        self.assertEqual(events[1]["scheduled_at"], "2027-03-12T13:30:00Z")
        self.assertEqual(events[2]["scheduled_at"], "2027-04-02T12:30:00Z")

    def test_fomc_cross_year_and_40_minute_window(self):
        markup = '''
        <h4>2026 FOMC Meetings</h4>
        <div class="fomc-meeting__month">December</div><div class="fomc-meeting__date">8-9*</div>
        <h4>2027 FOMC Meetings</h4>
        <div class="fomc-meeting__month">January</div><div class="fomc-meeting__date">26-27</div>
        '''
        self.assertEqual(fed.meeting_dates(markup)[1], (date(2027, 1, 26), date(2027, 1, 27)))
        now = clock("2026-12-09T19:40:00+00:00")
        records = {"fomc": {"scheduled_at": "2027-01-27T19:00:00Z",
                            "last_scheduled_at": "2026-12-09T19:00:00Z"}}
        self.assertEqual(collector.cadence("rate", records, now), 4)

    def test_fred_target_range_and_effective_date(self):
        csv = '''observation_date,DFEDTARL,DFEDTARU
2026-09-16,3.50,3.75
2026-09-17,3.75,4.00
2026-09-18,3.75,4.00
'''
        observed, bounds, effective, prior = fed.timeseries(csv, date(2026, 9, 19))
        self.assertEqual((observed, bounds, effective, prior),
                         (date(2026, 9, 18), (3.75, 4.00), date(2026, 9, 17), (3.5, 3.75)))

    def test_new_fomc_decision_is_announced_before_the_effective_range_changes(self):
        link = fed.ROOT + "/newsevents/pressreleases/monetary20260916a.htm"
        feed = f"""<rss><channel><item><title>Federal Reserve issues FOMC statement</title>
        <link>{link}</link><pubDate>Wed, 16 Sep 2026 18:00:00 GMT</pubDate>
        </item></channel></rss>"""
        data = {
            fed.FRED: "observation_date,DFEDTARL,DFEDTARU\n2026-09-14,3.25,3.50\n2026-09-15,3.50,3.75\n2026-09-16,3.50,3.75",
            fed.RSS: feed,
            link[:-4] + "1.htm": "Effective September 17, 2026, the Federal Open Market Committee directs the Desk to maintain the target range of 3-3/4 to 4 percent.",
        }
        read = lambda url: (data[url], {})
        before = fed.policy(clock("2026-09-16T18:10:00+00:00"), {}, read)
        self.assertEqual(before["value"], [3.5, 3.75])
        self.assertEqual(before["announced_change"]["target"], [3.75, 4.0])
        self.assertEqual(before["announced_change"]["effective_date"], "2026-09-17")
        after = fed.policy(clock("2026-09-17T04:10:00+00:00"), before, read)
        self.assertEqual(after["value"], [3.75, 4.0])
        self.assertIsNone(after["announced_change"])
        self.assertEqual(after["published_at"], "2026-09-16T18:00:00Z")

    def test_bls_missing_year_over_year_is_not_zero(self):
        markup = '''<table id="cpi_pressa"><tr><th id="s">Seasonal</th><th id="a">Unadjusted 12-mos.</th></tr>
        <tr><th id="s1">Sep. 2026</th><th id="s2">Oct. 2026</th></tr>
        <tr><th id="cpi_pressa.r.1">All items</th><td headers="s1">0.6</td>
        <td headers="s2">0.4</td><td headers="a">-</td></tr></table>'''
        self.assertEqual(bls.cpi_table(markup, "2026-10"), (None, .4, .6))

    def test_gold_units_and_weekend_carry(self):
        now = clock("2026-12-04T16:15:00+00:00")
        last = {"currency": "USD", "symbol": "XAU", "price": 3602, "updatedAt": "2026-12-04T16:14:30Z"}
        quote = metals.international("XAU", now, {}, lambda _: last)
        self.assertEqual(quote["unit"], "美元 / 金衡盎司")
        self.assertIsNone(quote["change"])
        with self.assertRaises(SourceError):
            metals.international("XAU", now, {}, lambda _: {**last, "price": 0})
        saturday = clock("2026-12-05T16:15:00+00:00")
        held = metals.international("XAU", saturday, quote, lambda _: {**last, "price": 3603})
        self.assertEqual((held["status"], held["value"], held["source_updated_at"]),
                         ("closed", quote["value"], quote["source_updated_at"]))
        self.assertTrue(metals.weekend_closed(clock("2026-12-06T22:59:00+00:00")))
        self.assertFalse(metals.weekend_closed(clock("2026-12-06T23:00:00+00:00")))

    def test_standard_spot_compares_same_series_and_skips_weekend(self):
        now = clock("2026-12-07T10:10:00+00:00")
        responses = {
            "daily": [{"t": "2026-12-04T00:00:00Z", "price": 30},
                      {"t": "2026-12-05T00:00:00Z", "price": 30},
                      {"t": "2026-12-06T00:00:00Z", "price": 29},
                      {"t": "2026-12-07T00:00:00Z", "price": 32}],
            "tick": [{"t": "2026-12-07T10:00:00Z", "price": 31.5},
                     {"t": "2026-12-07T10:15:00Z", "price": 35}],
        }
        calls = []

        def get(url):
            grain = "daily" if url.endswith("1y") else "tick"
            calls.append(grain)
            return {"source": "Standard Bullion", "metal": "XAG", "unit": "USD per troy ounce",
                    "grain": grain, "points": responses[grain]}

        quote = metals.standard_spot("XAG", now, {}, get)
        self.assertEqual(quote["source_updated_at"], "2026-12-07T10:00:00Z")
        self.assertEqual((quote["close_date"], quote["previous_close"]), ("2026-12-04", 30))
        self.assertEqual((quote["value"], quote["change"], quote["change_pct"]), (31.5, 1.5, 5))
        self.assertEqual(calls, ["tick", "daily"])
        calls.clear()
        self.assertEqual(metals.standard_spot("XAG", now, quote, get), quote)
        self.assertEqual(calls, ["tick"])

    def test_gold_fallback_has_no_cross_provider_change(self):
        now = clock("2026-12-04T09:12:00+00:00")
        fallback = metals.international("XAU", now,
            {"source_name": metals.STANDARD_LABEL, "previous_close": 3600, "change": -3},
            lambda _: {"currency": "USD", "symbol": "XAU", "price": 3620, "updatedAt": "2026-12-04T09:11:00Z"})
        self.assertNotIn("previous_close", fallback)
        self.assertIsNone(fallback["change"])


    def test_fred_macro_release_preserves_cpi_missing_and_prior_revision(self):
        rows = macro_fred.series_rows("""observation_date,PAYEMS,CPIAUCSL,CPIAUCNS
2025-09-01,1,324.245,324.800
2025-10-01,1,,
2026-08-01,159068,334.131,334.980
2026-09-01,159128,336.298,336.940
2026-10-01,159293,337.476,337.511
""")
        now = clock("2026-12-04T08:00:00+00:00")
        cpi = macro_fred.inflation(rows, now, {}, {})
        self.assertEqual((cpi["value"], cpi["mom"], cpi["prior"]), (None, 0.4, 3.7))
        previous = {"period": "2026-10", "prior": 6, "prior_revised": True,
                    "published_at": "2026-11-06T13:30:00Z"}
        nfp = macro_fred.payroll(rows, now, previous, {})
        self.assertEqual((nfp["value"], nfp["prior"], nfp["prior_revised"]), (16.5, 6.0, True))
        self.assertEqual(nfp["published_at"], previous["published_at"])

    def test_fred_calendar_converts_central_and_preserves_known_reference_month(self):
        markup = """All times are US Central Time.
        <tr><td><span>Friday December 04, 2026</span></td></tr>
        <tr><td>7:30 am</td><td><a href="/release?rid=50">Employment Situation</a></td></tr>"""
        now = clock("2026-12-04T08:00:00+00:00")
        blank = "All times are US Central Time. No release dates are available for the selected options."
        previous = {"events": [{"period": "2026-11", "scheduled_at": "2026-12-04T13:30:00Z"},
                               {"period": "2026-12", "scheduled_at": "2027-01-08T13:30:00Z"}]}
        result = macro_fred.calendar("nfp", now, previous,
            lambda url: (markup if "y=2026" in url else blank, {}))
        self.assertEqual(result["events"][0], previous["events"][0])
        self.assertTrue(result["events"][1]["cached_bls_date"])



class CacheTests(unittest.TestCase):
    def test_throttle_and_preserve_last_valid_quote_on_source_failure(self):
        now = clock("2026-12-04T07:00:00+00:00")
        touch = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"

            def read(key, when, prior):
                touch.append(key)
                if key == "xau":
                    if when != now:
                        raise SourceError("HTTP 429", 3600)
                    return {"value": 3625.25, "source_updated_at": iso(now - timedelta(seconds=30))}
                return {}

            data = collector.collect(path, now, read)
            self.assertEqual(len(data["indicators"]), 10)
            self.assertEqual(data["indicators"]["au9999"]["status"], "unlicensed")
            self.assertIsNone(data["indicators"]["ag9999"]["value"])
            before = data["indicators"]["xau"]
            self.assertEqual(before["fetched_at"], iso(now))
            self.assertNotEqual(before["fetched_at"], before["source_updated_at"])
            touch.clear()
            self.assertEqual(collector.collect(path, now + timedelta(minutes=1), read), data)
            self.assertEqual(touch, [])
            later = now + timedelta(minutes=10)
            data = collector.collect(path, later, read)
            after = data["indicators"]["xau"]
            self.assertEqual(after["status"], "error")
            for key in ("value", "source_updated_at", "fetched_at"):
                self.assertEqual(after[key], before[key])
            self.assertEqual(after["checked_at"], iso(later))
            self.assertEqual(instant(after["retry_at"]), later + timedelta(hours=1))
            touch.clear()
            collector.collect(path, now + timedelta(minutes=40), read)
            self.assertNotIn("xau", touch)

    def test_schedule_keeps_overdue_release_until_actual_and_applies_rescheduling(self):
        now = clock("2027-01-08T14:00:00+00:00")
        previous_event = {"period": "2026-12", "scheduled_at": "2027-01-08T13:30:00Z"}
        after_event = {"period": "2027-01", "scheduled_at": "2027-02-05T13:30:00Z"}
        records = {key: collector.empty(key) for key in collector.SOURCES}
        records["nfp"]["period"] = "2026-11"
        records["nfp_next"]["events"] = [after_event]
        collector.resolve_events(records, {"nfp_next": previous_event}, now)
        self.assertEqual(records["nfp_next"]["period"], "2026-12")
        self.assertTrue(records["nfp_next"]["waiting"])
        changed = {**previous_event, "scheduled_at": "2027-01-12T13:30:00Z"}
        records["nfp_next"]["events"] = [changed, after_event]
        collector.resolve_events(records, {"nfp_next": previous_event}, now)
        self.assertEqual(records["nfp_next"]["scheduled_at"], changed["scheduled_at"])
        self.assertFalse(records["nfp_next"]["waiting"])
        records["nfp"]["period"] = "2026-12"
        collector.resolve_events(records, {}, now)
        self.assertEqual(records["nfp_next"]["period"], "2027-01")

    def test_new_fred_observation_advances_both_macro_calendars(self):
        now = clock("2026-12-10T13:40:00+00:00")
        rows = macro_fred.series_rows("""observation_date,PAYEMS,CPIAUCSL,CPIAUCNS
2025-10-01,158000,,
2025-11-01,158100,325,324
2026-09-01,159128,336.298,336.940
2026-10-01,159293,337.476,337.511
2026-11-01,159400,338.50,338.00
""")
        records = {key: collector.empty(key) for key in collector.SOURCES}
        old = {}
        for kind, release in (("nfp", "04"), ("cpi", "10")):
            event = {"period": "2026-11", "scheduled_at": f"2026-12-{release}T13:30:00Z"}
            next_event = {"period": "2026-12", "scheduled_at": f"2027-01-{release}T13:30:00Z"}
            key = f"{kind}_next"
            records[key]["events"] = [event, next_event]
            old[kind] = {"period": "2026-10"}
            old[key] = event
            calculate = macro_fred.payroll if kind == "nfp" else macro_fred.inflation
            records[kind] = calculate(rows, now, old[kind], records[key])
            self.assertEqual(records[kind]["published_at"], event["scheduled_at"])
        collector.resolve_events(records, old, now)
        self.assertEqual(records["nfp_next"]["period"], "2026-12")
        self.assertEqual(records["cpi_next"]["period"], "2026-12")
        self.assertFalse(records["cpi_next"]["waiting"])

    def test_future_or_older_release_is_not_published(self):
        now = clock("2026-12-04T13:29:00+00:00")
        old = {**collector.empty("nfp"), "published_at": "2026-11-06T13:30:00Z", "value": 16.5}
        for date in ("2026-12-04T13:30:00Z", "2026-10-06T12:30:00Z"):
            result = collector.update("nfp", old, now, lambda *_: {"published_at": date, "value": 18.6})
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["published_at"], old["published_at"])
            self.assertEqual(result["value"], old["value"])


if __name__ == "__main__":
    unittest.main()
