#!/usr/bin/env python3
"""Tests for the rule of a reminder that comes back.

Run: python3 tests/test_errand_repeat_rules.py
"""
import datetime as dt
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import repeat_rules  # noqa: E402
import spec  # noqa: E402

# A Friday.
NOON = dt.datetime(2027, 1, 1, 12, 0)


class ReadTest(unittest.TestCase):
    def test_a_rule_is_cleaned_for_kevin_tasks(self):
        for text, until, right in (
                ("FREQ=WEEKLY;BYDAY=FR", "", "FREQ=WEEKLY;BYDAY=FR"),
                (" rrule:freq=weekly;byday=fr; ", "", "FREQ=WEEKLY;BYDAY=FR"),
                ("FREQ=WEEKLY;BYDAY=FR;BYHOUR=17;BYMINUTE=0", "", "FREQ=WEEKLY;BYDAY=FR"),
                ("FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR", "", "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"),
                ("FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=3", "", "FREQ=YEARLY"),
                ("UNTIL=20270301T235959Z;FREQ=DAILY", "", "FREQ=DAILY;UNTIL=20270301"),
                ("FREQ=DAILY", "2027-03-01T00:00", "FREQ=DAILY;UNTIL=20270301"),
                ("FREQ=DAILY;COUNT=5", "2027-03-01", "FREQ=DAILY;COUNT=5"),
                ("", "2027-03-01", None), (None, "", None)):
            with self.subTest(text=text):
                self.assertEqual(repeat_rules.write(repeat_rules.read(text, until)), right)

    def test_a_rule_that_kevin_tasks_refuses_is_refused_here(self):
        for text in ("every Friday", "FREQ=HOURLY", "FREQ=", "BYDAY=FR", "FREQ=WEEKLY;BYDAY=1FR",
                     "FREQ=MONTHLY;BYDAY=FR", "FREQ=MONTHLY;BYDAY=1MO,1TU", "FREQ=WEEKLY;BYDAY=",
                     "FREQ=MONTHLY;BYDAY=1MO;BYMONTHDAY=3", "FREQ=MONTHLY;BYMONTHDAY=32",
                     "FREQ=WEEKLY;BYMONTHDAY=3", "FREQ=YEARLY;BYDAY=FR", "FREQ=DAILY;INTERVAL=0",
                     "FREQ=DAILY;COUNT=5;UNTIL=20270301", "FREQ=MONTHLY;BYMONTH=3"):
            with self.subTest(text=text), self.assertRaises(spec.Invalid):
                repeat_rules.read(text)


class FirstTimeTest(unittest.TestCase):
    def first(self, text, given):
        rule = repeat_rules.read(text)
        found = repeat_rules.first_time(rule, dt.datetime.fromisoformat(given), NOON, True)
        return found.isoformat(timespec="minutes")

    def test_it_is_the_first_time_by_the_rule_that_is_still_to_come(self):
        for text, given, right in (
                ("FREQ=WEEKLY;BYDAY=FR", "2027-01-01T17:00", "2027-01-01T17:00"),
                ("FREQ=WEEKLY;BYDAY=FR", "2027-01-01T09:00", "2027-01-08T09:00"),
                ("FREQ=WEEKLY;BYDAY=FR", "2027-01-09T17:00", "2027-01-08T17:00"),
                ("FREQ=WEEKLY;BYDAY=FR", "2027-02-05T17:00", "2027-02-05T17:00"),
                ("FREQ=WEEKLY;BYDAY=MO,TH", "2027-01-01T17:00", "2027-01-04T17:00"),
                ("FREQ=WEEKLY;BYDAY=FR", "2026-01-02T17:00", "2027-01-01T17:00"),
                ("FREQ=WEEKLY", "2027-01-05T17:00", "2027-01-05T17:00"),
                ("FREQ=DAILY", "2027-01-01T08:00", "2027-01-02T08:00"),
                ("FREQ=MONTHLY;BYDAY=1MO", "2027-01-01T08:00", "2027-01-04T08:00"),
                ("FREQ=MONTHLY;BYDAY=-1FR", "2027-01-01T08:00", "2027-01-29T08:00"),
                ("FREQ=MONTHLY;BYMONTHDAY=15", "2027-01-01T08:00", "2027-01-15T08:00"),
                ("FREQ=MONTHLY;BYMONTHDAY=-1", "2027-01-01T08:00", "2027-01-31T08:00"),
                ("FREQ=MONTHLY", "2026-12-31T08:00", "2027-01-31T08:00"),
                ("FREQ=YEARLY", "2026-03-03T08:00", "2027-03-03T08:00"),
                ("FREQ=YEARLY", "2024-02-29T08:00", "2028-02-29T08:00")):
            with self.subTest(text=text, given=given):
                self.assertEqual(self.first(text, given), right)

    def test_a_rule_that_ends_before_its_first_time_is_refused(self):
        with self.assertRaises(spec.Invalid):
            self.first("FREQ=WEEKLY;BYDAY=FR;UNTIL=20270107", "2027-01-08T17:00")


class DescribeTest(unittest.TestCase):
    def test_the_words_that_kevin_says(self):
        for text, right in (
                ("FREQ=DAILY", "every day"),
                ("FREQ=WEEKLY;BYDAY=FR", "every Friday"),
                ("FREQ=WEEKLY;BYDAY=MO,TH", "every Monday and Thursday"),
                ("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "every weekday"),
                ("FREQ=WEEKLY;INTERVAL=2;BYDAY=FR", "every 2 weeks on Friday"),
                ("FREQ=MONTHLY;BYDAY=1MO", "every month on the first Monday"),
                ("FREQ=MONTHLY;BYDAY=-1FR", "every month on the last Friday"),
                ("FREQ=MONTHLY;BYMONTHDAY=15", "every month on day 15"),
                ("FREQ=MONTHLY;BYMONTHDAY=-1", "every month on the last day"),
                ("FREQ=DAILY;UNTIL=20270301", "every day until 2027-03-01"),
                ("FREQ=DAILY;COUNT=5", "every day, 5 times")):
            with self.subTest(text=text):
                self.assertEqual(repeat_rules.describe(repeat_rules.read(text)), right)

    def test_a_rule_from_a_newer_app_is_no_crash(self):
        self.assertEqual(repeat_rules.describe_rule("FREQ=HOURLY"), " It repeats.")
        self.assertEqual(repeat_rules.describe_rule(None), "")


if __name__ == "__main__":
    unittest.main(verbosity=1)
