#!/usr/bin/env python3
"""Tests for timers and alarms without the model (errand-runner/quick_clock.py).

Run: python3 tests/test_errand_quick_clock.py
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import quick_clock  # noqa: E402


def form(text):
    """The clock app's step for `text`, or None when the model gets it."""
    got = quick_clock.answer(text)
    if got is None:
        return None
    return json.loads(got["form"])


class Timers(unittest.TestCase):
    def test_plain_timers_are_set(self):
        cases = {
            "Set a timer for 5 minutes.": 300,
            "Hey Kevin, set a timer for five minutes please": 300,
            "timer for 90 seconds": 90,
            "10 minute timer": 600,
            "start a twenty five minute timer": 1500,
            "set a timer for an hour and a half": 5400,
            "set a timer for 1 hour and 30 minutes": 5400,
            "set a timer for a minute and a half": 90,
            "set a timer for half an hour": 1800,
        }
        for text, seconds in cases.items():
            self.assertEqual(form(text)["seconds"], seconds, text)

    def test_a_label_is_kept(self):
        self.assertEqual(form("set a 10 minute timer for eggs")["label"], "eggs")
        self.assertEqual(form("set a timer for 5 minutes for the pasta")["label"], "pasta")

    def test_the_answer_is_what_the_chat_tool_says(self):
        got = quick_clock.answer("set a timer for 5 minutes")
        self.assertEqual(got["text"], "The clock app on this phone now has a timer of 5 minutes.")
        self.assertEqual(got["detail"], "set a timer for 5 minutes")

    def test_unclear_or_other_timer_asks_go_to_the_model(self):
        for text in ("set a timer for a few minutes", "cancel the timer",
                     "how long is left on the timer", "set a timer for 30 hours",
                     "set a timer for eggs for 5 minutes", "remind me in 20 minutes",
                     "set a timer", "turn on the tv for 10 minutes"):
            self.assertIsNone(quick_clock.answer(text), text)


class Alarms(unittest.TestCase):
    def test_plain_alarms_are_set(self):
        cases = {
            "Set an alarm for 6:30 a.m.": (6, 30),
            "set an alarm for 7 pm": (19, 0),
            "alarm at 6.45 am": (6, 45),
            "set an alarm for 18:00": (18, 0),
            "set alarm for 7 in the morning": (7, 0),
            "set an alarm for 9 tonight": (21, 0),
            "set an alarm for 12 am": (0, 0),
            "set an alarm for 12 tonight": (0, 0),
            "set an alarm for 10 at night": (22, 0),
            "wake me up at 7": (7, 0),
            "wake me at 5:15": (5, 15),
        }
        for text, (hour, minute) in cases.items():
            step = form(text)
            self.assertEqual((step["hour"], step["minute"]), (hour, minute), text)

    def test_unclear_or_other_alarm_asks_go_to_the_model(self):
        # "alarm for 7" could be morning or evening: the model asks.
        for text in ("set an alarm for 7", "wake me up at 6:45 tomorrow",
                     "turn off my alarm", "set an alarm for 13 pm",
                     "set an alarm for 25:00", "what alarms do i have",
                     "set an alarm for 2 at night"):
            self.assertIsNone(quick_clock.answer(text), text)


if __name__ == "__main__":
    unittest.main()
