"""Email new "Newsletter" blog posts to the Mailchimp audience.

SEND_MODE:
  dry-run  (default) write preview.html, touch nothing in Mailchimp
  draft    create the campaign in Mailchimp, do not send it
  test     create it and send a test copy to TEST_EMAIL only
  send     send to the whole audience

Mailchimp itself is the record of what has been sent: every campaign is titled
with a marker holding the post id, so no state is stored here.
"""
import base64
import datetime as dt
import email.utils
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FEED_URL = "https://themilesman.com/category/newsletter/feed/"
AUDIENCE_NAME = "Miles Man"
FROM_NAME = "Miles Man"
REPLY_TO = "eric@themilesman.com"
MIN_AGE = dt.timedelta(minutes=15)  # time to fix typos after publishing
MAX_AGE = dt.timedelta(hours=24)    # never mail the back catalogue
MARKERS = {"send": "AutoSend", "test": "AutoSend TEST", "draft": "AutoSend DRAFT"}
CONTENT_TAG = "{http://purl.org/rss/1.0/modules/content/}encoded"
TEMPLATE = Path(__file__).with_name("template.html")


def fetch_feed(url):
    sep = "&" if "?" in url else "?"
    req = urllib.request.Request(
        f"{url}{sep}nocache={int(time.time())}",
        headers={"User-Agent": "newsletter-sender"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def parse_feed(data):
    posts = []
    for item in ET.fromstring(data).iter("item"):
        url = item.findtext("link", "").strip()
        posts.append({
            "id": item.findtext("guid", url).strip(),
            "url": url,
            "title": item.findtext("title", "").strip(),
            "date": email.utils.parsedate_to_datetime(item.findtext("pubDate")),
            "content": item.findtext(CONTENT_TAG, "").strip(),
        })
    return posts


def due_posts(posts, now, min_age=MIN_AGE, max_age=MAX_AGE):
    """Posts old enough to send and not too old, oldest first."""
    due = [p for p in posts if min_age <= now - p["date"] <= max_age]
    return sorted(due, key=lambda p: p["date"])


def photo_name(tag):
    """File name without WordPress's size and copy suffixes."""
    src = re.search(r'\ssrc="([^"?]+)', tag)
    name = src.group(1).rsplit("/", 1)[-1].rsplit(".", 1)[0].lower() if src else tag
    while True:
        short = re.sub(r"-(\d+x\d+|\d{1,2}|\d{10,})$", "", name)
        if short == name:
            return name
        name = short


def drop_repeated_featured(content):
    """The feed puts the featured photo above the post. Drop it if the post has it too."""
    featured = re.search(
        r"(?:<a\b[^>]*>\s*)?(<img\b[^>]*webfeedsFeaturedVisual[^>]*>)(?:\s*</a>)?", content)
    if not featured:
        return content
    rest = content[:featured.start()] + content[featured.end():]
    others = {photo_name(t) for t in re.findall(r"<img\b[^>]*>", rest)}
    return rest if photo_name(featured.group(1)) in others else content


def fit_images(content, width=496):
    """Outlook ignores CSS max-width, so cap images with attributes."""
    def fix(match):
        tag = match.group(0)
        found = re.search(r'\swidth="(\d+)"', tag)
        if found and int(found.group(1)) <= width:
            return tag
        tag = re.sub(r'\s(width|height)="[^"]*"', "", tag)
        return tag.replace("<img", f'<img width="{width}"', 1)
    return re.sub(r"<img\b[^>]*>", fix, content)


def render(post, template):
    try:
        local = post["date"].astimezone(ZoneInfo("America/New_York"))
    except ZoneInfoNotFoundError:  # Windows without the tzdata package
        local = post["date"]
    values = {
        "{{DATE}}": f"{local:%B} {local.day}, {local.year}",
        "{{URL}}": html.escape(post["url"]),
        "{{TITLE}}": html.escape(html.unescape(post["title"])),
        "{{CONTENT}}": fit_images(drop_repeated_featured(post["content"])),
    }
    # One pass, so text inside a post is never treated as a placeholder.
    return re.sub(r"\{\{[A-Z]+\}\}", lambda m: values.get(m.group(0), m.group(0)), template)


def marker(mode, post):
    found = re.search(r"[?&]p=(\d+)", post["id"])
    key = found.group(1) if found else post["id"].rstrip("/").rsplit("/", 1)[-1]
    return f"{MARKERS[mode]} post {key}"[:100]


class Mailchimp:
    def __init__(self, key):
        if "-" not in key:
            raise SystemExit("MAILCHIMP_API_KEY should end in a data centre such as -us1")
        self.base = f"https://{key.rsplit('-', 1)[1]}.api.mailchimp.com/3.0"
        self.auth = "Basic " + base64.b64encode(f"x:{key}".encode()).decode()

    def call(self, method, path, body=None):
        req = urllib.request.Request(
            self.base + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": self.auth, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raise SystemExit(f"Mailchimp {method} {path} failed: {e.code} {e.read().decode()[:500]}")
        return json.loads(raw) if raw else {}

    def audience_id(self, name):
        lists = self.call("GET", "/lists?count=100&fields=lists.id,lists.name")["lists"]
        for item in lists:
            if item["name"] == name:
                return item["id"]
        raise SystemExit(f"No Mailchimp audience named {name!r}")

    def campaigns_by_title(self):
        found = self.call(
            "GET",
            "/campaigns?count=200&sort_field=create_time&sort_dir=DESC"
            "&fields=campaigns.id,campaigns.status,campaigns.settings.title",
        )["campaigns"]
        return {c["settings"].get("title", ""): c for c in found}


def process(mc, mode, post, template, existing, audience, test_email=""):
    """Create (and depending on mode, send) one campaign. Returns a log line."""
    title = marker(mode, post)
    if title in existing:
        status = existing[title]["status"]
        if mode == "send" and status not in ("sent", "sending", "schedule"):
            # An earlier run stopped half way. Do not guess; make a person look.
            raise SystemExit(f"'{title}' exists in Mailchimp but was not sent ({status}). "
                             "Send or delete it there.")
        return f"skip: {title} already exists ({status})"

    campaign = mc.call("POST", "/campaigns", {
        "type": "regular",
        "recipients": {"list_id": audience},
        "settings": {
            "subject_line": html.unescape(post["title"])[:150],
            "title": title,
            "from_name": FROM_NAME,
            "reply_to": REPLY_TO,
        },
    })
    cid = campaign["id"]
    mc.call("PUT", f"/campaigns/{cid}/content", {"html": render(post, template)})

    if mode == "draft":
        return f"draft created: {title}"
    if mode == "test":
        mc.call("POST", f"/campaigns/{cid}/actions/test",
                {"test_emails": [test_email], "send_type": "html"})
        return f"test sent: {title}"

    check = mc.call("GET", f"/campaigns/{cid}/send-checklist")
    if not check.get("is_ready"):
        problems = [i.get("details") for i in check.get("items", []) if i.get("type") == "error"]
        raise SystemExit(f"Not sent, Mailchimp checklist failed: {problems}")
    mc.call("POST", f"/campaigns/{cid}/actions/send")
    return f"SENT: {title}"


def main():
    mode = os.environ.get("SEND_MODE") or "dry-run"
    if mode not in ("dry-run", *MARKERS):
        raise SystemExit(f"Unknown SEND_MODE {mode!r}")
    feed_url = os.environ.get("FEED_URL") or FEED_URL
    if mode == "send" and feed_url != FEED_URL:
        raise SystemExit("A different FEED_URL is for testing only, not for mode 'send'")

    posts = parse_feed(fetch_feed(feed_url))
    template = TEMPLATE.read_text(encoding="utf-8")
    now = dt.datetime.now(dt.timezone.utc)

    if mode == "dry-run":
        due = due_posts(posts, now)
        print(f"{len(posts)} post(s) in feed, {len(due)} due")
        if posts:
            newest = max(posts, key=lambda p: p["date"])
            Path("preview.html").write_text(render(newest, template), encoding="utf-8")
            print(f"preview.html shows: {newest['title']}")
        return

    # draft and test use the newest post whatever its age, so they can be tried any time
    if mode == "send":
        chosen = due_posts(posts, now)
    else:
        chosen = sorted(posts, key=lambda p: p["date"])[-1:]
    if not chosen:
        print("nothing to do")
        return

    test_email = os.environ.get("TEST_EMAIL", "")
    if mode == "test" and not test_email:
        raise SystemExit("Mode 'test' needs TEST_EMAIL")
    key = os.environ.get("MAILCHIMP_API_KEY", "")
    if not key:
        raise SystemExit("MAILCHIMP_API_KEY is not set")

    mc = Mailchimp(key)
    existing = mc.campaigns_by_title()
    audience = mc.audience_id(AUDIENCE_NAME)
    for post in chosen:
        line = process(mc, mode, post, template, existing, audience, test_email)
        print(line)
        if not line.startswith("skip"):
            break  # at most one new email per run


if __name__ == "__main__":
    sys.exit(main())
