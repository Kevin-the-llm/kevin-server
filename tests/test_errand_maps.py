"""The navigate tool only fills in a fixed form; the app opens the maps app."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import maps  # noqa: E402


def form(answer):
    return json.loads(answer.splitlines()[0])


class Navigate(unittest.TestCase):
    def test_the_form_holds_the_place_and_mode(self):
        out = maps.navigate("  Target in   Springfield ", "walk")
        self.assertEqual(form(out), {"device": "maps", "do": "navigate",
                                     "to": "Target in Springfield", "mode": "walking"})
        self.assertIn("Target in Springfield", out.splitlines()[1])

    def test_driving_is_the_default_and_the_fallback(self):
        self.assertEqual(form(maps.navigate("Springfield"))["mode"], "driving")
        self.assertEqual(form(maps.navigate("Springfield", "teleport"))["mode"], "driving")

    def test_no_control_letters_and_no_long_place(self):
        out = maps.navigate("a\nb\x07c" + "x" * 300)
        f = form(out)
        self.assertNotIn("\n", f["to"])
        self.assertLessEqual(len(f["to"]), maps.MAX_PLACE)
        self.assertEqual(len(out.splitlines()), 2)

    def test_an_empty_place_is_refused(self):
        self.assertTrue(maps.navigate(" ").startswith("Not"))
        self.assertTrue(maps.navigate(None).startswith("Not"))


if __name__ == "__main__":
    unittest.main()
