#!/usr/bin/env python3
"""Tests for errand-runner/nudges.py: what is worth a nudge, and the limits.

Run: python3 tests/test_errand_nudges.py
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
os.environ["ERRAND_DB"] = os.path.join(tempfile.mkdtemp(), "n.db")
os.environ["CHAT_URL"] = "http://librechat.invalid"
os.environ["NUDGE_AGENT_ID"] = "agent_qa"
os.environ["NUDGE_API_KEY"] = "key"

import nudges
import push  # noqa: E402
import store  # noqa: E402

NOW = dt.datetime(2026, 11, 14, 7, 5, tzinfo=dt.timezone(dt.timedelta(hours=-6)))
EVENTS = [{"summary": "Dentist", "start": "2026-11-15T09:00:00-06:00"}]
FORECAST = [
    {"name": "Today", "startTime": "2026-11-14T06:00:00-06:00", "temperature": 55,
     "probabilityOfPrecipitation": {"value": 20}},
    {"name": "Tonight", "startTime": "2026-11-14T18:00:00-06:00", "temperature": 28,
     "probabilityOfPrecipitation": {"value": 80}},
]
FACTS = ["The car registration is due 2026-11-18.",
         "Library books go back on November 30.",
         "The wifi password is on the fridge."]


def cands(todos=()):
    return nudges.candidates(NOW, EVENTS, FORECAST, list(todos), FACTS)


class Candidates(unittest.TestCase):
    def test_what_is_gathered_and_in_which_order(self):
        texts = [c["text"] for c in cands()]
        self.assertIn("Dentist", texts[0])                    # events first
        self.assertTrue(any("80% chance of rain" in t for t in texts))
        self.assertTrue(any("drops to 28" in t for t in texts))
        self.assertTrue(any("registration" in t for t in texts))
        self.assertFalse(any("Library" in t for t in texts))  # 16 days away
        self.assertFalse(any("wifi" in t for t in texts))     # no date

    def test_a_long_todo_list_is_mentioned_once_a_week(self):
        self.assertFalse(any("to-do" in c["text"] for c in cands(["a"] * 4)))
        c = [c for c in cands(["a"] * 6) if "to-do" in c["text"]]
        self.assertEqual(len(c), 1)
        self.assertIn("6 open items", c[0]["text"])

    def test_dates_are_read_from_plain_sentences(self):
        d = nudges._dates_in("Due 2026-11-18, or December 3 at the latest. "
                             "Not 2026-13-40.", NOW.date())
        self.assertEqual(d, [dt.date(2026, 11, 18), dt.date(2026, 12, 3)])


class Limits(unittest.TestCase):
    def setUp(self):
        store.init()
        with store._lock, store._db() as c:
            for t in ("activity", "told", "mutes"):
                c.execute("DELETE FROM " + t)
        nudges.gather = lambda now: (EVENTS, FORECAST, [], FACTS)
        nudges.worker.personal_facts = lambda owner: []
        nudges.TIMES = [6, 17]

    def nudged(self, owner):
        return [a["detail"] for a in store.activity(owner) if a["what"] == "nudge"]

    def test_a_person_with_their_own_place_gets_its_weather(self):
        dry = [{"name": "Tonight", "startTime": "2026-11-14T18:00:00-06:00",
                "temperature": 50, "probabilityOfPrecipitation": {"value": 0}}]
        store.set_place("alex", "80202", 39.75, -104.99)
        try:
            nudges.run({"alex", "sam"}, NOW, forecast_of=lambda owner: dry)
            alex, sam = " ".join(self.nudged("alex")), " ".join(self.nudged("sam"))
            self.assertNotIn("rain", alex.lower())       # the house's rain is not his
            self.assertIn("rain", sam.lower())           # sam has the house's weather
        finally:
            store.clear_place("alex")

    def test_their_own_rain_is_told_even_after_the_houses(self):
        nudges.run({"alex"}, NOW)                         # the house's rain, told
        self.assertIn("rain", " ".join(self.nudged("alex")).lower())
        store.set_place("alex", "80202", 39.75, -104.99)
        try:
            with store._lock, store._db() as c:
                c.execute("DELETE FROM activity")
            nudges.run({"alex"}, NOW.replace(hour=17), forecast_of=lambda o: FORECAST)
            self.assertIn("rain", " ".join(self.nudged("alex")).lower())
        finally:
            store.clear_place("alex")

    def test_one_planned_nudge_holds_several_things_and_nothing_twice(self):
        self.assertEqual(nudges.run({"alex", "sam"}, NOW), 2)
        said = self.nudged("alex")
        self.assertEqual(len(said), 1)
        self.assertEqual(len(said[0].split("\n")), nudges.SLOT_ITEMS)
        nudges.run({"alex"}, NOW.replace(hour=17))
        lines = [ln for t in self.nudged("alex") for ln in t.split("\n")]
        self.assertEqual(len(lines), len(set(lines)))      # nothing repeated

    def test_four_a_day_at_most(self):
        for h in range(6, 22):
            nudges.gather = lambda now, h=h: (
                [{"summary": "Call %d" % h,
                  "start": now.replace(minute=30).isoformat()}], [], [], [])
            nudges.run({"alex"}, NOW.replace(hour=h), adhoc=h not in (6, 17))
        self.assertEqual(len(self.nudged("alex")), nudges.MAX_PER_DAY)

    def test_ad_hoc_keeps_room_for_the_evening_nudge(self):
        nudges.gather = lambda now: ([], [], [], [])
        nudges.run({"alex"}, NOW.replace(hour=6))          # nothing to say
        for h in range(7, 17):
            nudges.gather = lambda now, h=h: (
                [{"summary": "Call %d" % h,
                  "start": now.replace(minute=30).isoformat()}], [], [], [])
            nudges.run({"alex"}, NOW.replace(hour=h), adhoc=True)
        self.assertEqual(len(self.nudged("alex")), 3)      # one left for 5 PM

    def test_ad_hoc_sends_only_urgent_things(self):
        nudges.run({"alex"}, NOW.replace(hour=10), adhoc=True)
        self.assertEqual(self.nudged("alex"), [])          # dentist is tomorrow
        nudges.gather = lambda now: ([{"summary": "Dentist",
                                       "start": "2026-11-14T11:00:00-06:00"}],
                                     FORECAST, [], FACTS)
        nudges.run({"alex"}, NOW.replace(hour=10), adhoc=True)
        self.assertEqual(len(self.nudged("alex")), 1)
        self.assertNotIn("rain", self.nudged("alex")[0])

    def test_a_personal_fact_reaches_its_owner_and_nobody_else(self):
        nudges.gather = lambda now: ([], [], [], [])        # nothing shared
        mine = {"alex": ["Passport renewal is due 2026-11-17."], "sam": []}
        nudges.run({"alex", "sam"}, NOW,
                   personal_of=lambda o, now: nudges.personal(o, now, mine[o]))
        self.assertTrue(any("Passport" in t for t in self.nudged("alex")))
        self.assertEqual(self.nudged("sam"), [])

    def test_no_nudge_is_made_in_a_persons_own_quiet_hours(self):
        store.set_quiet_hours("alex", NOW.hour, (NOW.hour + 1) % 24)
        try:
            nudges.run({"alex", "sam"}, NOW)
            self.assertEqual(self.nudged("alex"), [])      # nothing to go stale
            self.assertTrue(self.nudged("sam"))
            store.clear_quiet_hours("alex")
            nudges.run({"alex"}, NOW)
            self.assertTrue(self.nudged("alex"))           # nothing was marked told
        finally:
            store.clear_quiet_hours("alex")

    def test_a_muted_word_stops_those_nudges(self):
        store.mute("alex", "Rain")
        store.mute("alex", "dentist")
        nudges.run({"alex", "sam"}, NOW)
        self.assertFalse(any("rain" in t.lower() or "dentist" in t.lower()
                             for t in self.nudged("alex")))
        self.assertTrue(any("Dentist" in t for t in self.nudged("sam")))


class Wording(unittest.TestCase):
    PICKED = [{"key": "a", "text": "Tonight: 80% chance of rain."},
              {"key": "b", "text": "Coming up 2026-11-18: registration due."}]

    def test_good_model_answer_is_used(self):
        out = nudges.word(self.PICKED, lambda p: 'Sure! ["Take an umbrella '
                          'tonight: 80% chance of rain.", "The registration is '
                          'due on 2026-11-18."]')
        self.assertEqual(out[0], "Take an umbrella tonight: 80% chance of rain.")

    def test_bad_model_answers_fall_back_to_plain_text(self):
        plain = [c["text"] for c in self.PICKED]
        for bad in ("I cannot help with that.", '["only one"]', "[1, 2]",
                    '["", ""]', '["x" * 999, "y"]'):
            self.assertEqual(nudges.word(self.PICKED, lambda p, b=bad: b), plain)

        def down(prompt):
            raise OSError("model is not there")
        self.assertEqual(nudges.word(self.PICKED, down), plain)

    def test_a_rewrite_that_changes_a_number_is_dropped(self):
        out = nudges.word(self.PICKED, lambda p: '["Tonight: 30% chance of '
                          'rain, enjoy!", "The registration is due 2026-11-18."]')
        self.assertEqual(out[0], "Tonight: 80% chance of rain.")
        self.assertIn("2026-11-18", out[1])


class Schedule(unittest.TestCase):
    def test_ad_hoc_times(self):
        nudges.TIMES = [6, 17]
        # Another test file turns quiet hours off; this test needs them.
        push.QUIET_FROM, push.QUIET_TO = 22, 6
        self.assertFalse(nudges.adhoc_due(NOW.replace(hour=5), None))
        self.assertTrue(nudges.adhoc_due(NOW.replace(hour=9), None))
        last = NOW.replace(hour=9).isoformat()
        self.assertFalse(nudges.adhoc_due(NOW.replace(hour=9, minute=20), last))
        self.assertTrue(nudges.adhoc_due(NOW.replace(hour=9, minute=35), last))
        self.assertFalse(nudges.adhoc_due(NOW.replace(hour=23), last))   # quiet

    def test_a_planned_nudge_held_by_quiet_hours_comes_when_they_end(self):
        nudges.TIMES = [6, 17]
        push.QUIET_FROM, push.QUIET_TO = 22, 6
        store.init()
        with store._lock, store._db() as c:
            c.execute("DELETE FROM activity WHERE owner='system'")
        store.set_quiet_hours("late", 21, 7)
        try:
            six = NOW.replace(hour=6, minute=5)
            self.assertEqual(nudges.planned_ready(six, {"late", "early"}), ["early"])
            nudges.mark_planned(["early"], six)
            seven = NOW.replace(hour=7, minute=1)
            self.assertEqual(nudges.planned_ready(seven, {"late", "early"}), ["late"])
            nudges.mark_planned(["late"], seven)
            self.assertEqual(nudges.planned_ready(NOW.replace(hour=8), {"late", "early"}), [])
        finally:
            store.clear_quiet_hours("late")

    def test_ad_hoc_runs_while_anyone_is_awake(self):
        nudges.TIMES = [6, 17]
        push.QUIET_FROM, push.QUIET_TO = 22, 6
        store.init()
        store.set_quiet_hours("owl", 1, 6)                  # a short window
        try:
            late = NOW.replace(hour=23)
            self.assertTrue(nudges.adhoc_due(late, None, {"owl", "lark"}))
            self.assertFalse(nudges.adhoc_due(late, None, {"lark"}))   # household hours
            self.assertFalse(nudges.adhoc_due(NOW.replace(hour=2), None, {"owl"}))
        finally:
            store.clear_quiet_hours("owl")

    def test_due_once_per_slot(self):
        nudges.TIMES = [7, 16]
        self.assertFalse(nudges.due(NOW.replace(hour=6), None))
        self.assertTrue(nudges.due(NOW, None))
        self.assertFalse(nudges.due(NOW.replace(hour=9), NOW.isoformat()))
        self.assertTrue(nudges.due(NOW.replace(hour=16, minute=1), NOW.isoformat()))


class ThroughLibreChat(unittest.TestCase):
    """The nudge model is LibreChat's tool-less agent, never Ollama."""

    def test_the_agent_is_asked_with_its_key(self):
        sent = []

        def fake_urlopen(request, timeout):
            sent.append(request)
            answer = {"choices": [{"message": {"content": '["Hi"]'}}]}
            return io.BytesIO(json.dumps(answer).encode())

        with mock.patch.object(nudges.urllib.request, "urlopen", fake_urlopen):
            self.assertEqual(nudges._ask_model("word this"), '["Hi"]')
        request = sent[0]
        self.assertEqual(request.full_url,
                         "http://librechat.invalid/api/agents/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer key")
        body = json.loads(request.data)
        self.assertEqual(body["model"], "agent_qa")
        self.assertEqual(body["messages"], [{"role": "user", "content": "word this"}])

    def test_open_webui_is_asked_at_its_own_path(self):
        sent = []

        def fake_urlopen(request, timeout):
            sent.append(request)
            answer = {"choices": [{"message": {"content": '["Hi"]'}}]}
            return io.BytesIO(json.dumps(answer).encode())

        with mock.patch.object(nudges, "CHAT_SERVER", "openwebui"), \
                mock.patch.object(nudges.urllib.request, "urlopen", fake_urlopen):
            nudges._ask_model("word this")
        self.assertEqual(sent[0].full_url, "http://librechat.invalid/api/chat/completions")

    def test_no_agent_means_plain_words(self):
        with mock.patch.object(nudges, "NUDGE_AGENT", ""):
            picked = [{"text": "Dentist tomorrow at 9."}]
            self.assertEqual(nudges.word(picked, ask=lambda p: 1 / 0), ["Dentist tomorrow at 9."])


if __name__ == "__main__":
    unittest.main(verbosity=1)
