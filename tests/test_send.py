import datetime as dt
import io
import os
import sys
import unittest
from unittest import mock

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import send  # noqa: E402

NOW = dt.datetime(2030, 1, 2, 12, 0, tzinfo=dt.timezone.utc)
TEMPLATE = send.TEMPLATE.read_text(encoding="utf-8")


def picture(size=(400, 400), flip=False, line=None, quality=90):
    img = Image.linear_gradient("L").resize((400, 400))
    if flip:
        img = img.rotate(90)
    if line:
        ImageDraw.Draw(img).rectangle([20, line, 380, line + 14], fill=255)
    out = io.BytesIO()
    img.resize(size).save(out, "JPEG", quality=quality)
    return out.getvalue()


PICTURES = {"cup-big": picture(), "cup-small": picture((200, 200), quality=60),
            "other": picture(flip=True), "shot-a": picture(line=40), "shot-b": picture(line=90)}


def post(minutes_old=60, pid=1, **extra):
    base = {"id": f"https://themilesman.com/?p={pid}", "url": "https://themilesman.com/a/",
            "title": "Points &#038; miles", "content": "<p>Hello</p>",
            "date": NOW - dt.timedelta(minutes=minutes_old)}
    return {**base, **extra}


class FakeMailchimp:
    def __init__(self, ready=True):
        self.calls, self.ready = [], ready

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path == "/campaigns":
            return {"id": "c1"}
        if path.endswith("send-checklist"):
            return {"is_ready": self.ready, "items": [{"type": "error", "details": "bad"}]}
        return {}

    def sent(self):
        return any(p.endswith("/actions/send") for _, p, _ in self.calls)


def run(mc, mode, existing=None):
    return send.process(mc, mode, post(), TEMPLATE, existing or {}, "list1", "me@example.com")


class Selection(unittest.TestCase):
    def test_only_posts_between_15_minutes_and_24_hours_old(self):
        posts = [post(5, 1), post(20, 2), post(60 * 23, 3), post(60 * 25, 4)]
        ids = [send.marker("send", p) for p in send.due_posts(posts, NOW)]
        self.assertEqual(ids, ["AutoSend post 3", "AutoSend post 2"])


class Rendering(unittest.TestCase):
    def test_fills_every_placeholder_and_keeps_unsubscribe(self):
        out = send.render(post(), TEMPLATE)
        self.assertNotIn("{{", out)
        self.assertIn("Points &amp; miles", out)
        self.assertIn("<p>Hello</p>", out)
        self.assertIn("*|UNSUB|*", out)
        self.assertNotIn("RSSITEM", out)

    def test_post_text_is_not_treated_as_placeholder(self):
        out = send.render(post(content="<p>{{URL}}</p>"), TEMPLATE)
        self.assertIn("<p>{{URL}}</p>", out)

    def test_same_picture_under_another_name_and_size_is_shown_once(self):
        top = '<a href="/p"><img src="cup-big" class="webfeedsFeaturedVisual"></a>'
        body = '<p>Hi</p><img src="cup-small">'
        self.assertEqual(send.drop_repeated_images(top + body, PICTURES.get), body)

    def test_picture_repeated_inside_the_text_is_shown_once(self):
        out = send.drop_repeated_images('<img src="cup-big"><p>x</p><img src="cup-small">', PICTURES.get)
        self.assertEqual(out, '<img src="cup-big"><p>x</p>')

    def test_different_pictures_are_all_kept(self):
        content = '<img src="cup-big" class="webfeedsFeaturedVisual"><img src="other">'
        self.assertEqual(send.drop_repeated_images(content, PICTURES.get), content)

    def test_screenshots_that_differ_in_one_line_are_both_kept(self):
        content = '<img src="shot-a"><img src="shot-b">'
        self.assertEqual(send.drop_repeated_images(content, PICTURES.get), content)

    def test_large_images_are_capped(self):
        out = send.fit_images('<img src="a" width="1024" height="768"><img src="b" width="100">')
        self.assertEqual(out, '<img width="496" src="a"><img src="b" width="100">')


class Sending(unittest.TestCase):
    def test_draft_and_test_never_send_to_audience(self):
        for mode in ("draft", "test"):
            mc = FakeMailchimp()
            run(mc, mode)
            self.assertFalse(mc.sent(), mode)

    def test_send_sends_once_with_title_as_subject(self):
        mc = FakeMailchimp()
        self.assertTrue(run(mc, "send").startswith("SENT"))
        self.assertTrue(mc.sent())
        self.assertEqual(mc.calls[0][2]["settings"]["subject_line"], "Points & miles")

    def test_already_sent_post_is_skipped(self):
        mc = FakeMailchimp()
        line = run(mc, "send", {"AutoSend post 1": {"status": "sent"}})
        self.assertTrue(line.startswith("skip"))
        self.assertEqual(mc.calls, [])

    def test_earlier_test_copy_does_not_block_the_real_send(self):
        mc = FakeMailchimp()
        run(mc, "send", {"AutoSend TEST post 1": {"status": "save"}})
        self.assertTrue(mc.sent())

    def test_half_finished_or_failed_checklist_stops(self):
        mc = FakeMailchimp()
        with self.assertRaises(SystemExit):
            run(mc, "send", {"AutoSend post 1": {"status": "save"}})
        self.assertEqual(mc.calls, [])
        mc = FakeMailchimp(ready=False)
        with self.assertRaises(SystemExit):
            run(mc, "send")
        self.assertFalse(mc.sent())

    def test_other_feed_cannot_be_used_to_send(self):
        env = {"SEND_MODE": "send", "FEED_URL": "https://themilesman.com/feed/"}
        with mock.patch.dict(os.environ, env), mock.patch.object(send, "fetch_feed") as fetch:
            with self.assertRaises(SystemExit):
                send.main()
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
