#!/usr/bin/env python3
"""Tests for the weather card (errand-runner/forecast.py). No network.

Run: python3 tests/test_errand_forecast.py
"""
import datetime as dt
import json
import os
import sys
import unittest
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import forecast  # noqa: E402

# Thursday, December 24, 2026, 12:20 in Iowa (UTC-6).
FIRST_DAY = dt.date(2026, 12, 24)
NOW = dt.datetime(2026, 12, 24, 18, 20, tzinfo=dt.timezone.utc).timestamp()
HOME = (41.72613, -93.60018)


def open_meteo(days=16):
    """An answer with Open-Meteo's shape: day N is N degrees warmer."""
    hours = []
    for day in range(days):
        for hour in range(24):
            hours.append((FIRST_DAY + dt.timedelta(days=day), hour, 10 + day))
    dates = [FIRST_DAY + dt.timedelta(days=day) for day in range(days)]
    return {
        "utc_offset_seconds": -6 * 3600,
        "current": {"temperature_2m": 17.6, "weather_code": 0, "is_day": 1},
        "hourly": {
            "time": ["%sT%02d:00" % (date, hour) for date, hour, _ in hours],
            "temperature_2m": [temp + 0.4 for _, _, temp in hours],
            "precipitation_probability": [5 for _ in hours],
            "weather_code": [0 for _ in hours],
            "is_day": [1 if 8 <= hour < 17 else 0 for _, hour, _ in hours],
            "wind_speed_10m": [12.2 for _ in hours],
            "wind_direction_10m": [268 for _ in hours],
        },
        "daily": {
            "time": [date.isoformat() for date in dates],
            "weather_code": [2, 3, 73] + [0] * (days - 3),
            "temperature_2m_max": [18.2 + day for day in range(days)],
            "temperature_2m_min": [13.1 + day for day in range(days)],
            "precipitation_probability_max": [15, 10, 60] + [0] * (days - 3),
            "wind_speed_10m_max": [19.0] * days,
            "wind_direction_10m_dominant": [270] * days,
        },
    }


CITIES = [
    {"name": "Springfield", "admin1": "Missouri", "country": "United States",
     "country_code": "US", "latitude": 37.2, "longitude": -93.3},
    {"name": "Springfield", "admin1": "Illinois", "country": "United States",
     "country_code": "US", "latitude": 39.8, "longitude": -89.6},
]


class Fake(unittest.TestCase):
    def setUp(self):
        forecast._cache.clear()
        forecast._town_names.clear()
        self.asked = []
        self.answer = open_meteo()
        self.cities = CITIES

    def fetch(self, url):
        self.asked.append(url)
        if url.startswith(forecast.GEOCODE_URL):
            return json.dumps({"results": self.cities})
        if url.startswith("https://api.weather.gov/"):
            return json.dumps({"properties": {"relativeLocation": {
                "properties": {"city": "Ankeny", "state": "IA"}}}})
        return json.dumps(self.answer)

    def look(self, **asked):
        asked.setdefault("now", NOW)
        found = forecast.look(self.fetch, lambda: HOME, **asked)
        return json.loads(found["form"]), found["text"]


class Card(Fake):
    def test_today_is_hour_by_hour_from_this_hour(self):
        card, text = self.look()
        self.assertEqual((card["span"], card["place"]), ("hours", "Ankeny, IA"))
        self.assertEqual(card["now"], {"temp": 18, "sky": "clear",
                                       "text": "Sunny", "day": True})
        self.assertEqual(len(card["hours"]), 24)
        self.assertEqual(card["hours"][0], {
            "at": "2026-12-24T12:00", "sky": "clear", "day": True, "temp": 10,
            "chance": 5, "wind": 12, "from": "W"})
        self.assertFalse(card["hours"][5]["day"])
        self.assertEqual(text, "It is 18°F and sunny in Ankeny, IA. Today's high "
                               "is 18° and the low is 13°. The chance of snow is 15%.")

    def test_several_days_are_day_by_day(self):
        card, text = self.look(days=7)
        self.assertEqual(card["span"], "days")
        self.assertNotIn("hours", card)
        self.assertEqual(len(card["days"]), 7)
        self.assertEqual(card["days"][2], {
            "at": "2026-12-26", "sky": "snow", "text": "Snow", "high": 20,
            "low": 15, "chance": 60, "wind": 19, "from": "W"})
        self.assertIn("From Thursday to Wednesday, December 30 in Ankeny, IA", text)
        self.assertIn("The best chance of snow is Saturday, at 60%.", text)

    def test_another_day_is_that_whole_day_and_has_no_now(self):
        card, text = self.look(day="tomorrow")
        self.assertNotIn("now", card)
        self.assertEqual(card["hours"][0]["at"], "2026-12-25T00:00")
        self.assertEqual(card["hours"][-1]["at"], "2026-12-25T23:00")
        self.assertTrue(text.startswith("Friday in Ankeny, IA: cloudy, with a high"))

    def test_the_days_a_person_names(self):
        thursday = FIRST_DAY
        for word, want in (("today", 24), ("Tonight", 24), ("thursday", 24),
                           ("weekend", 26), ("saturday", 26), ("monday", 28),
                           ("2026-12-30", 30)):
            self.assertEqual(forecast.first_date(word, thursday).day, want, word)
        sunday = dt.date(2026, 12, 27)
        self.assertEqual(forecast.first_date("weekend", sunday), sunday)

    def test_a_weekend_is_two_days(self):
        card, _ = self.look(day="weekend")
        self.assertEqual([day["at"] for day in card["days"]],
                         ["2026-12-26", "2026-12-27"])

    def test_a_weekend_on_a_sunday_is_only_that_sunday(self):
        card, _ = self.look(day="weekend", days=2, now=NOW + 3 * 24 * 3600)
        self.assertEqual([day["at"] for day in card["days"]], ["2026-12-27"])
        self.assertEqual(card["span"], "hours")

    def test_a_day_out_of_reach_is_refused(self):
        for day in ("2027-02-01", "2026-12-01", "someday"):
            with self.assertRaises(forecast.NoForecast):
                self.look(day=day)

    def test_empty_last_days_are_left_out(self):
        self.answer["daily"]["temperature_2m_max"][15] = None
        card, _ = self.look(days=16)
        self.assertEqual(len(card["days"]), 15)

    def test_a_day_without_hours_still_has_a_card(self):
        self.answer["hourly"]["temperature_2m"] = [None] * (16 * 24)
        card, _ = self.look(day="monday")
        self.assertEqual((card["span"], len(card["days"])), ("days", 1))


class Place(Fake):
    def test_a_city_is_found_in_the_state_that_was_said(self):
        for asked in ({"city": "Springfield", "region": "IL"},
                      {"city": "Springfield", "region": "Illinois"},
                      {"city": "Springfield, IL"}):
            card, _ = self.look(**asked)
            self.assertEqual(card["place"], "Springfield, IL", asked)

    def test_an_unknown_city_is_refused(self):
        self.cities = []
        with self.assertRaises(forecast.NoForecast):
            self.look(city="Nowhereville")

    def test_a_locked_phone_never_learns_the_town(self):
        card, text = self.look(show_town=False)
        self.assertEqual(card["place"], "")
        self.assertNotIn("Ankeny", text)
        self.assertFalse(any("weather.gov" in url for url in self.asked))

    def test_no_town_name_is_home(self):
        real_fetch = self.fetch

        def fetch(url):
            if "weather.gov" in url:
                raise OSError("no answer")
            return real_fetch(url)
        found = forecast.look(fetch, lambda: HOME, now=NOW)
        self.assertEqual(json.loads(found["form"])["place"], "Home")
        self.assertTrue(found["text"].startswith("It is 18°F and sunny. "))

    def test_a_missing_town_name_is_asked_again_after_15_minutes(self):
        point = (round(HOME[0], 2), round(HOME[1], 2))
        just_now = forecast.time.time()
        forecast._town_names[point] = (just_now, "Home")
        self.assertEqual(forecast.town_name(*point, self.fetch), "Home")
        forecast._town_names[point] = (just_now - forecast.FRESH, "Home")
        self.assertEqual(forecast.town_name(*point, self.fetch), "Ankeny, IA")

    def test_the_exact_home_never_goes_to_open_meteo(self):
        self.look()
        sent = [url for url in self.asked if "open-meteo" in url]
        point = urllib.parse.parse_qs(urllib.parse.urlsplit(sent[0]).query)
        self.assertEqual((point["latitude"], point["longitude"]),
                         (["41.73"], ["-93.6"]))

    def test_the_services_are_asked_once_for_the_same_place(self):
        self.look()
        self.look(days=7)
        self.assertEqual(len(self.asked), 2)


class Tool(Fake):
    def test_the_form_is_the_first_line(self):
        found = forecast.look(self.fetch, lambda: HOME, now=NOW)
        first, words = forecast.tool_answer(found).split("\n")
        self.assertEqual(json.loads(first)["device"], "weather")
        self.assertIn("The chat shows a card", words)


if __name__ == "__main__":
    unittest.main()
