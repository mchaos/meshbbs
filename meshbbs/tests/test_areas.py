"""Several weather areas, combined alerts, choosing by number, and one-time lookups."""
import threading
import time

import pytest

from core.command_processor import Command, CommandProcessor
from core.lookups import Lookups
from core.user_manager import Caller
from database.database import Database
from database.models import MIGRATIONS
from tests.test_weather import TOM, TUX, Rig

VERNON, HIGHLAND, SUSSEX = "41.1850,-74.5330", "41.1830,-74.4560", "41.2290,-74.5990"


@pytest.fixture
def rig():
    r = Rig()                                   # Vernon
    r.say("ADMIN LOCATION 07422", TUX)          # Highland Lakes
    r.say("ADMIN LOCATION ADD 07461", TUX)      # Sussex
    r.weather._just_added.clear()               # as if added long ago
    r.refresh()
    return r


def headline(text):
    return text.split("\n")[:3]


# --- managing areas --------------------------------------------------------------------------

def test_admin_adds_lists_and_removes_areas(rig):
    assert rig.say("ADMIN LOCATION", TUX).split("\n")[:3] == [
        "1 Vernon, NJ", "2 Highland Lakes, NJ", "3 Sussex, NJ"]
    assert "already on the list" in rig.say("ADMIN LOCATION 07422", TUX)
    assert "Removed Highland Lakes" in rig.say("ADMIN LOCATION REMOVE 2", TUX)
    assert "Removed Sussex" in rig.say("ADMIN LOCATION DEL sussex", TUX)
    assert "isn't on the list" in rig.say("ADMIN LOCATION REMOVE 07461", TUX)
    for bad in ("ADD", "REMOVE", "REMOVE 9", "banana", "00000"):
        assert "failed" not in rig.say(f"ADMIN LOCATION {bad}", TUX)
    assert len(rig.weather.places()) == 1
    rig.say("ADMIN LOCATION REMOVE 1", TUX)
    assert "No weather areas" in rig.say("WEATHER")


def test_limit_on_areas():
    rig = Rig()
    for code in range(7401, 7480):
        rig.say(f"ADMIN LOCATION 0{code}", TUX)
    assert len(rig.weather.places()) == 10
    assert "limit is 10" in rig.say("ADMIN LOCATION 90210", TUX)


def test_two_zip_codes_in_one_town_get_different_names():
    rig = Rig("90210")
    assert "Beverly Hills, CA 90211" in rig.say("ADMIN LOCATION 90211", TUX)


# --- choosing by number --------------------------------------------------------------------------

def test_weather_lists_towns_then_a_number_opens_one(rig):
    assert rig.say("WEATHER").split("\n") == [
        "Weather areas:", "1 Vernon 73F", "2 Highland Lakes 73F", "3 Sussex 73F",
        "Send a number, or WEATHER and any ZIP."]
    assert rig.say("2").startswith("Highland Lakes, NJ 11:50 AM")
    text = rig.say("3")
    assert text.startswith("Sussex, NJ") and "Sun night: 39F" in text
    assert text.endswith("More: FORECAST 3")
    assert "No such area" in rig.say("9")


def test_forecast_and_week_lists(rig):
    assert "Weather areas:" in rig.say("FORECAST")
    assert rig.say("2").startswith("Highland Lakes, NJ, updated")
    rig.say("FORECAST WEEK")
    assert len(rig.say("2").split("\n")) == 8
    assert rig.say("FORECAST WEEK 3").startswith("Sussex") == rig.say(
        "FORECAST 3 WEEK").startswith("Sussex") is True
    assert rig.say("WEATHER highland").startswith("Highland Lakes")


def test_number_goes_back_to_the_menu_after_another_command(rig):
    rig.processor.register(Command("HOME", "", lambda r: "home", menu="Home"))
    rig.say("WEATHER")
    rig.say("HOME")
    assert "Vernon, NJ 11:50" not in rig.say("1")       # menu item 1 is WEATHER: the list
    now = [0.0]
    p = CommandProcessor(900, lambda: now[0])
    p.register(Command("LIST", "", lambda r: r.offer("SHOW ") or "list"))
    p.register(Command("SHOW", "", lambda r: f"item {r.args}"))
    me = Caller(1)
    p.run(me, "LIST")
    assert p.run(me, "2").text == "item 2"
    assert p.run(Caller(2), "2").command is None        # someone else's list is not mine
    now[0] = 901
    assert p.run(me, "2").command is None


# --- combined alerts -------------------------------------------------------------------------------

def test_one_warning_for_two_towns_is_one_message(rig):
    rig.nws.add_alert("f1", "Flood Warning", at=[HIGHLAND, SUSSEX], starts=-60, ends=7200)
    rig.nws.alerts_at[VERNON] = []
    rig.alerts()
    sent = rig.out.send_all()
    assert len(sent) == 1
    assert headline(sent[0]) == [
        "NWS ALERT: Flood Warning", "Highland Lakes, Sussex", "Now until 2 PM"]
    rig.alerts()
    assert rig.out.send_all() == []


def test_separate_warnings_of_one_kind_are_combined(rig):
    rig.nws.add_alert("f1", "Flood Warning", at=[HIGHLAND], starts=-60, ends=7200)
    rig.nws.add_alert("f2", "Flood Warning", at=[SUSSEX], starts=-60, ends=10800)
    rig.nws.add_alert("w1", "Wind Advisory", "Moderate", at=[VERNON], starts=-60, ends=7200)
    rig.alerts()
    flood, wind = rig.out.send_all()
    assert headline(flood) == ["NWS ALERT: Flood Warning", "Highland Lakes: Now until 2 PM",
                               "Sussex: Now until 3 PM"]
    assert headline(wind) == ["NWS ALERT: Wind Advisory", "Vernon", "Now until 2 PM"]
    listing = rig.say("ALERTS")
    assert listing.count("Flood Warning") == 1
    full = rig.say("1")
    assert "-- Highland Lakes --" in full and "-- Sussex --" in full
    assert "2 Highland Lakes 73F *" in rig.say("WEATHER")


def test_later_warning_mentions_only_the_new_town(rig):
    rig.nws.add_alert("f1", "Flood Warning", at=[HIGHLAND], ends=7200)
    rig.nws.alerts_at.update({VERNON: [], SUSSEX: []})
    rig.alerts()
    rig.out.send_all()
    rig.nws.add_alert("f2", "Flood Warning", at=[SUSSEX], ends=7200)
    rig.alerts()
    sent = rig.out.send_all()
    assert len(sent) == 1 and "Highland" not in sent[0]
    assert sent[0].startswith("NWS ALERT: Flood Warning - MORE AREAS\nSussex")


def test_many_areas_and_times_still_fit_one_packet():
    rig = Rig()
    for code in range(7401, 7480):
        rig.say(f"ADMIN LOCATION 0{code}", TUX)
    rig.weather._just_added.clear()
    rig.refresh()
    points = [f"{p['lat']:.4f},{p['lon']:.4f}" for p in rig.weather.places()]
    rig.nws.add_alert("a", "Severe Thunderstorm Warning " + "X" * 30, at=points)
    rig.alerts()
    text = rig.out.send_all()[0]
    assert len(text.encode()) <= 200 and " more" in text
    for i, point in enumerate(points):
        rig.nws.add_alert(f"b{i}", "Flash Flood Warning", at=[point], ends=7200 + 3600 * i)
    rig.alerts()
    text = rig.out.send_all()[0]
    assert len(text.encode()) <= 200 and "10 areas, times vary" in text


def test_one_failing_area_does_not_silence_the_others(rig):
    real = rig.nws.get_json

    def flaky(url, **params):
        if params.get("point") == VERNON:
            raise __import__("services.http", fromlist=["x"]).FetchError("broken", 500)
        return real(url, **params)
    rig.nws.get_json = flaky
    rig.nws.add_alert("f1", "Flood Warning", at=[SUSSEX])
    with pytest.raises(Exception):
        rig.alerts()
    assert "Sussex" in rig.out.send_all()[0]


def test_offline_does_not_wait_for_every_area(rig):
    rig.nws.online = False
    before = len(rig.nws.asked)
    with pytest.raises(Exception):
        rig.weather.refresh_alerts()
    assert len(rig.nws.asked) == before + 1


def test_adding_many_areas_sends_one_combined_alert():
    rig = Rig()
    rig.nws.add_alert("w1", "Wind Advisory", "Moderate")
    rig.alerts()
    assert len(rig.out.send_all()) == 1                     # Vernon, already watched
    for code in ("07422", "07461", "07460"):
        rig.say(f"ADMIN LOCATION {code}", TUX)
        rig.now += 60
        rig.alerts()                                        # the check that follows each add
        assert rig.out.send_all() == []
    rig.nws.add_alert("w1", "Wind Advisory", "Moderate", at=[VERNON])
    rig.nws.add_alert("v1", "Flood Warning", at=[VERNON], starts=0)
    rig.alerts()
    assert len(rig.out.send_all()) == 1                     # an old area never waits
    rig.now += 180
    rig.alerts()
    sent = rig.out.send_all()
    assert len(sent) == 1
    assert headline(sent[0])[:2] == [
        "NWS ALERT: Wind Advisory - MORE AREAS", "Highland Lakes, Sussex, Stockholm"]
    rig.alerts()
    assert rig.out.send_all() == []


def test_rehearsal_combines_and_touches_nothing(rig):
    asked = len(rig.nws.asked)
    text = rig.say("ADMIN ALERTS TEST", TUX)
    assert text.startswith("Only you get this. 3 pretend notices made 1 message:")
    assert "NWS ALERT: TEST ONLY, NOT REAL\nVernon, Highland Lakes, Sussex\n" in text
    assert "Unknown command" in rig.say("ADMIN ALERTS TEST", TOM)
    assert rig.out.replies == [] and len(rig.nws.asked) == asked
    assert "No active alerts" in rig.say("ALERTS") and rig.weather.announcing
    rig.alerts()
    assert rig.out.send_all() == []
    rig.say("ADMIN ALERTS OFF", TUX)
    assert "made 1 message" in rig.say("ADMIN ALERTS TEST", TUX)        # works while off
    assert "Add an area" in Rig(zip_code="").say("ADMIN ALERTS TEST", TUX)


def test_extreme_alert_in_a_new_area_does_not_wait():
    rig = Rig()
    rig.nws.add_alert("t1", "Tornado Warning", "Extreme", at=[SUSSEX])
    rig.say("ADMIN LOCATION 07461", TUX)
    rig.alerts()
    assert "Tornado Warning" in rig.out.send_all()[0]


# --- one-time lookups ---------------------------------------------------------------------------------

def test_one_time_zip(rig):
    rig.nws.add_alert("t1", "Heat Advisory")
    text = rig.say("WEATHER 90210")
    assert text.startswith("Beverly Hills, CA") and "ALERT: Heat Advisory" in text
    assert "Sun: 40F" in text and "More: FORECAST 90210" in text
    asked = len(rig.nws.asked)
    assert rig.say("FORECAST 90210").startswith("Beverly Hills, CA, updated")
    assert len(rig.say("FORECAST WEEK 90210").split("\n")) == 8
    assert len(rig.nws.asked) == asked                      # reused, not fetched again
    assert len(rig.weather.places()) == 3
    rig.alerts()
    assert all("Beverly" not in t for t in rig.out.send_all())
    rig.now += 1000
    rig.say("WEATHER 90210")
    assert len(rig.nws.asked) > asked


def test_watched_zip_uses_the_saved_weather(rig):
    asked = len(rig.nws.asked)
    assert rig.say("WEATHER 07422").startswith("Highland Lakes, NJ")
    assert len(rig.nws.asked) == asked


def test_lookup_problems_are_explained(rig):
    assert "don't know ZIP" in rig.say("WEATHER 00000")
    rig.nws.online = False
    assert "can't reach" in rig.say("WEATHER 90210")
    rig.nws.online, rig.nws.covered = True, False
    assert "doesn't cover" in rig.say("WEATHER 48.85,2.35")


def test_lookup_works_without_any_areas():
    assert Rig(zip_code="").say("WEATHER 07462").startswith("Vernon, NJ")


def test_lookups_run_in_the_background():
    lookups, gate, got = Lookups(limit=1), threading.Event(), []
    lookups.start()
    assert lookups.submit(1, "A", lambda: gate.wait(5) and "one", got.append)
    time.sleep(0.1)                                         # the worker has taken it
    assert lookups.has(1, "A") and not lookups.has(2, "A")
    assert lookups.submit(1, "B", lambda: 1 / 0, got.append)
    assert not lookups.submit(1, "C", lambda: "x", got.append)
    gate.set()
    for _ in range(100):
        if not lookups.has(1, "B"):
            break
        time.sleep(0.02)
    assert got == ["one"] and lookups.thread.is_alive()


# --- upgrading ------------------------------------------------------------------------------------------

def test_single_location_and_sent_alerts_survive_the_upgrade(tmp_path, monkeypatch):
    path = str(tmp_path / "bbs.db")
    monkeypatch.setattr("database.database.MIGRATIONS", MIGRATIONS[:3])
    old = Database(path)
    with old.change() as db:
        db.execute("INSERT INTO settings VALUES ('weather.location',"
                   " '{\"name\": \"Vernon, NJ\", \"lat\": 41.185, \"lon\": -74.533}', 1)")
        db.execute("INSERT INTO weather_alerts VALUES ('a1', '41.185,-74.533', 1, 'Winter Storm"
                   " Warning', 'Severe', '', '', '', 1, 2, 3, 4)")
    old.close()
    monkeypatch.undo()
    rig = Rig(zip_code="")
    rig.db = rig.weather._db = rig.weather._settings._db = Database(path)
    assert rig.weather.places()[0]["name"] == "Vernon, NJ"
    rig.nws.add_alert("a1")
    rig.alerts()
    assert rig.out.send_all() == []
    rig.say("ADMIN LOCATION 07422", TUX)
    assert [p["name"] for p in rig.weather.places()] == ["Vernon, NJ", "Highland Lakes, NJ"]
