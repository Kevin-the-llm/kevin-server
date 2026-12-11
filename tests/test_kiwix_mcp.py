#!/usr/bin/env python3
"""Tests for kiwix-mcp/server.py -- the chat's offline-Wikipedia tool.

Pins: the page wrapper's classes never drop the article (a substring match on
"toc" once did); citation marks, navboxes and reference sections are dropped;
exponents survive; one table row is one line; the infobox comes after the lead;
section reads and cuts; search results put title matches first; every reply
says the text is reference data, not instructions.

Run: python3 tests/test_kiwix_mcp.py
"""
import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("kiwix_mcp", os.path.join(ROOT, "kiwix-mcp", "server.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

PAGE = """<!DOCTYPE html>
<html class="client-nojs vector-toc-not-available"><head><title>Example Moon</title>
<style>.x{color:red}</style><script>var a = 1;</script></head>
<body class="mediawiki"><div id="content">
<div class="hatnote">For other uses, see Moon (disambiguation).</div>
<table class="infobox"><tr><th>Mass</th><td>7.3&times;10<sup>22</sup> kg</td></tr>
<tr><th>Names</th><td><ul><li>Luna</li><li>Selene</li></ul></td></tr></table>
<p>The <b>Example Moon</b> orbits a planet.<sup class="mw-ref reference"><a>[1]</a></sup></p>
<div class="thumb"><div class="thumbcaption">A picture caption</div></div>
<div class="mw-heading mw-heading2"><h2 id="Orbit">Orbit</h2><span class="mw-editsection">edit</span></div>
<p>It goes around once a month.</p>
<div class="mw-heading mw-heading2"><h2 id="References">References</h2></div>
<ol class="references"><li>A cited book</li></ol>
<p>Loose text in the references section.</p>
<table class="navbox"><tr><td>Navigation links</td></tr></table>
</div></body></html>"""


class ParseArticle(unittest.TestCase):
    def setUp(self):
        self.title, self.sections = S.parse_article(PAGE)
        self.text = "\n".join(t for _, t in self.sections)

    def test_title_and_lead_survive_wrapper_classes(self):
        self.assertEqual(self.title, "Example Moon")
        self.assertIn("The Example Moon orbits a planet.", self.sections[0][1])

    def test_noise_is_dropped(self):
        for junk in ("[1]", "var a", "color:red", "For other uses", "A picture caption",
                     "edit", "A cited book", "Loose text", "Navigation links"):
            self.assertNotIn(junk, self.text, junk)

    def test_exponent_kept_and_row_is_one_line(self):
        self.assertIn("Mass | 7.3×10^22 kg", self.text)
        self.assertIn("Names | - Luna - Selene", self.text)

    def test_section_order(self):
        self.assertEqual([n for n, _ in self.sections], ["", "Key facts", "Orbit"])


class Render(unittest.TestCase):
    def setUp(self):
        self.title, self.sections = S.parse_article(PAGE)

    def test_note_and_section_list(self):
        out = S.render_article(self.title, self.sections)
        self.assertTrue(out.startswith(S.NOTE))
        self.assertIn("Sections: Key facts, Orbit", out)

    def test_one_section(self):
        out = S.render_article(self.title, self.sections, section="orbit")
        self.assertIn("## Orbit\nIt goes around once a month.", out)
        self.assertNotIn("orbits a planet", out)

    def test_unknown_section_lists_the_real_ones(self):
        out = S.render_article(self.title, self.sections, section="Diet")
        self.assertIn("No section named 'Diet'. Sections: Key facts, Orbit", out)

    def test_cut_is_bounded_and_says_so(self):
        long = [("", "word " * 5000)]
        out = S.render_article("T", long, max_chars=999999)
        self.assertLess(len(out), S.MAX_CHARS + 600)
        self.assertIn("[Cut at %d characters" % S.MAX_CHARS, out)


class Search(unittest.TestCase):
    SUGGEST = """[{"value":"Moon","label":"<b>Moon</b>","kind":"path","path":"Moon"},
                  {"value":"moon ","label":"containing 'moon'...","kind":"pattern"}]"""
    RSS = """<?xml version="1.0"?><rss><channel>
      <item><title>Moon landing</title><link>/content/wikipedia/Moon_landing</link>
        <description>&lt;b&gt;Moon&lt;/b&gt; landing text</description></item>
      <item><title>Moon</title><link>/content/wikipedia/Moon</link>
        <description>The &lt;b&gt;Moon&lt;/b&gt; is</description></item>
      <item><title>Elsewhere</title><link>/content/otherbook/X</link></item>
    </channel></rss>"""

    def test_title_match_first_then_full_text_no_duplicates(self):
        hits = S.merge_results(S.parse_suggest(self.SUGGEST), S.parse_search(self.RSS), 5)
        self.assertEqual([h[0] for h in hits], ["Moon", "Moon landing"])
        self.assertEqual(hits[0][2], "The Moon is")   # snippet borrowed from full text

    def test_bad_input_is_empty_not_a_crash(self):
        self.assertEqual(S.parse_suggest("not json"), [])
        self.assertEqual(S.parse_search("<broken"), [])

    def test_to_path(self):
        self.assertEqual(S.to_path("  Apollo   11 "), "Apollo_11")


class TitlePath(unittest.TestCase):
    def test_a_title_cannot_step_out_of_the_book(self):
        def never_called(path, **params):
            raise AssertionError("asked the server for " + path)
        real_get = S._get
        self.addCleanup(setattr, S, "_get", real_get)
        S._get = never_called
        self.assertIn("No article", S.read_wikipedia("../../catalog/v2/entries"))


if __name__ == "__main__":
    unittest.main()
