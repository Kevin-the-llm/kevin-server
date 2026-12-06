#!/usr/bin/env python3
"""Tests for the app's ears and mouth (speech to text, text to speech).

No network: Home Assistant is replaced by a fake.

Run: python3 tests/test_errand_voice.py
"""
import json
import os
import struct
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import ha  # noqa: E402
import voice  # noqa: E402


def wav(rate=16000, channels=1, bits=16, kind=1, seconds=0.1, extra=b""):
    data = b"\0" * int(rate * channels * bits // 8 * seconds)
    fmt = struct.pack("<HHIIHH", kind, channels, rate,
                      rate * channels * bits // 8, channels * bits // 8, bits)
    body = b"WAVE" + extra + b"fmt " + struct.pack("<I", 16) + fmt + \
        b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class Hear(unittest.TestCase):
    def test_the_words_come_back_and_the_sound_goes_to_the_house(self):
        seen = []

        def house(method, path, body, headers):
            seen.append((method, path, len(body), headers))
            return "application/json", json.dumps(
                {"result": "success", "text": "  What is  the weather? "}).encode()
        self.assertEqual(voice.hear(wav(), house), "What is the weather?")
        method, path, size, headers = seen[0]
        self.assertEqual((method, path), ("POST", "/api/stt/stt.faster_whisper"))
        self.assertIn("sample_rate=16000", headers["X-Speech-Content"])
        self.assertGreater(size, 44)

    def test_nothing_understood_is_an_empty_string(self):
        for answer in ({"result": "error"}, {}, {"result": "success"}):
            self.assertEqual(voice.hear(
                wav(), lambda *a: ("", json.dumps(answer).encode())), "")

    def test_only_a_plain_mono_wav_is_taken(self):
        def never(*a):
            raise AssertionError("the house was asked")
        for bad in (b"", b"not sound at all" * 10, wav(channels=2), wav(bits=8),
                    wav(kind=3), wav(rate=8000), wav(rate=44100),
                    b"ID3" + b"\0" * 100):
            with self.assertRaises(voice.Refused):
                voice.hear(bad, never)
        with self.assertRaises(voice.Refused):
            voice.hear(wav() + b"\0" * voice.MAX_AUDIO, never)

    def test_a_wav_with_other_parts_before_the_format_is_read(self):
        junk = b"LIST" + struct.pack("<I", 5) + b"abcde\0"   # odd size: padded
        self.assertEqual(voice.wav_info(wav(rate=22050, extra=junk)),
                         (22050, 1, 16))


class Sizes(unittest.TestCase):
    def sizes(self, data):
        at = data.index(b"data")
        return (struct.unpack("<I", data[4:8])[0],
                struct.unpack("<I", data[at + 4:at + 8])[0], len(data) - at - 8)

    def streamed(self, extra=b""):
        """A .wav as the speech program streams it: both sizes say nothing."""
        good = wav(seconds=0.5, extra=extra)
        at = good.index(b"data")
        return (good[:4] + struct.pack("<I", 36) + good[8:at + 4]
                + struct.pack("<I", 0) + good[at + 8:])

    def test_a_streamed_file_gets_its_true_sizes(self):
        bad = self.streamed()
        self.assertEqual(self.sizes(bad)[1], 0)             # what a phone reads
        fixed = voice.with_sizes(bad)
        riff, data, real = self.sizes(fixed)
        self.assertEqual((riff, data), (len(fixed) - 8, real))
        self.assertEqual(real, 16000)                       # half a second
        self.assertEqual(len(fixed), len(bad))
        self.assertEqual(fixed[44:], bad[44:])              # the sound itself
        self.assertEqual(voice.wav_info(fixed), (16000, 1, 16))

    def test_other_parts_before_the_sound_are_kept(self):
        junk = b"LIST" + struct.pack("<I", 5) + b"abcde\0"
        fixed = voice.with_sizes(self.streamed(junk))
        riff, data, real = self.sizes(fixed)
        self.assertEqual((riff, data), (len(fixed) - 8, real))
        self.assertIn(junk, fixed)

    def test_a_good_file_and_a_thing_that_is_not_a_wav_stay_as_they_are(self):
        good = wav()
        self.assertEqual(voice.with_sizes(good), good)
        for other in (b"", b"ID3" + b"\0" * 100, b"RIFF" + b"\0" * 60):
            self.assertEqual(voice.with_sizes(other), other)

    def test_what_say_gives_back_has_true_sizes(self):
        bad = self.streamed()

        def house(method, url, body, headers):
            if method == "POST":
                return "application/json", json.dumps(
                    {"path": "/api/tts_proxy/abc.wav"}).encode()
            return "audio/x-wav", bad
        _, sound = voice.say("Hello", house)
        riff, data, real = self.sizes(sound)
        self.assertEqual((riff, data), (len(sound) - 8, real))
        self.assertGreater(data, 0)


class Spoken(unittest.TestCase):
    def test_signs_a_voice_cannot_say_are_taken_out(self):
        for text, want in [
                ("**Sure!** It is _sunny_ today.", "Sure! It is sunny today."),
                ("# Plan\n- eggs\n- milk\n1. bread", "Plan eggs milk bread"),
                ("See [the page](https://x.example/a?b=1) now.",
                 "See the page now."),
                ("Go to https://x.example/long now", "Go to now"),
                ("Done \U0001F600\U0001F389 ok", "Done ok"),
                ("Use `ls -l` or ```rm -rf /``` here", "Use ls -l or here"),
                ("It costs $5, 20% off. 70°F!", "It costs $5, 20% off. 70°F!"),
                ("Café Zoë: très bien", "Café Zoë: très bien"),
                ("", ""), (None, "")]:
            self.assertEqual(voice.spoken(text), want, text)

    def test_a_long_text_ends_at_the_end_of_a_sentence(self):
        said = voice.spoken("This is one sentence. " * 60)
        self.assertLessEqual(len(said), voice.MAX_TEXT)
        self.assertTrue(said.endswith("sentence."))
        self.assertLessEqual(len(voice.spoken("x" * 5000)), voice.MAX_TEXT)


class Say(unittest.TestCase):
    def house(self, path="/api/tts_proxy/abc.wav"):
        self.seen = []

        def call(method, url, body, headers):
            self.seen.append((method, url, body))
            if method == "POST":
                return "application/json", json.dumps(
                    {"url": "http://elsewhere" + path, "path": path}).encode()
            return "audio/x-wav", b"RIFFsound"
        return call

    def test_the_sound_comes_back_from_the_house_voice(self):
        ctype, sound = voice.say("**Hello** there", self.house())
        self.assertEqual((ctype, sound), ("audio/x-wav", b"RIFFsound"))
        asked = json.loads(self.seen[0][2])
        self.assertEqual(asked["engine_id"], "tts.piper")
        self.assertEqual(asked["message"], "Hello there")
        # The sound is fetched from this house, not from the address in "url".
        self.assertEqual(self.seen[1][:2], ("GET", "/api/tts_proxy/abc.wav"))

    def test_a_chosen_voice_goes_to_home_assistant(self):
        voice.say("Hello", self.house(), voice="en_US-ryan-medium")
        asked = json.loads(self.seen[0][2])
        self.assertEqual(asked["options"]["voice"], "en_US-ryan-medium")
        voice.say("Hello", self.house())
        self.assertNotIn("voice", json.loads(self.seen[0][2])["options"])

    def test_a_voice_kevin_does_not_have_is_refused(self):
        def never(*a):
            raise AssertionError("nothing may be sent")
        with self.assertRaises(voice.Refused):
            voice.say("Hello", never, voice="en_GB-someone-high")

    def test_the_first_voice_is_the_default_and_one_of_the_choices(self):
        self.assertIn(voice.DEFAULT_VOICE, voice.VOICES)
        self.assertEqual(len(voice.VOICES), 4)

    def test_a_cloud_voice_is_refused_before_anything_is_sent(self):
        def never(*a):
            raise AssertionError("the words left this service")
        for engine in ("tts.google_translate_en_com", "tts.cloud", "", "piper"):
            with self.assertRaises(voice.Refused):
                voice.say("Hello", never, engine=engine)

    def test_nothing_to_say_is_refused(self):
        for text in ("", "   ", "\U0001F600", "```code```", None):
            with self.assertRaises(voice.Refused):
                voice.say(text, self.house())

    def test_a_strange_answer_from_the_house_is_not_followed(self):
        for path in ("http://evil.example/x.wav", "/api/services/lock/unlock", ""):
            with self.assertRaises(ha.Unavailable):
                voice.say("Hello", self.house(path))
            self.assertEqual(len(self.seen), 1)       # no second call


if __name__ == "__main__":
    unittest.main()
