#!/usr/bin/env python3
"""Tests for errand-runner/spec.py: is the model's form a real errand?

Run: python3 tests/test_errand_spec.py
"""
import datetime as dt
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "errand-runner"))
import spec  # noqa: E402

NOW = dt.datetime(2026, 11, 14, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=-6)))


def ok(**form):
    return spec.validate(form, NOW)


class Good(unittest.TestCase):
    def test_page_changed_gets_safe_defaults(self):
        e = ok(kind="page_changed", params={"url": "https://example.com/a"})
        self.assertEqual(e["every"], 60)
        self.assertEqual(e["until"][:10], "2026-12-14")      # 30 days

    def test_a_web_look_is_never_faster_than_hourly(self):
        e = ok(kind="page_changed", params={"url": "https://example.com"}, every=1)
        self.assertEqual(e["every"], 60)

    def test_other_looks_can_be_every_15_minutes(self):
        e = ok(kind="calendar_soon", params={}, every=5)
        self.assertEqual(e["every"], 15)

    def test_number_crosses(self):
        e = ok(kind="number_crosses", params={
            "url": "https://shop.example/x", "label": "Price",
            "direction": "below", "threshold": "49.99"})
        self.assertEqual(e["params"]["threshold"], 49.99)

    def test_remind_runs_once_at_its_time(self):
        e = ok(kind="remind", params={"at": "2026-11-15T17:00", "text": "Call"})
        self.assertEqual(e["every"], 0)
        self.assertTrue(e["params"]["at"].startswith("2026-11-15T17:00"))

    def test_a_reminder_after_a_clock_change_keeps_its_hour(self):
        self.addCleanup(time.tzset)
        self.addCleanup(os.environ.__setitem__, "TZ", os.environ.get("TZ", "UTC"))
        os.environ["TZ"] = "America/Chicago"
        time.tzset()
        winter = dt.datetime(2026, 3, 1, 12, 0).astimezone()
        form = {"kind": "remind", "params": {"at": "2026-03-10T17:00", "text": "Call"}}
        self.assertEqual(spec.validate(form, winter)["params"]["at"],
                         "2026-03-10T17:00-05:00")

    def test_a_reminder_in_another_time_zone_is_kept_in_local_time(self):
        e = ok(kind="remind", params={"at": "2026-11-15T17:00-06:00", "text": "Call"})
        at = dt.datetime.fromisoformat(e["params"]["at"])
        self.assertEqual(at, dt.datetime(2026, 11, 15, 23, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(at.utcoffset(), at.astimezone().utcoffset())

    def test_every_good_errand_can_be_said_in_plain_words(self):
        forms = [
            dict(kind="page_changed", params={"url": "https://example.com"}),
            dict(kind="number_crosses", params={
                "url": "https://example.com", "label": "Price",
                "direction": "below", "threshold": 50}),
            dict(kind="weather", params={"what": "rain_chance_at_least",
                                         "value": 60}),
            dict(kind="calendar_soon", params={}),
            dict(kind="remind", params={"at": "2026-11-20T08:00", "text": "x"}),
        ]
        for f in forms:
            self.assertGreater(len(spec.describe(ok(**f))), 20)


class Bad(unittest.TestCase):
    def bad(self, **form):
        with self.assertRaises(spec.Invalid):
            spec.validate(form, NOW)

    def test_refused_never_repaired(self):
        self.bad(kind="buy_it", params={})
        self.bad(kind="page_changed", params={})
        self.bad(kind="page_changed", params={"url": "example.com"})
        self.bad(kind="page_changed", params="https://example.com")
        self.bad(kind="number_crosses", params={"url": "https://example.com",
                                                "label": "Price",
                                                "direction": "sideways",
                                                "threshold": 1})
        self.bad(kind="number_crosses", params={"url": "https://example.com",
                                                "label": "Price",
                                                "direction": "below",
                                                "threshold": "cheap"})
        self.bad(kind="weather", params={"what": "rain_chance_at_least",
                                         "value": 150})
        self.bad(kind="mail_fact", params={"keyword": "field trip"})   # not a public kind
        self.bad(kind="remind", params={"at": "2026-11-13T08:00", "text": "x"})
        self.bad(kind="remind", params={"at": "tomorrow", "text": "x"})
        self.bad(kind="remind", params={"at": "0001-01-01T00:00", "text": "x"})
        self.bad(kind="remind", params={"at": "2026-11-20T08:00"})

    def test_an_errand_cannot_run_forever(self):
        self.bad(kind="page_changed", params={"url": "https://example.com"},
                 until="2027-06-01T00:00")
        self.bad(kind="page_changed", params={"url": "https://example.com"},
                 until="2026-11-01T00:00")
        self.bad(kind="remind", params={"at": "2027-06-01T08:00", "text": "x"})

    def test_not_a_form(self):
        with self.assertRaises(spec.Invalid):
            spec.validate("watch the page", NOW)


if __name__ == "__main__":
    unittest.main(verbosity=1)
