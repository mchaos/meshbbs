import os

import pytest

from admin.admin_commands import AdminCommands
from core import config
from core.command_processor import CommandProcessor
from core.permissions import Role
from core.user_manager import UserManager
from database.database import Database
from services.http import FetchError
from services.park_commands import ParkCommands
from services.park_sources import load_parks_file, plain_text, read_feed, read_ny_page
from services.parks import SITE_GAP, Parks

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TUX, TOM = 1, 2
START = 1_798_500_000           # 28 Dec 2026
DAY = 86400


def section(number, title, body, posted="2026-04-15T16:10:00Z"):
    """The markup parks.ny.gov uses."""
    return f'''<section
   class="c-alert  is-dismissible" id="{number}-97391" aria-labelledby="alert--label">
  <div class="c-alert__inner"><svg><title>{title}</title></svg>
      <h2 class="c-alert__title" id="alert--label">
        {title}
      </h2>
      <div class="c-alert__message" id="alert--description">
          <p>{body}</p>
      </div>
      <div class="c-alert__date">
          Posted <time datetime="{posted}">some day</time>
      </div></div></section>'''


def page(*sections):
    return f'<html><article class="c-article c-article--location">{"".join(sections)}</article>'


def feed(*items):
    body = "".join(
        f"<item><title>{t}</title><link>https://x/{i}</link><guid>g{i}</guid>"
        f"<pubDate>Tue, 16 Jun 2026 18:36:10 +0000</pubDate>"
        f"<description><![CDATA[<p>{d}</p><p>The post <a>{t}</a> appeared first on "
        f"<a>Site</a>.</p>]]></description></item>" for i, (t, d) in enumerate(items))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>F</title>{body}</channel></rss>'


class Web:
    def __init__(self):
        self.asked, self.online = [], True
        self.pages = {
            "sterling": page(),
            "harriman": page(section(1, "Bridge Out", "Use the other bridge.&nbsp; Closed."),
                             section(2, "Old News", "Old.", "2023-06-06T17:00:00Z")),
            "bear-mountain": page(section(3, "Detours", "Detours near the inn.")),
            "nynjtc": feed(("Detour at Harriman State Park", "A trail detour."),
                           ("Wawayanda Trail Closed", "Closed for logging."),
                           ("Reblazing Complete", "Loops include the High Point Loop."))}

    def get_text(self, url):
        self.asked.append(url)
        if not self.online:
            raise FetchError("No answer")
        return next(v for k, v in self.pages.items() if k in url)


class Rig:
    def __init__(self, listed=None, db=None):
        self.now = START
        def clock(): return self.now
        self.web, self.db = Web(), db or Database(":memory:")
        cfg = config.build({})["parks"]
        listed = listed or load_parks_file(os.path.join(ROOT, "config", "parks.example.yaml"))
        self.parks = Parks(self.db, self.web, cfg, listed, clock)
        self.parks.sync()
        self.users = UserManager(self.db, 500, True, clock)
        self.processor = CommandProcessor()
        admin = AdminCommands(self.processor, self.users)
        ParkCommands(self.processor, admin, self.parks, clock).register()
        admin.register()
        if not db:
            self.users.set_role(TUX, Role.ADMIN, None)
            for node, name in ((TUX, "Tux"), (TOM, "Tom")):
                self.users.register(self.users.identify(node, "k", True), name)

    def load(self, minutes=30):
        for _ in range(minutes):
            self.parks.refresh_next()
            self.now += 60

    def say(self, text, node=TOM):
        return self.processor.run(self.users.identify(node, "k", True), text).text


@pytest.fixture
def rig():
    r = Rig()
    r.load()
    return r


# --- fetching politely -----------------------------------------------------------------------

def test_pages_are_fetched_one_at_a_time_with_a_long_gap():
    rig, times = Rig(), []
    for _ in range(60 * 7):
        before = len(rig.web.asked)
        rig.parks.refresh_next()
        assert len(rig.web.asked) - before <= 1
        if len(rig.web.asked) > before and "parks.ny.gov" in rig.web.asked[-1]:
            times.append(rig.now)
        rig.now += 60
    assert len(times) >= 6 and all(b - a >= SITE_GAP for a, b in zip(times, times[1:]))
    assert len(rig.web.asked) <= 12                     # 4 sources, every 3 hours, for 7 hours


def test_gap_survives_a_restart():
    rig = Rig()
    while not any("parks.ny.gov" in u for u in rig.web.asked):
        rig.parks.refresh_next()
    again = Rig(db=rig.db)
    again.now = rig.now + 60
    again.parks.refresh_next()
    assert again.web.asked == []


def test_failure_keeps_old_notices_and_retries(rig):
    rig.web.online = False
    rig.now += 4 * 3600
    rig.load(5)
    assert "Bridge Out" in rig.say("PARKS 6")
    rig.now += 2 * DAY
    assert "CAUTION: last checked" in rig.say("PARKS 6")
    rig.web.online = True
    rig.load()
    assert "Checked" in rig.say("PARKS 6")


@pytest.mark.parametrize("bad", ["", "<html><body></body></html>", page('<section class="c-alert">x</section>')])
def test_unrecognised_page_is_an_error_not_an_all_clear(rig, bad):
    rig.web.pages["harriman"] = bad
    rig.now += 4 * 3600
    rig.load()
    assert "Bridge Out" in rig.say("PARKS 6")


# --- reading sources ---------------------------------------------------------------------------

def test_ny_page():
    found = read_ny_page(page(section(9, "A &amp; B", "A &amp; B<br>One.</p><ul><li>Two</li></ul><p>")),
                         "u")
    assert found[0]["title"] == "A & B" and found[0]["body"] == "One.\n- Two"
    assert found[0]["id"] == "9" and found[0]["posted_at"] == 1776269400
    assert read_ny_page(page(), "u") == []


def test_feed_text_is_cleaned():
    item = read_feed(feed(("T", "Text")), "u")[0]
    assert item["body"] == "Text" and item["posted_at"] == 1781634970


@pytest.mark.parametrize("bad", [
    "", "<html>", "<rss></rss>", '<!DOCTYPE x [<!ENTITY a "b">]><rss><channel/></rss>'])
def test_bad_feeds(bad):
    with pytest.raises(FetchError):
        read_feed(bad, "u")


def test_scripts_never_reach_the_text():
    assert plain_text("<p>a<script>evil()</script><style>x</style>b</p>") == "ab"


# --- commands --------------------------------------------------------------------------------------

def test_acceptance_wawayanda(rig):
    for command in ("PARKS 1", "PARKS wawayanda", "PARKNEWS WAWAYANDA", "K 1"):
        text = rig.say(command)
        assert "1.1 Jun 16 2026: Wawayanda Trail Closed" in text and "973-853-4462" in text
        assert "can't read this park's official notices" in text
    assert "Closed for logging." in rig.say("PARKS 1.1")


def test_park_list_and_reading(rig):
    text = rig.say("PARKS")
    assert "Send a number" in text and "1 Wawayanda (1)" in text and "6 Harriman (3)" in text and "0 Regional (1)" in text
    assert "6.1 Jun 16 2026: Detour" in rig.say("PARKS 6")
    assert rig.say("PARKS 6.2").split("\n") == [
        "Harriman", "Bridge Out", "Posted Apr 15 2026, NY State Parks",
        "Use the other bridge. Closed."]
    assert rig.say("PARKS 6 2") == rig.say("PARKS 6.2")
    assert "Over a year old" in rig.say("PARKS 6.3")


def test_no_notices_is_never_an_all_clear(rig):
    assert "No notices. Checked" in rig.say("PARKS 5")
    assert "call to be sure" in rig.say("PARKS 3")
    assert "Not loaded yet" in Rig().say("PARKS 5")
    assert "doesn't prove" in rig.say("PARKSEARCH zebra")


def test_other_hills_called_high_point_do_not_match(rig):
    assert "Nothing posted" in rig.say("PARKS 2")
    assert "Reblazing" in rig.say("PARKS 0")


def test_search_and_news(rig):
    found = rig.say("PARKSEARCH CLOSURES")
    assert "1.1" in found and "6.2" in found and "Detours" not in found
    assert rig.say("PARKSEARCH harriman bridge").count("6.2") >= 1
    assert "PARKSEARCH CLOSURES" in rig.say("PARKSEARCH")
    assert rig.say("PARKNEWS").startswith("Newest park notices:")


@pytest.mark.parametrize("bad", ["9", "99999", "nowhere", "6.99", "6.0", "%"])
def test_bad_park_numbers(rig, bad):
    assert "No such" in rig.say(f"PARKS {bad}")


def test_ambiguous_name(rig):
    assert "Which one? " in rig.say("PARKS state forest")


# --- staff notes --------------------------------------------------------------------------------------

def test_staff_notes(rig):
    assert "Added to Wawayanda" in rig.say("ADMIN PARKNOTE 1 Gate locked today", TUX)
    assert "1.1" in rig.say("PARKS 1") and "Note from Tux" in rig.say("PARKS 1")
    assert "Gate locked today" in rig.say("PARKS 1.1")
    assert "Unknown command" in rig.say("ADMIN PARKNOTE 1 spam", TOM)
    for bad in ("PARKNOTE 1", "PARKNOTE 99 x", "PARKNOTE 1 " + "x" * 181, "PARKCLEAR"):
        assert rig.parks.notices() and "Added" not in rig.say(f"ADMIN {bad}", TUX)
    assert "Removed 1 staff note " in rig.say("ADMIN PARKCLEAR 1", TUX)
    assert "Wawayanda Trail Closed" in rig.say("PARKS 1.1")


def test_staff_notes_expire_and_survive_updates(rig):
    rig.say("ADMIN PARKNOTE 1 Gate locked", TUX)
    rig.now += 4 * 3600
    rig.load()
    assert "Note from Tux" in rig.say("PARKS 1")
    rig.now += 30 * DAY
    assert "Note from Tux" not in rig.say("PARKS 1")


# --- updates and parks.yaml ------------------------------------------------------------------------------

def test_removed_notice_disappears_and_first_seen_is_kept(rig):
    before = {n["title"]: n["first_seen"] for n in rig.parks.notices()}
    rig.web.pages["harriman"] = page(section(1, "Bridge Out", "Still closed."))
    rig.now += 4 * 3600
    rig.load()
    after = {n["title"]: n for n in rig.parks.notices()}
    assert "Old News" not in after and after["Bridge Out"]["body"] == "Still closed."
    assert after["Bridge Out"]["first_seen"] == before["Bridge Out"]


def test_editing_the_park_list(rig, tmp_path):
    f = tmp_path / "parks.yaml"
    f.write_text("parks:\n  - {name: New Park, phone: '1'}\n  - {name: Harriman State Park}\n")
    new = Rig(load_parks_file(str(f)), rig.db)
    assert new.say("PARKS").split("\n")[1:3] == ["1 New Park (0)", "2 Harriman State Park (0)"]


@pytest.mark.parametrize("text, words", [
    ("parks: {a: 1}", "should be a list"), ("park: []", "only 'parks'"),
    ("parks:\n - {short: x}", "needs 'name'"), ("parks:\n - {name: A, colour: x}", "unknown setting"),
    ("parks:\n - {name: A, phone: 123}", "quotes"), ("parks:\n - {name: A}\n - {name: a}", "same name"),
    ("parks:\n - {name: A, page: 'https://dep.nj.gov/x'}", "only pages on"),
    ("parks:\n - {name: A, keywords: x}", "keywords should"),
    ("feeds:\n - {name: A, url: 'file:///etc/passwd'}", "must start with"), ("[", "Cannot read")])
def test_mistakes_in_parks_yaml_are_explained(tmp_path, text, words):
    f = tmp_path / "parks.yaml"
    f.write_text(text)
    with pytest.raises(config.ConfigError, match=words):
        load_parks_file(str(f))
