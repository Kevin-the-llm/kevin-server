#!/usr/bin/env python3
"""Tests for the weather answer the app gets. No network.

Run: python3 tests/test_errand_weather.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import weather  # noqa: E402
import zips  # noqa: E402


def period(text, chance=None, temp=50, day=True):
    return {"shortForecast": text, "temperature": temp, "temperatureUnit": "F",
            "isDaytime": day, "probabilityOfPrecipitation": {"value": chance}}


class Sky(unittest.TestCase):
    def test_words_become_one_sky(self):
        for text, chance, want in [
                ("Sunny", 0, "clear"),
                ("Mostly Clear", 0, "clear"),
                ("Partly Sunny", 0, "clear"),
                ("Mostly Cloudy", 0, "cloudy"),
                ("Overcast", 0, "cloudy"),
                ("Light Rain", 80, "rain"),
                ("Rain Showers Likely", 70, "rain"),
                ("Drizzle", 60, "rain"),
                ("Heavy Snow", 90, "snow"),
                ("Rain And Snow", 80, "snow"),
                ("Freezing Rain", 80, "snow"),
                ("Showers And Thunderstorms", 80, "storm"),
                ("Patchy Fog", 0, "fog"),
                ("Sunny And Breezy", 0, "wind"),
                ("", 0, "clear"),
                (None, None, "clear")]:
            self.assertEqual(weather.sky(text, chance), want, text)

    def test_a_small_chance_of_rain_is_not_rain(self):
        self.assertEqual(weather.sky("Slight Chance Rain Showers", 20), "cloudy")
        self.assertEqual(weather.sky("Chance Rain Showers", 40), "cloudy")
        self.assertEqual(weather.sky("Chance Rain Showers", 50), "rain")
        self.assertEqual(weather.sky("Slight Chance Snow", 20), "cloudy")
        self.assertEqual(weather.sky("Chance T-storms", 30), "cloudy")
        self.assertEqual(weather.sky("Sunny then Slight Chance Showers", 20),
                         "clear")

    def test_every_answer_is_a_known_sky(self):
        for text in ("Tornado", "Hot", "Frost", "Blowing Dust", "???"):
            self.assertIn(weather.sky(text, 0), weather.SKIES)


class Answer(unittest.TestCase):
    def setUp(self):
        weather._last.clear()

    def test_the_first_period_is_now(self):
        got = weather.from_periods([period("Light Rain", 80, 41, False),
                                    period("Sunny", 0, 60)])
        self.assertEqual(got, {"sky": "rain", "text": "Light Rain", "temp": 41,
                               "unit": "F", "rain_chance": 80, "day": False})

    def test_no_place_is_in_the_answer(self):
        got = weather.from_periods([dict(period("Sunny"), name="Tonight",
                                         detailedForecast="near Springfield")])
        self.assertEqual(set(got), {"sky", "text", "temp", "unit",
                                    "rain_chance", "day"})

    def test_no_periods_is_no_answer(self):
        self.assertIsNone(weather.from_periods([]))
        self.assertIsNone(weather.now(lambda: [], clock=lambda: 1000.0))

    def test_the_service_is_asked_once_in_30_minutes(self):
        asked = []

        def forecast():
            asked.append(1)
            return [period("Sunny")]
        t = [1000.0]
        for _ in range(5):
            self.assertEqual(weather.now(forecast, lambda: t[0])["sky"], "clear")
            t[0] += 300
        self.assertEqual(len(asked), 1)
        t[0] += 1800
        weather.now(forecast, lambda: t[0])
        self.assertEqual(len(asked), 2)

    def test_each_place_has_its_own_answer(self):
        rain = weather.now(lambda: [period("Light Rain", 90)], lambda: 1000.0,
                           place="house")
        sun = weather.now(lambda: [period("Sunny")], lambda: 1000.0, place="80202")
        self.assertEqual((rain["sky"], sun["sky"]), ("rain", "clear"))
        self.assertEqual(weather.now(lambda: [], lambda: 1100.0, place="house")["sky"],
                         "rain")

    def test_a_dead_service_gives_the_last_answer_for_3_hours(self):
        def dead():
            raise OSError("no answer")
        weather.now(lambda: [period("Light Rain", 90)], lambda: 1000.0)
        self.assertEqual(weather.now(dead, lambda: 1000.0 + 3600)["sky"], "rain")
        self.assertIsNone(weather.now(dead, lambda: 1000.0 + 4 * 3600))

    def test_a_dead_service_at_the_start_is_no_answer(self):
        def dead():
            raise OSError("no answer")
        self.assertIsNone(weather.now(dead, lambda: 1000.0))


class Zips(unittest.TestCase):
    def test_a_zip_code_is_cleaned(self):
        self.assertEqual(zips.clean(" 62701 "), "62701")
        self.assertEqual(zips.clean("62701-1234"), "62701")
        for bad in ("6270", "627010", "6270a", "", None, "62701-12"):
            self.assertIsNone(zips.clean(bad), bad)

    def test_a_known_zip_has_a_point_and_an_unknown_one_none(self):
        lat, lon = zips.point("80202")                   # Denver
        self.assertTrue(39 < lat < 40 and -106 < lon < -104)
        self.assertIsNone(zips.point("00000"))


if __name__ == "__main__":
    unittest.main()
