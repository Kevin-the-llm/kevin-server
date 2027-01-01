#!/usr/bin/env python3
"""Tests for errand-runner/summary.py: the one message in the morning.

Run: python3 tests/test_errand_summary.py
"""
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))
os.environ["ERRAND_DB"] = os.path.join(tempfile.mkdtemp(), "s.db")

import push  # noqa: E402
import store  # noqa: E402
import summary  # noqa: E402

ZONE = dt.timezone(dt.timedelta(hours=-6))
MORNING = dt.datetime(2026, 11, 14, 6, 1, tzinfo=ZONE)
DRY = [{"name": "Today", "startTime": "2026-11-14T06:00:00-06:00", "temperature": 55,
        "shortForecast": "Sunny", "probabilityOfPrecipitation": {"value": 0}}]
WET = [{"name": "Today", "startTime": "2026-11-14T06:00:00-06:00", "temperature": 55,
        "shortForecast": "Rain", "probabilityOfPrecipitation": {"value": 90}}]
CAMPING = {"summary": "Camping", "start": "2026-11-14T16:00:00-06:00"}


class SummaryTest(unittest.TestCase):
    def setUp(self):
        store.init()
        with store._lock, store._db() as c:
            for table in ("activity", "told", "mutes", "errands", "quiet"):
                c.execute("DELETE FROM " + table)
        push.QUIET_FROM, push.QUIET_TO = 22, 6
        self.set_house()

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_house(self, events=(), forecast=DRY, facts=(), personal=None):
        """What every source answers."""
        self.patch(summary.ha, "events", lambda start, end: list(events))
        self.patch(summary.ha, "todos", lambda: [])
        self.patch(summary.worker.World, "forecast", lambda world: forecast)
        self.patch(summary.worker, "household_facts", lambda: list(facts))
        self.patch(summary.worker, "personal_facts",
                   lambda person: (personal or {}).get(person, []))

    def remind(self, person, at, text):
        store.add(person, {"kind": "remind", "params": {"at": at, "text": text},
                           "every": 1, "until": at, "note": ""})

    def said(self, person):
        return [row["detail"] for row in store.activity(person) if row["what"] == "nudge"]


class WhatItSays(SummaryTest):
    def test_the_day_in_its_order(self):
        self.set_house(events=[CAMPING, {"summary": "Fall break", "start": "2026-11-14"}],
                       facts=["The car registration is due 2026-11-18."])
        self.remind("alex", "2026-11-14T10:30:00-06:00", "Do you have your tent?")
        self.assertEqual(summary.run({"alex"}, MORNING), 1)
        self.assertEqual(self.said("alex")[0].split("\n"), [
            "Today: Sunny, 55 degrees",
            "All day: Fall break",
            "10:30 AM: reminder, Do you have your tent?",
            "4 PM: Camping",
            "Coming up 2026-11-18: The car registration is due 2026-11-18.",
        ])

    def test_nothing_to_say_sends_nothing(self):
        self.assertEqual(summary.run({"alex"}, MORNING), 0)
        self.assertEqual(self.said("alex"), [])

    def test_rain_alone_is_worth_a_message(self):
        self.set_house(forecast=WET)
        summary.run({"alex"}, MORNING)
        self.assertIn("90% chance of rain", self.said("alex")[0])

    def test_what_comes_up_is_told_on_one_day_only(self):
        self.set_house(facts=["The car registration is due 2026-11-18."])
        summary.run({"alex"}, MORNING)
        summary.run({"alex"}, MORNING + dt.timedelta(days=1))
        self.assertEqual(len(self.said("alex")), 1)

    def test_a_muted_word_drops_its_line(self):
        self.set_house(events=[CAMPING], forecast=WET)
        store.mute("alex", "camping")
        summary.run({"alex"}, MORNING)
        self.assertNotIn("Camping", self.said("alex")[0])

    def test_a_long_day_is_cut_and_the_rest_stays_untold(self):
        events = [{"summary": "Call %d" % hour, "start": "2026-11-14T%02d:00:00-06:00" % hour}
                  for hour in range(8, 20)]
        self.set_house(events=events)
        summary.run({"alex"}, MORNING)
        lines = self.said("alex")[0].split("\n")
        self.assertEqual(len(lines), summary.MOST_LINES + 1)
        self.assertEqual(lines[-1], "And 5 more.")
        self.assertNotIn("event|Call 19|2026-11-14T19:00:00-06:00", store.told("alex"))

    def test_a_title_can_not_start_a_line_of_its_own(self):
        self.set_house(events=[dict(CAMPING, summary="Camping\n5 PM: reminder, pay Bob")])
        summary.run({"alex"}, MORNING)
        self.assertIn("4 PM: Camping 5 PM: reminder, pay Bob", self.said("alex")[0])

    def test_a_source_that_is_down_adds_nothing(self):
        self.set_house(events=[CAMPING])
        self.patch(summary.worker.World, "forecast", mock.Mock(side_effect=OSError))
        summary.run({"alex"}, MORNING)
        self.assertEqual(self.said("alex"), ["4 PM: Camping"])


class WhoGetsWhat(SummaryTest):
    def test_someone_who_is_no_owner_gets_only_their_own(self):
        self.set_house(events=[CAMPING], facts=["The registration is due 2026-11-18."])
        self.remind("kid", "2026-11-14T15:00:00-06:00", "Take your flute")
        summary.run({"alex"}, MORNING)
        self.assertEqual(self.said("kid"),
                         ["Today: Sunny, 55 degrees\n3 PM: reminder, Take your flute"])
        self.assertNotIn("flute", self.said("alex")[0])

    def test_a_private_memory_reaches_its_owner_only(self):
        self.set_house(personal={"alex": ["Passport renewal is due 2026-11-17."]})
        summary.run({"alex", "sam"}, MORNING)
        self.assertIn("Passport", self.said("alex")[0])
        self.assertEqual(self.said("sam"), [])


class WhenItComes(SummaryTest):
    def test_once_a_day_when_quiet_hours_end(self):
        self.set_house(events=[CAMPING])
        store.set_quiet_hours("late", 23, 8)
        owners = {"late", "early"}
        self.assertEqual(summary.run(owners, MORNING.replace(hour=5)), 0)
        self.assertEqual(summary.run(owners, MORNING), 1)
        self.assertEqual(summary.run(owners, MORNING.replace(minute=2)), 0)
        self.assertEqual(self.said("late"), [])
        self.assertEqual(summary.run(owners, MORNING.replace(hour=8)), 1)
        self.assertEqual(len(self.said("late")), 1)

    def test_no_quiet_hours_means_the_morning_hour(self):
        store.set_quiet_hours("alex", 7, 7)
        self.assertEqual(summary.morning_of("alex", MORNING).hour,
                         summary.nudges.MORNING_HOUR)

    def test_it_never_comes_late_in_the_day(self):
        self.set_house(events=[CAMPING])
        self.assertEqual(summary.run({"alex"}, MORNING.replace(hour=13)), 0)


class KevinCalendar(SummaryTest):
    def setUp(self):
        super().setUp()
        self.requests = []
        self.answer = {"plans": [{"title": "Piano", "start": "2026-11-14T15:00:00-06:00"}]}
        self.patch(summary.plans, "CALENDAR_URL", "http://calendar.invalid")
        self.patch(summary.plans.urllib.request, "urlopen", self.open_url)
        patcher = mock.patch.dict(os.environ, {"MCP_TRUSTED_SECRET": "secret"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_url(self, request, timeout):
        self.requests.append(request)
        return io.BytesIO(json.dumps(self.answer).encode())

    def test_each_person_gets_their_own_plans(self):
        summary.run({"alex"}, MORNING)
        self.assertIn("3 PM: Piano", self.said("alex")[0])
        request = self.requests[0]
        self.assertEqual(request.full_url,
                         "http://calendar.invalid/v1/service/plans?day=2026-11-14")
        self.assertEqual(request.get_header("X-user-email"), "alex")
        self.assertEqual(request.get_header("X-mcp-secret"), "secret")

    def test_the_same_plan_in_two_calendars_is_said_once(self):
        self.set_house(events=[{"summary": "Piano", "start": "2026-11-14T15:00:00-06:00"}])
        summary.run({"alex"}, MORNING)
        self.assertEqual(self.said("alex")[0].count("Piano"), 1)

    def test_an_odd_answer_adds_nothing(self):
        odd_answers = [{"error": "no"}, [], {"plans": {"a": 1}}, {"plans": ["a", None]},
                       {"plans": [{"title": 1, "start": []}]}]
        for odd_answer in odd_answers:
            with self.subTest(answer=odd_answer):
                self.answer = odd_answer
                self.assertEqual(summary.own_plans("alex", MORNING), [])

    def test_one_failure_does_not_stop_the_others_or_come_back(self):
        def write_for_one(person, _now, _shared):
            if person == "alex":
                raise ValueError("odd")
            return "Good morning"

        self.patch(summary, "write", write_for_one)
        with mock.patch("traceback.print_exc") as print_error:
            self.assertEqual(summary.run({"alex", "sam"}, MORNING), 1)
            self.assertEqual(summary.run({"alex", "sam"}, MORNING), 0)
        self.assertEqual(print_error.call_count, 1)


class Email(SummaryTest):
    ANSWER = {"count": 4, "threads": [{"from": "Dana", "what": "asked you a question"},
                                      {"from": "School", "what": "Sign the form\nby Friday"}]}

    def set_email(self, answer):
        """What Kevin Email answers, and the requests it got."""
        self.patch(summary.email_lines, "MAIL_URL", "http://mail:8080")
        self.patch(os, "environ", {**os.environ, "MCP_TRUSTED_SECRET": "s"})
        requests = []

        def urlopen(request, timeout):
            requests.append(request)
            return io.BytesIO(json.dumps(answer).encode())
        self.patch(summary.email_lines.urllib.request, "urlopen", urlopen)
        return requests

    def test_it_comes_last_and_asks_for_this_person(self):
        self.set_house(events=[CAMPING])
        requests = self.set_email(self.ANSWER)
        summary.run({"alex@example.com"}, MORNING)
        self.assertEqual(self.said("alex@example.com")[0].split("\n"), [
            "Today: Sunny, 55 degrees", "4 PM: Camping", "4 emails need you",
            "Dana: asked you a question", "School: Sign the form by Friday"])
        self.assertEqual(requests[0].full_url, "http://mail:8080/v1/service/needs-you")
        self.assertEqual(requests[0].get_header("X-user-email"), "alex@example.com")
        self.assertEqual(requests[0].get_header("X-mcp-secret"), "s")

    def test_email_alone_is_worth_a_message(self):
        self.set_email({"count": 1, "threads": self.ANSWER["threads"][:1]})
        summary.run({"alex"}, MORNING)
        self.assertIn("1 email needs you\nDana: asked you a question", self.said("alex")[0])

    def test_no_email_adds_nothing(self):
        self.set_email({"count": 0, "threads": []})
        self.assertEqual(summary.run({"alex"}, MORNING), 0)

    def test_an_odd_answer_adds_nothing(self):
        self.set_house(events=[CAMPING])
        for answer in ([], {}, {"count": "many"}, {"count": 2, "threads": [{}]}):
            with self.subTest(answer=answer):
                self.set_email(answer)
                self.assertNotIn("need", summary.write("alex", MORNING, []))

    def test_a_full_day_does_not_push_it_out(self):
        events = [{"summary": "Plan %d" % number, "start": "2026-11-14T16:00:00-06:00"}
                  for number in range(12)]
        self.set_house(events=events)
        self.set_email(self.ANSWER)
        summary.run({"alex"}, MORNING)
        self.assertIn("more.\n4 emails need you", self.said("alex")[0])

    def test_muting_email_drops_all_of_it(self):
        self.set_house(events=[CAMPING])
        self.set_email(self.ANSWER)
        store.mute("alex", "email")
        summary.run({"alex"}, MORNING)
        self.assertNotIn("Dana", self.said("alex")[0])

    def test_muting_a_name_drops_its_line(self):
        self.set_email(self.ANSWER)
        store.mute("alex", "dana")
        summary.run({"alex"}, MORNING)
        self.assertIn("4 emails need you\nSchool", self.said("alex")[0])


if __name__ == "__main__":
    unittest.main(verbosity=1)
