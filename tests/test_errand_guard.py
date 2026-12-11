#!/usr/bin/env python3
"""Tests for errand-runner/guard.py: what an errand may touch.

The cases that matter are the ones that try to reach INTO the house from a
URL a person (or a model) typed.

Run: python3 tests/test_errand_guard.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "errand-runner"))
import guard  # noqa: E402

PUBLIC = {"example.com": ["93.184.216.34"], "api.weather.gov": ["23.52.1.10"],
          "shop.example": ["93.184.216.40", "2606:2800:220:1::1"],
          "rebind.example": ["93.184.216.34", "192.168.1.10"],
          "inside.example": ["10.0.0.5"], "meta.example": ["169.254.169.254"],
          "six.example": ["fd00::1"], "mapped.example": ["::ffff:10.0.0.1"]}


def resolve(host):
    if host not in PUBLIC:
        raise OSError("no such host")
    return PUBLIC[host]


def fetch(url, approved=()):
    return guard.decide({"type": "fetch", "url": url}, frozenset(approved),
                        resolve)[0]


class Fetch(unittest.TestCase):
    def test_new_public_site_asks_a_person(self):
        self.assertEqual(fetch("https://example.com/page"), guard.ASK)

    def test_approved_site_is_allowed(self):
        self.assertEqual(fetch("https://example.com/x", {"example.com"}),
                         guard.ALLOW)

    def test_builtin_service_is_allowed(self):
        self.assertEqual(fetch("https://api.weather.gov/points/1,2"), guard.ALLOW)

    def test_the_house_is_never_a_target(self):
        for url in ("http://localhost/", "http://localhost:8123/",
                    "http://127.0.0.1/", "http://192.168.1.10/admin",
                    "http://10.0.0.1/", "http://[::1]/", "http://0.0.0.0/",
                    "http://169.254.169.254/latest/meta-data",
                    "http://homeassistant.local/", "http://printer/",
                    "http://grafana.home/", "http://nas.lan/",
                    "http://2130706433/", "http://0x7f.1/"):
            self.assertEqual(fetch(url), guard.DENY, url)

    def test_an_ipv6_address_that_wraps_an_inner_one_is_not_public(self):
        for address in ("64:ff9b::c0a8:101", "2002:c0a8:101::1", "fec0::1"):
            self.assertFalse(guard.is_public(address), address)
        self.assertTrue(guard.is_public("2606:2800:220:1::1"))

    def test_an_approved_name_that_points_inside_is_denied(self):
        for host in ("inside.example", "meta.example", "six.example",
                     "mapped.example", "rebind.example"):
            # Approval does not help: the address is checked every time.
            self.assertEqual(fetch("https://%s/" % host, {host}), guard.DENY)

    def test_a_new_name_is_never_looked_up(self):
        looked_up = []

        def recording_resolve(host):
            looked_up.append(host)
            return ["93.184.216.34"]

        verdict = guard.decide(
            {"type": "fetch", "url": "https://secret-words.attacker.example/"},
            frozenset(), recording_resolve)[0]
        self.assertEqual(verdict, guard.ASK)
        self.assertEqual(looked_up, [])

    def test_an_approved_name_that_is_gone_is_denied(self):
        self.assertEqual(fetch("https://nosuchhost.example/",
                               {"nosuchhost.example"}), guard.DENY)

    def test_odd_urls_are_denied(self):
        for url in ("ftp://example.com/", "file:///etc/passwd", "example.com",
                    "https://example.com:8443/", "https://user:pw@example.com/",
                    "https://", "", "javascript:alert(1)"):
            self.assertEqual(fetch(url), guard.DENY, url)

    def test_host_is_compared_in_lower_case(self):
        self.assertEqual(fetch("https://EXAMPLE.com./x", {"example.com"}),
                         guard.ALLOW)


class Write(unittest.TestCase):
    def test_fenced_targets_only(self):
        for t in ("todo", "calendar", "reminder"):
            self.assertEqual(guard.decide({"type": "write", "target": t})[0],
                             guard.ALLOW)
        for t in ("email", "light", "lock", "", None):
            self.assertEqual(guard.decide({"type": "write", "target": t})[0],
                             guard.DENY)

    def test_unknown_actions_are_denied(self):
        for a in ({}, None, {"type": "shell"}, {"type": "send"}):
            self.assertEqual(guard.decide(a)[0], guard.DENY)


if __name__ == "__main__":
    unittest.main(verbosity=1)
