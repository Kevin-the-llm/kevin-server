"""The music tools only fill in a fixed form; the app on the device acts."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import music  # noqa: E402


def form(answer):
    return json.loads(answer.splitlines()[0])


class Play(unittest.TestCase):
    def test_the_form_holds_the_search(self):
        out = music.play("  calm   piano ")
        self.assertEqual(form(out), {"device": "music", "do": "play", "search": "calm piano"})
        self.assertIn("calm piano", out.splitlines()[1])

    def test_no_control_letters_and_no_long_search(self):
        out = music.play("a\nb\x07c" + "x" * 300)
        f = form(out)
        self.assertNotIn("\n", f["search"])
        self.assertNotIn("\x07", f["search"])
        self.assertLessEqual(len(f["search"]), music.MAX_SEARCH)
        self.assertEqual(len(out.splitlines()), 2)

    def test_an_empty_search_is_refused(self):
        self.assertTrue(music.play(" ").startswith("Not"))
        self.assertTrue(music.play(None).startswith("Not"))


class Control(unittest.TestCase):
    def test_each_action(self):
        for a in music.ACTIONS:
            self.assertEqual(form(music.control(a)), {"device": "music", "do": a})

    def test_what_people_say(self):
        self.assertEqual(form(music.control("Stop"))["do"], "pause")
        self.assertEqual(form(music.control("volume up"))["do"], "volume_up")
        self.assertEqual(form(music.control("skip"))["do"], "next")

    def test_anything_else_is_refused(self):
        self.assertTrue(music.control("delete everything").startswith("Not"))
        self.assertTrue(music.control("").startswith("Not"))


if __name__ == "__main__":
    unittest.main()
