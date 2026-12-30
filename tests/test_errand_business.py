#!/usr/bin/env python3
"""Tests for the search for a business's opening hours. No network: the web
guard is replaced by a fake.

Run: python3 tests/test_errand_business.py
"""
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import business  # noqa: E402

LIBRARY = {"title": "Ames Library", "url": "https://library.example/hours", "content": "Mon-Thu 9am-9pm"}


class Question(unittest.TestCase):
    def test_a_name_and_a_town_are_needed(self):
        self.assertEqual(business.read_question({"name": " Oak  Cafe ", "town": "Ames, IA"}),
                         ("Oak Cafe", "Ames, IA"))
        for body in (None, [], {}, {"name": "Oak"}, {"name": "Oak", "town": "!"}, {"name": 5, "town": "Ames"}):
            with self.subTest(body=body):
                self.assertIsNone(business.read_question(body))

    def test_marks_for_the_search_engine_are_taken_out(self):
        name, _town = business.read_question({"name": '!!g site:x "Yahoo!"\n', "town": "Ames"})
        self.assertEqual(name, "g site x Yahoo")


class FindHours(unittest.TestCase):
    def find(self, answer):
        """The results, and how the web guard was asked."""
        with mock.patch.object(business, "WEB_GUARD_URL", "http://guard/mcp"), \
                mock.patch.object(business.worker, "mcp_text", return_value=answer) as asked:
            return business.find_hours(("Ames Library", "Ames, IA"), "ann@x.org"), asked

    def test_only_the_name_and_town_go_out(self):
        found, asked = self.find(json.dumps({"results": [LIBRARY]}))
        self.assertEqual(found, [{"title": "Ames Library", "text": "Mon-Thu 9am-9pm",
                                  "url": "https://library.example/hours"}])
        _url, tool, headers, arguments = asked.call_args.args
        self.assertEqual(tool, "searxng_web_search")
        self.assertEqual(headers["X-User-Email"], "ann@x.org")
        self.assertEqual(arguments["query"], "Ames Library Ames, IA opening hours")

    def test_nothing_found_is_no_error(self):
        for answer in ("", "No results found", '{"error": "x"}', '{"results": []}',
                       '{"results": null}', '{"results": {}}', '{"results": ["x"]}'):
            with self.subTest(answer=answer):
                self.assertEqual(self.find(answer)[0], [])

    def test_only_web_addresses_come_back(self):
        found, _asked = self.find(json.dumps({"results": [dict(LIBRARY, url="javascript:alert(1)")]}))
        self.assertEqual(found, [])

    def test_without_a_web_guard_it_says_so(self):
        with self.assertRaises(ValueError):
            business.find_hours(("Ames Library", "Ames"), "ann@x.org")


if __name__ == "__main__":
    unittest.main()
