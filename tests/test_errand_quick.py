#!/usr/bin/env python3
"""Tests for the quick asks (errand-runner/quick.py). No network.

Run: python3 tests/test_errand_quick.py
"""
import os
import sys
import json
import socket
import unittest
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import ha  # noqa: E402
import quick  # noqa: E402
import quick_locked  # noqa: E402
import quick_rewrite  # noqa: E402

SKY = {"sky": "cloudy", "text": "Mostly Cloudy", "temp": 54, "unit": "F",
       "rain_chance": 20, "day": True}


class Fake(unittest.TestCase):
    """Home Assistant's built-in agent, stood in by a table of sentences."""
    AGENT = {
        "turn on the tv": ("Turned on the TV", "action_done", [], ""),
        "is the office light on": ("No, off", "query_answer", [], ""),
        "turn off all the lights": ("Turned off the lights", "action_done",
                                    [{"id": "light.garage_floodlight"}], ""),
        "add milk to the shopping list": ("Added milk", "action_done", [], ""),
        "turn on the kitchen lights": (
            "Sorry, I am not aware of any area called kitchen", "error", [],
            "no_valid_targets"),
    }

    def setUp(self):
        self.sent = []
        self._old = ha.assist, ha.preview
        ha.preview = lambda t: None

        def assist(t):
            self.sent.append(t)
            return self.AGENT.get(t, ("Sorry, I couldn't understand that",
                                      "error", [], "no_intent_match"))
        ha.assist = assist

    def tearDown(self):
        ha.assist, ha.preview = self._old

    def ask(self, text, sky=SKY):
        return quick.answer(text, lambda: sky)


class Weather(Fake):
    def test_a_locked_phone_hears_the_weather_and_never_reaches_the_house(self):
        got = quick.answer_weather("What's the weather?", lambda: SKY)
        self.assertEqual(got["kind"], "weather")
        self.assertIsNone(quick.answer_weather("turn on the tv", lambda: SKY))
        self.assertIsNone(quick.answer_weather("What's the weather?", lambda: None))
        self.assertEqual(self.sent, [])

    def test_easy_weather_asks_are_answered(self):
        for text in ("What's the weather?", "what is the weather like today",
                     "Hey Kevin, how's the weather outside?", "weather",
                     "Is it going to rain today?", "Will it rain?",
                     "how cold is it outside", "Do I need a jacket?",
                     "Kevin, what's the temperature right now please"):
            got = self.ask(text)
            self.assertIsNotNone(got, text)
            self.assertEqual(got["kind"], "weather")
        self.assertEqual(self.sent, [])

    def test_the_answer_is_one_short_sentence(self):
        self.assertEqual(self.ask("weather")["text"],
                         "It is 54°F and mostly cloudy. The chance of rain is 20%.")
        dry = dict(SKY, rain_chance=0, text="Sunny", temp=70)
        self.assertEqual(self.ask("weather", dry)["text"], "It is 70°F and sunny.")

    def test_other_days_and_places_go_to_the_model(self):
        for text in ("what's the weather tomorrow", "will it rain this weekend",
                     "what's the weather in Chicago", "weather on Saturday",
                     "is it going to rain tonight",
                     "why is the weather so cold this year"):
            self.assertIsNone(self.ask(text), text)

    def test_the_time_asked_about_picks_the_card_not_the_words(self):
        for text, want in (
                ("What's the weather?", ("today", 1)),
                ("forecast for today", ("today", 1)),
                ("what's today's forecast", ("today", 1)),
                ("Will it rain today", ("today", 1)),
                ("what's the weather tomorrow", ("tomorrow", 1)),
                ("tomorrow's forecast", ("tomorrow", 1)),
                ("will it snow on Saturday", ("saturday", 1)),
                ("what's the forecast", ("today", 7)),
                ("What is the 7-day forecast", ("today", 7)),
                ("weather this week", ("today", 7)),
                ("show me the ten day forecast", ("today", 10)),
                ("weather for the next 3 days", ("today", 3)),
                ("will it rain this weekend", ("weekend", 2))):
            self.assertEqual(quick.forecast_span(quick.words(text)), want, text)

    def test_places_and_long_spans_are_left_to_the_model(self):
        for text in ("what's the weather in Chicago", "30 day forecast",
                     "weather next week", "tell me when it will rain"):
            self.assertIsNone(quick.forecast_span(quick.words(text)), text)

    def test_a_card_comes_with_its_own_words(self):
        asked = []

        def weather_card(day, days):
            asked.append((day, days))
            return {"text": "It is 18°F.", "form": "{}"}
        got = quick.answer("7 day forecast", lambda: SKY, weather_card)
        self.assertEqual(got, {"text": "It is 18°F.", "kind": "weather",
                               "detail": "7 day forecast", "form": "{}"})
        self.assertEqual(asked, [("today", 7)])

    def test_no_forecast_goes_to_the_model(self):
        self.assertIsNone(self.ask("weather", None))


class House(Fake):
    def test_what_home_assistant_does_is_answered(self):
        got = self.ask("Hey Kevin, turn on the TV please")
        self.assertEqual(got, {"text": "Turned on the TV", "kind": "home",
                               "detail": "turn on the tv", "changed": True})
        self.assertEqual(self.sent, ["turn on the tv"])
        self.assertEqual(self.ask("add milk to the shopping list")["text"],
                         "Added milk")

    def test_a_question_is_answered_and_changes_nothing(self):
        got = self.ask("Is the office light on?")
        self.assertEqual((got["text"], got["changed"]), ("No, off", False))

    def test_what_it_does_not_understand_goes_to_the_model(self):
        for text in ("write me a poem", "turn on the kitchen lights",
                     "make it bright in here"):
            self.assertIsNone(self.ask(text), text)

    def test_a_partly_done_ask_goes_to_the_model(self):
        # Some lights did not answer: the model can say which, or try again.
        self.assertIsNone(self.ask("turn off all the lights"))

    def test_weather_never_goes_to_home_assistant(self):
        self.ask("what's the weather")
        self.assertEqual(self.sent, [])

    def test_weather_and_later_never_go_to_home_assistant(self):
        # Its agent skips words it has no slot for, and would answer these
        # for NOW. Reminders and errands are the model's job.
        for text in ("what's the weather tomorrow", "will it snow this weekend",
                     "forecast", "turn on the tv at 5", "turn off the lights in 10 minutes",
                     "turn on the tv tomorrow", "remind me to start the dishwasher",
                     "turn on the porch light every evening",
                     "turn off the tv when the show ends",
                     # Found in review: number words, "for", times of day,
                     # and "don't".
                     "turn on the tv at five", "turn off the lights in ten minutes",
                     "turn on the fan for 30 minutes", "turn on the lights at sunset",
                     "turn on the porch light at night", "turn off the tv at noon",
                     "dont turn off the tv", "do not turn on the lights",
                     "never turn off the basement tv", "set a timer for a few minutes",
                     "turn on the tv for a while", "turn off the lights in half an hour"):
            self.assertIsNone(self.ask(text), text)
        self.assertEqual(self.sent, [])

    def test_a_timer_is_set_on_the_phone_and_never_reaches_the_house(self):
        got = self.ask("Set a timer for five minutes")
        self.assertEqual(got["kind"], "clock")
        self.assertEqual(json.loads(got["form"])["seconds"], 300)
        self.assertEqual(self.sent, [])

    def test_an_empty_or_long_ask_is_not_sent(self):
        self.assertIsNone(self.ask("   "))
        self.assertIsNone(self.ask("turn on the tv " * 20))
        self.assertEqual(self.sent, [])

    def test_home_assistant_trouble_goes_to_the_model(self):
        def down(t):
            raise ha.Unavailable("no")
        ha.assist = down
        self.assertIsNone(self.ask("turn on the tv"))

    def test_an_empty_answer_goes_to_the_model(self):
        ha.assist = lambda t: ("", "action_done", [], "")
        self.assertIsNone(self.ask("turn on the tv"))


class Rewrite(Fake):
    """The small model's rewrite, stood in by a table."""
    REWRITES = {
        "make the tv go": "turn on the tv",
        "unlock the front door": "unlock the front door",
        "flip the office": "turn on the office lights in 10 minutes",
        "do the tv thing": "Turn on the TV.",
    }

    def setUp(self):
        super().setUp()
        self.rewritten = []
        self._old_rewrite = quick_rewrite.rewrite

        def rewrite(t):
            self.rewritten.append(t)
            return self.REWRITES.get(t)
        quick_rewrite.rewrite = rewrite

    def tearDown(self):
        quick_rewrite.rewrite = self._old_rewrite
        super().tearDown()

    def test_a_rewrite_goes_to_the_same_matcher(self):
        got = self.ask("make the TV go")
        self.assertEqual(got["text"], "Turned on the TV")
        self.assertEqual(got["detail"], "make the tv go (as: turn on the tv)")
        self.assertEqual(self.sent, ["make the tv go", "turn on the tv"])

    def test_the_rewrite_is_cleaned_like_any_ask(self):
        self.assertEqual(self.ask("do the tv thing")["text"], "Turned on the TV")

    def test_an_understood_ask_is_never_rewritten(self):
        self.ask("turn on the tv")
        self.assertEqual(self.rewritten, [])

    def test_a_partly_done_ask_is_never_rewritten(self):
        self.assertIsNone(self.ask("turn off all the lights"))
        self.assertEqual(self.rewritten, [])

    def test_locks_later_and_odd_rewrites_go_to_the_chat_model(self):
        for text in ("unlock the front door", "flip the office", "sing a song"):
            self.assertIsNone(self.ask(text), text)
        self.assertNotIn("unlock the front door", self.sent[1:])
        self.assertEqual(len(self.sent), 3)

    def test_an_unknown_device_is_never_rewritten(self):
        # "No such area": a rewrite could pick a device the person never named.
        self.assertIsNone(self.ask("turn on the kitchen lights"))
        self.assertEqual(self.rewritten, [])

    def test_a_late_rewrite_never_reaches_the_house(self):
        clock = iter([0, quick.REWRITE_DEADLINE + 1])
        old_monotonic = quick.time.monotonic
        quick.time.monotonic = lambda: next(clock)
        try:
            self.assertIsNone(self.ask("make the tv go"))
        finally:
            quick.time.monotonic = old_monotonic
        self.assertEqual(self.sent, ["make the tv go"])

    def test_asks_for_later_never_reach_the_small_model(self):
        self.assertIsNone(self.ask("make the tv go at 5"))
        self.assertEqual(self.rewritten, [])


def preview_of(intent, *entity_ids):
    """What ha.preview says for a sentence Home Assistant understands."""
    targets = {entity_id: {"matched": True} for entity_id in entity_ids}
    return {"match": True, "intent": {"name": intent}, "targets": targets}


class LockedPhone(Fake):
    """What a locked phone may do. The previews are what Home Assistant
    2026.10 answered for these sentences."""
    PREVIEWS = {
        "turn on the tv": preview_of("HassTurnOn", "media_player.tv"),
        "is the office light on": preview_of("HassGetState", "light.office"),
        "start the dishwasher": preview_of("HassTurnOn", "script.start_dishwasher"),
        "open sesame": preview_of("HassTurnOn", "script.open_sesame"),
        "unlock the front door": preview_of("HassTurnOff", "lock.front_door"),
        "is the front door locked": preview_of("HassGetState", "lock.front_door"),
        "open the garage door": preview_of("HassTurnOn", "cover.garage"),
        "where is ann": preview_of("HassGetState", "person.ann"),
        "turn off the hallway": preview_of("HassTurnOff", "light.hall", "lock.hall"),
        "add milk to the shopping list": preview_of("HassShoppingListAddItem"),
        "turn on everything": preview_of("HassTurnOn"),
        "good night house": {"match": True, "source": "trigger"},
        # Not matched, but Home Assistant would guess and unlock the door.
        "turn off the front door": {"match": False, "targets": {},
                                    "intent": {"name": "HassTurnOff"}},
    }

    def setUp(self):
        super().setUp()
        self.rewrites = {}
        self._old_locked = quick_rewrite.rewrite, quick_locked.MORE_SAFE_ENTITIES, ha.run_script
        ha.preview = self.PREVIEWS.get
        quick_rewrite.rewrite = lambda t: self.rewrites.get(t)
        quick_locked.MORE_SAFE_ENTITIES = {"script.start_dishwasher"}
        self.scripts_run = []

        def run_script(entity_id):
            self.scripts_run.append(entity_id)
            return "I can't start the dishwasher. Its door is open."
        ha.run_script = run_script

    def tearDown(self):
        quick_rewrite.rewrite, quick_locked.MORE_SAFE_ENTITIES, ha.run_script = self._old_locked
        super().tearDown()

    def ask(self, text, sky=SKY):
        return quick.answer_locked(text, lambda: sky)

    def test_safe_devices_work(self):
        self.assertEqual(self.ask("Turn on the TV")["text"], "Turned on the TV")
        self.assertEqual(self.ask("Is the office light on?")["text"], "No, off")

    def test_a_named_script_works_and_any_other_waits(self):
        self.assertEqual(self.ask("start the dishwasher")["text"],
                         "I can't start the dishwasher. Its door is open.")
        self.assertIsNone(self.ask("open sesame"))
        self.assertEqual(self.scripts_run, ["script.start_dishwasher"])
        self.assertEqual(self.sent, [])

    def test_the_weather_and_the_clock_work(self):
        self.assertEqual(self.ask("weather")["kind"], "weather")
        self.assertEqual(self.ask("Set a timer for 5 minutes")["kind"], "clock")
        self.assertEqual(self.ask("wake me up at 6:30")["kind"], "clock")
        self.assertEqual(self.sent, [])

    def test_the_rest_waits_for_the_unlock_and_never_reaches_the_house(self):
        for text in ("unlock the front door", "is the front door locked",
                     "open the garage door", "where is Ann", "turn off the hallway",
                     "add milk to the shopping list", "turn on everything",
                     "good night house", "turn off the front door", "sing a song"):
            self.assertIsNone(self.ask(text), text)
        self.assertEqual(self.sent, [])

    def test_a_rewrite_is_checked_too(self):
        self.rewrites = {"make the tv go": "turn on the tv",
                         "do the hallway": "turn off the hallway"}
        self.assertEqual(self.ask("make the tv go")["text"], "Turned on the TV")
        self.assertIsNone(self.ask("do the hallway"))
        self.assertEqual(self.sent, ["turn on the tv"])

    def test_an_unknown_device_is_never_rewritten(self):
        self.rewrites = {"turn off the front door": "turn on the tv"}
        self.assertIsNone(self.ask("turn off the front door"))
        self.assertEqual(self.sent, [])

    def test_a_late_check_never_reaches_the_house(self):
        clock = iter([0, quick.REWRITE_DEADLINE + 1])
        old_monotonic = quick.time.monotonic
        quick.time.monotonic = lambda: next(clock)
        try:
            self.assertIsNone(self.ask("turn on the tv"))
        finally:
            quick.time.monotonic = old_monotonic
        self.assertEqual(self.sent, [])

    def test_no_check_no_house(self):
        def down(t):
            raise ha.Unavailable("no")
        ha.preview = down
        self.assertIsNone(self.ask("turn on the tv"))
        self.assertEqual(self.sent, [])

    def test_a_switch_that_opens_the_house_waits(self):
        for entity_id in ("switch.garage_door", "switch.front_gate", "cover.blinds",
                          "alarm_control_panel.home", "lock.front_door"):
            self.assertFalse(quick_locked.is_safe_entity(entity_id), entity_id)
        for entity_id in ("switch.garage_light", "light.front_door", "switch.coffee"):
            self.assertTrue(quick_locked.is_safe_entity(entity_id), entity_id)


class Script(Fake):
    """A sentence that starts a script is answered by the script itself."""

    def setUp(self):
        super().setUp()
        self._old_run_script = ha.run_script
        ha.preview = lambda t: preview_of("HassTurnOn", "script.start_dishwasher")

    def tearDown(self):
        ha.run_script = self._old_run_script
        super().tearDown()

    def script_raises(self, error):
        def run_script(entity_id):
            raise error
        ha.run_script = run_script

    def test_the_script_says_what_happened(self):
        ha.run_script = lambda entity_id: "The dishwasher is already running."
        self.assertEqual(self.ask("start the dishwasher")["text"],
                         "The dishwasher is already running.")
        self.assertEqual(self.sent, [])

    def test_a_script_with_no_answer_was_started(self):
        ha.run_script = lambda entity_id: ""
        self.assertEqual(self.ask("start the dishwasher")["text"], "Started.")

    def test_a_failed_script_is_told_and_never_runs_twice(self):
        self.script_raises(ha.ScriptFailed("no"))
        self.assertIn("went wrong", self.ask("start the dishwasher")["text"])
        self.assertEqual(self.sent, [])

    def test_a_slow_script_is_told_and_never_runs_twice(self):
        self.script_raises(ha.Late("slow"))
        self.assertIn("slow", self.ask("start the dishwasher")["text"])
        self.assertEqual(self.sent, [])

    def test_home_assistant_down_goes_to_the_model(self):
        self.script_raises(ha.Unavailable("no"))
        self.assertIsNone(self.ask("start the dishwasher"))

    def test_only_one_matched_script_that_is_turned_on_is_run(self):
        not_a_script_run = [
            None,
            preview_of("HassTurnOn", "light.kitchen"),
            preview_of("HassTurnOn", "script.a", "light.b"),
            preview_of("HassGetState", "script.a"),
            dict(preview_of("HassTurnOn", "script.a"), match=False),
        ]
        for preview in not_a_script_run:
            self.assertIsNone(quick.script_to_run(preview), preview)

    def test_no_preview_still_asks_the_agent(self):
        def down(t):
            raise ha.Unavailable("no")
        ha.preview = down
        self.assertEqual(self.ask("turn on the tv")["text"], "Turned on the TV")


class Agent(unittest.TestCase):
    """ha.assist: what it sends, how it reads the answer, and the two ways
    it fails: never sent (the model may try), or sent but late (it must not)."""

    def setUp(self):
        self.sent = []
        self._old = ha.urllib.request.urlopen, ha.URL, ha.TOKEN, ha.preview, ha._command
        ha.URL, ha.TOKEN = "http://ha", "t"
        ha.preview = lambda t: None
        ha._command = lambda command, wait: {"unique_id": "start_dishwasher"}

    def tearDown(self):
        ha.urllib.request.urlopen, ha.URL, ha.TOKEN, ha.preview, ha._command = self._old

    def answer_with(self, body=None, fail=None):
        test = self

        class R:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return body

        def urlopen(req, timeout):
            test.sent.append((req.full_url, json.loads(req.data), timeout))
            if fail:
                raise fail
            return R()
        ha.urllib.request.urlopen = urlopen

    def test_it_asks_the_built_in_agent_by_name(self):
        self.answer_with(json.dumps({"response": {
            "response_type": "action_done",
            "speech": {"plain": {"speech": " Turned on the TV "}},
            "data": {"success": [{"id": "media_player.tv"}], "failed": []}}}).encode())
        self.assertEqual(ha.assist("turn on the tv"),
                         ("Turned on the TV", "action_done", [], ""))
        # Named, so an AI agent that may be the default is never used.
        self.assertEqual(self.sent, [(
            "http://ha/api/conversation/process",
            {"text": "turn on the tv", "language": "en",
             "agent_id": "conversation.home_assistant"}, ha.ASSIST_WAIT)])

    def test_an_odd_answer_is_read_safely(self):
        for body in (b"", b"{}", b'{"response": {}}', b'{"response": {"speech": {}}}',
                     b"null"):
            self.answer_with(body)
            said, kind, failed, code = ha.assist("x")
            self.assertEqual((said, failed, code), ("", [], ""), body)
            self.assertIsNone(quick.house("x"))

    def test_not_sent_is_unavailable_and_the_model_may_try(self):
        self.answer_with(fail=urllib.error.URLError(socket.timeout("connect")))
        with self.assertRaises(ha.Unavailable) as e:
            ha.assist("turn on the tv")
        self.assertNotIsInstance(e.exception, ha.Late)
        self.assertIsNone(quick.answer("turn on the tv", lambda: None))

    def test_sent_but_late_is_handled_so_it_never_runs_twice(self):
        for fail in (socket.timeout("read"), ConnectionResetError("reset")):
            self.answer_with(fail=fail)
            with self.assertRaises(ha.Late):
                ha.assist("add milk to the shopping list")
            got = quick.answer("add milk to the shopping list", lambda: None)
            self.assertEqual((got["kind"], got["changed"]), ("home", True))
            self.assertIn("slow", got["text"])
        self.answer_with(b"not json")
        with self.assertRaises(ha.Late):
            ha.assist("x")

    def test_a_script_is_waited_for_and_its_answer_read(self):
        self.answer_with(json.dumps({
            "changed_states": [],
            "service_response": {"started": False, "answer": " The door is open. "},
        }).encode())
        self.assertEqual(ha.run_script("script.start_dishwasher"), "The door is open.")
        self.assertEqual(self.sent, [(
            "http://ha/api/services/script/start_dishwasher?return_response",
            {}, ha.ASSIST_WAIT)])

    def test_a_renamed_script_is_run_by_its_own_key(self):
        self.answer_with(b"{}")
        ha.run_script("script.renamed_by_a_person")
        self.assertIn("/script/start_dishwasher?", self.sent[0][0])

    def test_a_script_with_no_key_is_never_run(self):
        ha._command = lambda command, wait: None
        with self.assertRaises(ha.Unavailable) as raised:
            ha.run_script("script.x")
        self.assertIs(type(raised.exception), ha.Unavailable)
        self.assertEqual(self.sent, [])

    def test_a_script_with_an_odd_response_has_no_answer(self):
        for body in (b"[]", b"{}", b'{"service_response": null}',
                     b'{"service_response": {"answer": 5}}'):
            self.answer_with(body)
            self.assertEqual(ha.run_script("script.x"), "", body)

    def test_a_script_fails_in_three_ways(self):
        refused = urllib.error.HTTPError("http://ha", 500, "error", {}, None)
        failures = [(refused, ha.ScriptFailed),
                    (urllib.error.URLError("no connection"), ha.Unavailable),
                    (socket.timeout("read"), ha.Late)]
        for failure, expected in failures:
            self.answer_with(fail=failure)
            with self.assertRaises(ha.Unavailable) as raised:
                ha.run_script("script.x")
            self.assertIs(type(raised.exception), expected)

    def test_the_app_waits_longer_than_this(self):
        # The app gives the door 15 seconds (lib/api.dart quickPatience); a
        # connect and a read of 5 each fit, so the app never gives up first.
        self.assertLessEqual(ha.ASSIST_WAIT * 2, 15 - 3)
        # With a rewrite, the second ask starts by REWRITE_DEADLINE at most.
        self.assertLessEqual(quick.REWRITE_DEADLINE + ha.ASSIST_WAIT * 2, 15 - 1)
        # A script's key is looked up first.
        self.assertLessEqual(quick.REWRITE_DEADLINE + ha.SCRIPT_KEY_WAIT
                             + ha.ASSIST_WAIT * 2, 15 - 1)


if __name__ == "__main__":
    unittest.main()
