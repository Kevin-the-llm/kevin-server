#!/usr/bin/env python3
"""Tests for the script that copies Home Assistant's to-dos into Kevin Tasks.

Run: python3 tests/test_import_ha_todos.py
"""
import contextlib
import importlib.util
import io
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))
os.environ["TZ"] = "UTC"

import ha  # noqa: E402
import tasks  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "import_ha_todos", os.path.join(ROOT, "scripts", "import-ha-todos.py"))
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

ITEMS = [
    {"uid": "1", "summary": "Buy\nmilk", "status": "needs_action"},
    {"uid": "2", "summary": "Pay", "due": "2026-11-15", "description": "The big one"},
    {"uid": "3", "summary": "Call", "due": "2026-11-15T17:30:00+02:00"},
]


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.added = []
        self.refused_titles = set()
        self.patch(tasks, "is_on", lambda: True)
        self.patch(tasks, "add_once", self.add_once)
        self.home_assistant = self.patch(ha, "_call", mock.Mock(return_value={
            "service_response": {ha.TODO: {"items": ITEMS}}}))

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def add_once(self, person, fields, key):
        if fields["title"] in self.refused_titles:
            raise tasks.Unavailable("Kevin Tasks refused it (400).")
        self.added.append((person, fields, key))

    def run_script(self, *arguments):
        """Returns the exit code and what the script printed."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = script.main(list(arguments))
        return exit_code, output.getvalue()

    def test_copies_each_item_and_keeps_the_order(self):
        exit_code, output = self.run_script("alex@x")
        self.assertEqual((exit_code, output), (0, "3 to-dos are in Kevin Tasks.\n"))
        self.assertEqual([fields for _person, fields, _key in self.added], [
            {"title": "Call", "date": "2026-11-15", "time": "15:30"},
            {"title": "Pay", "date": "2026-11-15", "notes": "The big one"},
            {"title": "Buy milk"},
        ])

    def test_only_reads_from_home_assistant(self):
        self.run_script("alex@x")
        paths = [call.args[1] for call in self.home_assistant.call_args_list]
        self.assertEqual(paths, ["/api/services/todo/get_items?return_response"])

    def test_a_second_run_sends_the_same_keys(self):
        self.run_script("alex@x")
        self.run_script("alex@x")
        keys = [key for _person, _fields, key in self.added]
        self.assertEqual(keys[:3], keys[3:])
        self.assertEqual(len(set(keys)), 3)

    def test_says_which_item_was_refused_without_its_words(self):
        self.refused_titles = {"Pay"}
        exit_code, output = self.run_script("alex@x")
        self.assertEqual(exit_code, 1)
        self.assertIn("2 to-dos are in Kevin Tasks.", output)
        self.assertIn("counted from the top of the list: 2\n", output)
        self.assertNotIn("Pay", output)

    def test_stops_for_a_person_without_kevin_tasks(self):
        missing = tasks.Missing("This person has not opened Kevin Tasks yet.")
        self.patch(tasks, "add_once", mock.Mock(side_effect=missing))
        exit_code, output = self.run_script("alex@x")
        self.assertEqual((exit_code, output), (1, "This person has not opened Kevin Tasks yet.\n"))

    def test_needs_a_person_and_kevin_tasks(self):
        self.assertEqual(self.run_script()[0], 2)
        self.patch(tasks, "is_on", lambda: False)
        self.assertEqual(self.run_script("alex@x")[0], 2)
        self.assertEqual(self.added, [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
