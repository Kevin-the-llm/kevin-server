#!/usr/bin/env python3
"""Tests for the video tool of image-mcp.

Scripts decide who gets a video, not the model: only the chat server (the
shared secret) asking for an admin, or for an account on the video list, may
use the tool, and only a link this server wrote opens a clip.

Run: python3 tests/test_image_video.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from image_server_stub import Ctx, load_server  # noqa: E402

import video  # noqa: E402

# Not a real key: a made-up value for these tests.
SHARED = "for-tests-only"
CLIP = "kevin_00012_.mp4"
FIRST = "kevin_00001_.mp4"
ADMIN = {"X-MCP-Secret": SHARED, "X-User-Role": "ADMIN",
         "X-User-Email": "boss@example.com"}
ADULT = {"X-MCP-Secret": SHARED, "X-User-Role": "USER",
         "X-User-Email": "alex@example.com"}
GUEST = {"X-MCP-Secret": SHARED, "X-User-Role": "USER",
         "X-User-Email": "guest@example.com"}


class Sizes(unittest.TestCase):
    def test_frames_are_a_multiple_of_8_plus_1(self):
        for seconds in (0, 2, 3, 5, 7.5, 8, 60, "x", None):
            n = video.frames(seconds)
            self.assertEqual((n - 1) % 8, 0, seconds)
            self.assertTrue(49 <= n <= 201, (seconds, n))
        self.assertEqual(video.frames(5), 129)

    def test_shape(self):
        self.assertEqual(video.size("tall"), (720, 1280))
        self.assertEqual(video.size(" Wide "), (1280, 720))
        self.assertEqual(video.size("banana"), (1280, 720))
        self.assertEqual(video.size(None), (1280, 720))

    def test_workflow_links_point_at_real_nodes(self):
        # With checks, three frames are saved to be looked at.
        checked = video.workflow("a cat", 1280, 720, 121, 7, True)
        self.assertEqual([checked[k]["inputs"]["batch_index"] for k in ("29", "31", "33")],
                         [0, 60, 120])
        wf = video.workflow("a cat", 1280, 720, 121, 7)
        self.assertNotIn("31", wf)
        for key, node in wf.items():
            for value in node["inputs"].values():
                if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                    self.assertIn(value[0], wf, "node %s points at %s" % (key, value[0]))
        self.assertEqual(wf["4"]["inputs"]["text"], "a cat")
        self.assertEqual(wf["7"]["inputs"]["width"], 640)
        # Nothing in the graph rewrites the prompt.
        kinds = {n["class_type"] for n in wf.values()}
        self.assertFalse({k for k in kinds if "generate" in k.lower()})


class Links(unittest.TestCase):
    def test_a_link_this_server_wrote_opens(self):
        path = video.path_for(SHARED, CLIP)
        self.assertEqual(video.check(SHARED, path), CLIP)

    def test_a_changed_link_does_not(self):
        path = video.path_for(SHARED, CLIP)
        self.assertIsNone(video.check(SHARED, path.replace("00012", "00013")))
        self.assertIsNone(video.check("other", path))
        self.assertIsNone(video.check("", path))

    def test_only_clip_names(self):
        for bad in ("/videos/%s/../../etc/passwd" % ("0" * 32),
                    "/videos/%s/other_00001_.mp4" % ("0" * 32),
                    "/videos/kevin_00001_.mp4", "", None):
            self.assertIsNone(video.check(SHARED, bad))

    def test_byte_range(self):
        self.assertEqual(video.byte_range("bytes=0-99", 1000), (0, 99))
        self.assertEqual(video.byte_range("bytes=500-", 1000), (500, 999))
        self.assertEqual(video.byte_range("bytes=-100", 1000), (900, 999))
        self.assertEqual(video.byte_range("bytes=0-5000", 1000), (0, 999))
        for none in (None, "", "bytes=-", "bytes=2000-", "lines=1-2", "bytes=9-3"):
            self.assertIsNone(video.byte_range(none, 1000), none)


class Tool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = load_server()

    def setUp(self):
        srv = self.srv
        srv.TRUSTED_SECRET = SHARED
        srv.GPU_SWAP = False
        srv.VIDEO_PUBLIC_URL = "https://chat.example"
        srv._VIDEO_LAST[:] = [0, None, None, None]
        self.made = []
        srv._generate_video = lambda *a: (
            self.made.append(a) or (FIRST, b"jpg", [b"first"]))
        # The video list is a fake: no file.
        real_list = srv.video.load_video_list
        srv.video.load_video_list = lambda path: frozenset({"alex@example.com"})
        self.addCleanup(setattr, srv.video, "load_video_list", real_list)

    def link(self):
        return "https://chat.example" + video.path_for(SHARED, FIRST)

    def test_refused_caller_starts_no_job(self):
        for ctx in (None, Ctx({}), Ctx(GUEST),
                    Ctx({"X-User-Role": "ADMIN", "X-User-Email": "boss@x.y"}),
                    Ctx({**ADMIN, "X-MCP-Secret": "nope"})):
            out = self.srv.generate_video("a cat", ctx=ctx)
            self.assertEqual(out, video.NOT_ALLOWED)
        self.assertEqual(self.made, [])

    def test_admin_gets_a_link_and_the_first_frame(self):
        out = self.srv.generate_video("a cat", seconds=3, shape="tall", ctx=Ctx(ADMIN))
        self.assertEqual(self.made[0][1:4], (720, 1280, video.frames(3)))
        self.assertIn(self.link(), out[0])
        self.assertEqual((out[1].data, out[1].format), (b"jpg", "jpeg"))

    def test_an_account_on_the_video_list_gets_one(self):
        out = self.srv.generate_video("a cat", ctx=Ctx(ADULT))
        self.assertIn(self.link(), out[0])

    def test_two_calls_at_once_make_one_video(self):
        # The second call arrives while the first holds the card.
        import threading
        import time
        started, go = threading.Event(), threading.Event()

        def slow(*a):
            self.made.append(a)
            started.set()
            go.wait(5)
            return FIRST, b"jpg", [b"first"]
        self.srv._generate_video = slow
        out = []
        calls = [threading.Thread(
            target=lambda: out.append(self.srv.generate_video("a cat", ctx=Ctx(ADMIN))))
            for _ in range(2)]
        calls[0].start()
        started.wait(5)
        calls[1].start()
        while not self.srv._GEN_LOCK.locked():
            pass
        time.sleep(0.05)          # the second call now waits for the lock
        go.set()
        for c in calls:
            c.join(5)
        self.assertEqual(len(self.made), 1)
        self.assertEqual(out[0][0], out[1][0])

    def test_nobody_gets_the_video_another_person_asked_for(self):
        import threading
        import time
        started, go = threading.Event(), threading.Event()

        def slow(*a):
            self.made.append(a)
            started.set()
            go.wait(5)
            return FIRST, b"jpg", [b"first"]
        self.srv._generate_video = slow
        calls = [threading.Thread(target=lambda c=c: self.srv.generate_video(
            "a cat", ctx=Ctx(c))) for c in (ADMIN, ADULT)]
        calls[0].start()
        started.wait(5)
        for c in calls[1:]:
            c.start()
        time.sleep(0.05)
        go.set()
        for c in calls:
            c.join(5)
        self.assertEqual(len(self.made), 2)     # each one got their own

    def test_a_later_call_makes_a_new_video(self):
        self.srv.generate_video("a cat", ctx=Ctx(ADMIN))
        self.srv.generate_video("a dog", ctx=Ctx(ADMIN))
        self.assertEqual(len(self.made), 2)


class VideoList(unittest.TestCase):
    def test_who_may_make_videos(self):
        allowed = frozenset({"alex@example.com"})
        self.assertTrue(video.may_video("boss", "ADMIN", allowed))
        self.assertTrue(video.may_video("alex@example.com", "USER", allowed))
        self.assertFalse(video.may_video("guest", "USER", allowed))
        self.assertFalse(video.may_video(None, "ADMIN", allowed))

    def test_no_file_means_nobody_from_the_list(self):
        self.assertEqual(video.load_video_list("/no/such/file"), frozenset())


if __name__ == "__main__":
    unittest.main()
