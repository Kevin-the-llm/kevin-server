"""The timer and alarm tools only fill in a fixed form; the phone's clock acts."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import clock  # noqa: E402


def form(answer):
    return json.loads(answer.splitlines()[0])


class Timer(unittest.TestCase):
    def test_the_parts_add_up(self):
        out = clock.timer(minutes=3)
        self.assertEqual(form(out), {"device": "clock", "do": "timer", "seconds": 180, "label": ""})
        self.assertIn("3 minutes", out.splitlines()[1])
        self.assertEqual(form(clock.timer(hours=1, minutes=1.5, seconds=5))["seconds"], 3695)
        self.assertEqual(form(clock.timer(seconds="90", label=" eggs\n"))["label"], "eggs")

    def test_too_short_and_too_long_are_refused(self):
        self.assertTrue(clock.timer().startswith("Not"))
        self.assertTrue(clock.timer(minutes="soon").startswith("Not"))
        self.assertTrue(clock.timer(hours=25).startswith("Not"))


class Alarm(unittest.TestCase):
    def test_times_people_say(self):
        for said, want in (("7:30", (7, 30)), ("07:30", (7, 30)), ("7:30 pm", (19, 30)),
                           ("7 am", (7, 0)), ("12 am", (0, 0)), ("12:15 PM", (12, 15)),
                           ("19.30", (19, 30)), ("6:05 a.m.", (6, 5))):
            self.assertEqual(clock.parse_time(said), want, said)

    def test_the_form(self):
        out = clock.alarm("6:30 am", "school")
        self.assertEqual(form(out), {"device": "clock", "do": "alarm", "hour": 6,
                                     "minute": 30, "label": "school"})
        self.assertIn("6:30 am", out.splitlines()[1])

    def test_a_time_that_is_not_one_is_refused(self):
        for bad in ("", "soon", "25:00", "7:75", "13 pm", "tomorrow"):
            self.assertTrue(clock.alarm(bad).startswith("Not"), bad)


class CancelAndChange(unittest.TestCase):
    def test_an_alarm_is_cancelled_by_its_time(self):
        out = clock.cancel_alarm("7 am")
        self.assertEqual(form(out), {"device": "clock", "do": "cancel_alarm",
                                     "which": "time", "hour": 7, "minute": 0})
        self.assertIn("7:00 am", out.splitlines()[1])

    def test_an_alarm_without_a_time(self):
        for which in ("only", "next", "all"):
            self.assertEqual(form(clock.cancel_alarm(which)),
                             {"device": "clock", "do": "cancel_alarm", "which": which})
        self.assertEqual(form(clock.cancel_alarm(""))["which"], "only")
        self.assertTrue(clock.cancel_alarm("the early one").startswith("Not"))

    def test_an_alarm_moves(self):
        out = clock.change_alarm("7 am", "7:30 pm")
        self.assertEqual(form(out), {"device": "clock", "do": "change_alarm",
                                     "old_hour": 7, "old_minute": 0,
                                     "hour": 19, "minute": 30})
        for old, new in (("", "7 am"), ("7 am", "later"), ("7 am", "7:00")):
            self.assertTrue(clock.change_alarm(old, new).startswith("Not"), (old, new))

    def test_a_running_timer_is_not_called_cancelled(self):
        out = clock.cancel_timer()
        self.assertEqual(form(out), {"device": "clock", "do": "cancel_timer"})
        self.assertIn("can't stop one that is still running", out)


if __name__ == "__main__":
    unittest.main()
