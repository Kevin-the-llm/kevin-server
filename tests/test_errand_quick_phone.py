"""Alarms to cancel and phone settings, without the chat model. The sentences
are the same as in the Kevin app's test/quick_phone_test.dart."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import phone  # noqa: E402
import quick_phone  # noqa: E402


def step(ask):
    """The form without its device, or None when the ask is not taken."""
    got = quick_phone.answer(ask)
    if not got:
        return None
    form = json.loads(got["form"])
    del form["device"]
    return form


def cancel(which, **time):
    return {"do": "cancel_alarm", "which": which, **time}


class Alarms(unittest.TestCase):
    def test_alarms_are_cancelled(self):
        for ask, want in {
            "Cancel my alarm": cancel("only"),
            "Hey Kevin, turn off my alarm please": cancel("only"),
            "cancel my next alarm": cancel("next"),
            "delete all my alarms": cancel("all"),
            "turn off my alarms": cancel("all"),
            "cancel my 7 a.m. alarm": cancel("time", hour=7, minute=0),
            "cancel the alarm for 6:30 pm": cancel("time", hour=18, minute=30),
            "turn off my alarm at 7 in the morning": cancel("time", hour=7, minute=0),
        }.items():
            self.assertEqual(step(ask), want, ask)

    def test_an_alarm_moves(self):
        want = {"do": "change_alarm", "old_hour": 7, "old_minute": 0,
                "hour": 7, "minute": 30}
        for ask in ("change my 7 am alarm to 7:30 am", "move my alarm from 7 am to 7:30 am"):
            self.assertEqual(step(ask), want, ask)

    def test_timers(self):
        for ask in ("cancel the timer", "Stop my timer.", "cancel all timers"):
            self.assertEqual(step(ask), {"do": "cancel_timer"}, ask)

    def test_any_doubt_is_left_to_the_model(self):
        for ask in ("turn off the alarm", "turn off the alarm at 7 pm", "cancel my 7 alarm",
                    "cancel my morning alarm", "change my 7 am alarm to 7:30",
                    "change my 7 am alarm to 7 am", "cancel the sprinkler timer",
                    "don't cancel my alarm", "cancel my alarm and turn on the lights", ""):
            self.assertIsNone(step(ask), ask)


class Settings(unittest.TestCase):
    def test_settings_change(self):
        for ask, want in {
            "turn on the flashlight": ("flashlight", "on"),
            "Flashlight off!": ("flashlight", "off"),
            "switch my torch on": ("flashlight", "on"),
            "turn on do not disturb": ("do_not_disturb", "on"),
            "turn do not disturb mode off": ("do_not_disturb", "off"),
            "disable DND": ("do_not_disturb", "off"),
            "set the screen brightness to 50%": ("brightness", "50"),
            "set my phone's brightness to twenty percent": ("brightness", "20"),
            "screen brightness to max": ("brightness", "100"),
            "make the screen brighter": ("brightness", "up"),
            "dim my screen": ("brightness", "down"),
        }.items():
            self.assertEqual(step(ask), {"do": want[0], "value": want[1]}, ask)

    def test_lamps_later_and_a_while_are_left_alone(self):
        for ask in ("set the brightness to 50%", "dim the lights", "turn on the light",
                    "turn on do not disturb for an hour", "turn on the flashlight at 9 pm",
                    "don't turn on the flashlight", "set the screen brightness to 150",
                    "set the screen brightness to something nice"):
            self.assertIsNone(step(ask), ask)

    def test_the_chat_tool_refuses_what_it_does_not_know(self):
        for setting, value in (("wifi", "on"), ("flashlight", "50"), ("brightness", "101"),
                               ("brightness", "-5"), ("brightness", ""), ("", "")):
            self.assertTrue(phone.control(setting, value).startswith("Not"), (setting, value))
        self.assertIn("50%", phone.control("Brightness", "50%"))
        self.assertIn('"on"', phone.control("do not disturb", "ON"))

    def test_a_contact_to_call(self):
        form, words = phone.call_contact(" Anna\n work ").split("\n")
        self.assertEqual(json.loads(form),
                         {"device": "phone", "do": "call_contact", "name": "Anna work"})
        self.assertIn("Anna work", words)
        for bad in ("", " ", None, "a" * 81):
            self.assertTrue(phone.call_contact(bad).startswith("Not"), bad)


if __name__ == "__main__":
    unittest.main()
