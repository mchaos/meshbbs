from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from admin.admin_commands import AdminCommands
from core import config
from core.command_processor import CommandProcessor
from core.permissions import Role
from core.settings import Settings
from core.user_manager import UserError, UserManager
from database.database import Database
from radio.message_queue import BROADCAST
from scheduler.scheduler import Scheduler
from services.locations import find_place
from services.nws import WeatherService, measure
from services.sun import sun_times
from services.weather import Weather
from services.weather_commands import WeatherCommands
from tests.fake_nws import FakeNws, recorded

TUX, TOM = 0x1BA26C24, 0x6C80E13E
NEW_YORK = ZoneInfo("America/New_York")
START = int(datetime(2026, 12, 27, 12, 0, tzinfo=NEW_YORK).timestamp())


class Out:
    def __init__(self):
        self.replies = []

    def add(self, reply):
        self.replies.insert(0, reply) if reply.urgent else self.replies.append(reply)
        return True

    def send_all(self, ok=True):
        texts = []
        while self.replies:
            r = self.replies.pop(0)
            if r.wanted():
                texts.append(r.packets[0])
                r.on_done(ok)
            else:
                r.on_done(False)
        return texts


class Rig:
    def __init__(self, zip_code="07462", **weather):
        self.now = START
        def clock(): return self.now
        self.db, self.nws, self.out = Database(":memory:"), FakeNws(START), Out()
        cfg = config.build({"weather": weather})["weather"]
        self.weather = Weather(self.db, Settings(self.db, clock), WeatherService(self.nws), cfg,
                               200, clock)
        self.users = UserManager(self.db, 500, True, clock)
        self.users.set_role(TUX, Role.ADMIN, None)
        for node, name in ((TUX, "Tux"), (TOM, "Tom")):
            self.users.register(self.users.identify(node, "k", True), name)
        self.processor = CommandProcessor()
        admin = AdminCommands(self.processor, self.users)
        WeatherCommands(self.processor, admin, self.weather, cfg, clock).register()
        admin.register()
        if zip_code:
            self.weather.add_place(zip_code, None)
            self.weather._just_added.clear()        # as if added long ago
            self.refresh()

    def refresh(self):
        self.weather.refresh_current()
        self.weather.refresh_forecast()
        self.alerts()

    def alerts(self):
        self.nws.now = self.now
        try:
            self.weather.refresh_alerts()
        finally:
            self.weather.announce(self.out)

    def say(self, text, node=TOM):
        result = self.processor.run(self.users.identify(node, "k", True), text)
        return result.later() if result.later else result.text


@pytest.fixture
def rig():
    return Rig()


# --- locations ---------------------------------------------------------------------------

def test_zip_codes():
    assert find_place("07462") == {"name": "Vernon, NJ", "lat": 41.185, "lon": -74.533}
    assert find_place(" 10990-1234 ")["name"] == "Warwick, NY"
    assert find_place("41.2, -74.5") == {"name": "", "lat": 41.2, "lon": -74.5}


@pytest.mark.parametrize("bad", ["", "7462", "00000", "Vernon", "99,999", "91,0", "07462; rm"])
def test_bad_locations(bad):
    with pytest.raises(UserError):
        find_place(bad)


def test_admin_sets_location_by_zip():
    rig = Rig(zip_code="")
    assert "No weather areas" in rig.say("WEATHER") and "ADMIN LOCATION" in rig.say("ALERTS")
    rig.refresh()                                       # harmless without a location
    assert "No areas yet" in rig.say("ADMIN LOCATION", TUX)
    assert "Vernon, NJ" in rig.say("ADMIN LOCATION 07462", TUX)
    assert "Still loading" in rig.say("WEATHER")
    rig.refresh()
    assert "Vernon, NJ" in rig.say("WEATHER")
    assert rig.nws.asked[0][0].endswith("/points/41.1850,-74.5330")
    assert "Unknown command" in rig.say("ADMIN LOCATION 90210", TOM)
    row = rig.db.one("SELECT actor, action FROM audit_log ORDER BY id DESC")
    assert tuple(row) == (TUX, "added weather area Vernon, NJ")


def test_removed_area_is_forgotten(rig):
    rig.say("ADMIN LOCATION 90210", TUX)
    assert "Removed Vernon, NJ" in rig.say("ADMIN LOCATION REMOVE 07462", TUX)
    assert "Still loading the weather for Beverly Hills" in rig.say("WEATHER")
    rig.refresh()
    assert rig.db.one("SELECT count(*) AS n FROM weather_forecasts WHERE place LIKE '41%'")["n"] == 0


def test_location_from_config_file():
    assert Rig(zip_code="", location="07462").weather.places()[0]["name"] == "Vernon, NJ"
    with pytest.raises(config.ConfigError, match="quotes"):
        config.build({"weather": {"location": 3890}})       # how YAML reads 07462 unquoted


def test_place_outside_the_us():
    rig = Rig(zip_code="")
    rig.nws.covered = False
    rig.say("ADMIN LOCATION 48.85,2.35", TUX)
    with pytest.raises(Exception, match="doesn't cover"):
        rig.weather.refresh_current()
    assert "doesn't cover" in rig.say("WEATHER")


# --- current weather and forecast --------------------------------------------------------------

def test_current_weather(rig):
    text = rig.say("WEATHER")
    assert text.split("\n") == [
        "Vernon, NJ 11:50 AM", "73F (feels 74F), Mostly Cloudy",
        "Humidity 76%, wind N 5 mph", "Sun 7:22 AM to 4:35 PM",
        "Sun: 40F 20%, Chance Showers And Thunderstorms, S 10 mph",
        "Sun night: 39F 20%, Chance Showers And Thunderstorms, S 10 mph", "More: FORECAST"]


def test_units_are_converted():
    assert round(measure({"value": 0, "unitCode": "wmoUnit:degC"}, "temperature")) == 32
    assert round(measure({"value": 10, "unitCode": "unit:m_s-1"}, "speed")) == 22
    assert round(measure({"value": 25.4, "unitCode": "wmoUnit:mm"}, "rain")) == 1
    assert measure({"value": None, "unitCode": "wmoUnit:mm"}, "rain") is None
    assert measure(None, "speed") is None


def test_forecasts(rig):
    text = rig.say("FORECAST")
    assert "Sun: 40F 20%, Chance Showers And Thunderstorms, S 10 mph" in text
    assert "Sun night: 39F" in text and len(text.split("\n")) == 6
    week = rig.say("FORECAST WEEK").split("\n")
    assert len(week) == 8 and week[1].startswith("Sun 40F/39F 20%")
    assert "isn't on the list" in rig.say("FORECAST banana")


@pytest.mark.parametrize("name", ["gridpoints_forecast_strings_us", "gridpoints_forecast_us"])
def test_recorded_forecasts_can_be_read(rig, name):
    rig.nws.forecast = recorded(name)
    rig.weather.refresh_forecast()
    assert rig.db.one("SELECT temp_f FROM weather_forecasts ORDER BY starts_at")["temp_f"] == 41


def test_empty_reply_keeps_the_old_forecast(rig):
    rig.nws.forecast = recorded("gridpoints_forecast_empty_us")
    with pytest.raises(Exception, match="empty forecast"):
        rig.weather.refresh_forecast()
    assert "Sun: 40F" in rig.say("FORECAST")


def test_missing_values_are_left_out(rig):
    p = rig.nws.observation["properties"]
    for key in ("relativeHumidity", "windSpeed", "heatIndex", "windChill", "textDescription"):
        p[key] = None
    rig.weather.refresh_current()
    assert rig.say("WEATHER").split("\n")[1] == "73F"


# --- offline ----------------------------------------------------------------------------------

def test_offline_shows_old_data_marked_as_old(rig):
    rig.nws.online = False
    rig.now += 5 * 3600
    for job in (rig.weather.refresh_current, rig.weather.refresh_forecast):
        with pytest.raises(Exception, match="No answer"):
            job()
    assert "OLD: this is 5h 10m old" in rig.say("WEATHER")
    assert "OLD: this is 5h 0m old" in rig.say("FORECAST")
    assert "CAUTION: last checked 12 PM" in rig.say("ALERTS")


def test_never_online():
    rig = Rig(zip_code="")
    rig.nws.online = False
    rig.say("ADMIN LOCATION 07462", TUX)
    with pytest.raises(Exception):
        rig.refresh()
    assert "can't reach" in rig.say("WEATHER")


# --- alerts ----------------------------------------------------------------------------------------

def test_no_alerts_says_when_it_checked(rig):
    assert rig.say("ALERTS") == "No active alerts for Vernon, NJ.\nChecked 12 PM"


def test_alert_list_and_full_text(rig):
    rig.nws.add_alert("a1")
    rig.nws.add_alert("a2", "Tornado Warning", "Extreme", starts=-60, ends=1800)
    rig.alerts()
    assert rig.say("ALERTS").split("\n") == [
        "1 Tornado Warning", "Vernon, NJ", "Now until 12:30 PM", "2 Winter Storm Warning",
        "Vernon, NJ", "1 PM to Mon 12 PM", "Send a number for the full text."]
    assert "Travel only in an emergency" in rig.say("ALERTS 2")
    assert "ALERT: Tornado Warning, Winter Storm Warning" in rig.say("WEATHER")
    for bad in ("3", "0", "x", "9999"):
        assert "No such alert" in rig.say(f"ALERTS {bad}")


def test_alert_is_announced_once_on_the_channel(rig):
    rig.nws.add_alert("a1")
    rig.alerts()
    reply = rig.out.replies[0]
    assert reply.node == BROADCAST and reply.channel == 0 and reply.urgent
    assert rig.out.send_all() == [
        "NWS ALERT: Winter Storm Warning\nVernon, NJ\n1 PM to Mon 12 PM\n"
        "Travel only in an emergency.\nDM me ALERTS for details."]
    rig.alerts()
    assert rig.out.send_all() == []


def test_reissued_alert_is_not_repeated_unless_worse(rig):
    rig.nws.add_alert("a1")
    rig.alerts()
    rig.out.send_all()
    for new, old in (("a2", "a1"), ("a3", "a2")):       # a3 no longer mentions a1
        rig.nws.alerts = []
        rig.nws.add_alert(new, replaces=[old])
        rig.alerts()
        assert rig.out.send_all() == []
    rig.nws.alerts = []
    rig.nws.add_alert("a4", severity="Extreme", replaces=["a3"])
    rig.alerts()
    assert len(rig.out.send_all()) == 1


def test_watch_upgraded_to_warning_is_announced(rig):
    rig.nws.add_alert("a1", "Winter Storm Watch")
    rig.alerts()
    rig.out.send_all()
    rig.nws.alerts = []
    rig.nws.add_alert("a2", "Winter Storm Warning", replaces=["a1"])
    rig.alerts()
    assert len(rig.out.send_all()) == 1


def test_admin_switch(rig):
    assert "ON (channel 0)" in rig.say("ADMIN ALERTS", TUX)
    rig.nws.add_alert("a1")
    rig.alerts()                                            # queued, then switched off
    assert "OFF" in rig.say("ADMIN ALERTS OFF", TUX)
    assert rig.out.send_all() == []
    rig.alerts()
    assert rig.out.replies == []
    assert "Winter Storm" in rig.say("ALERTS")              # still there for anyone who asks
    assert "ON" in rig.say("ADMIN ALERTS on", TUX)
    rig.alerts()
    assert len(rig.out.send_all()) == 1
    assert "Use: ADMIN ALERTS" in rig.say("ADMIN ALERTS maybe", TUX)
    assert "Unknown command" in rig.say("ADMIN ALERTS OFF", TOM)


def test_unsent_announcement_is_tried_again(rig):
    rig.nws.add_alert("a1")
    rig.alerts()
    rig.alerts()
    assert len(rig.out.replies) == 1
    rig.out.send_all(ok=False)
    rig.alerts()
    assert len(rig.out.send_all()) == 1


def test_expired_and_cancelled_alerts_are_not_announced(rig):
    rig.nws.add_alert("a1", ends=600, starts=-60)
    rig.nws.add_alert("a2")
    rig.alerts()
    rig.now += 700
    rig.nws.alerts = []                                     # a2 was cancelled
    rig.nws.now = rig.now
    rig.weather.refresh_alerts()
    assert rig.out.send_all() == []


@pytest.mark.parametrize("change", [
    {"status": "Test"}, {"status": "Exercise"}, {"messageType": "Cancel"}, {"event": None},
    {"onset": None, "effective": None, "sent": None}])
def test_tests_and_broken_alerts_are_ignored(rig, change):
    rig.nws.add_alert("a1", **change)
    rig.alerts()
    assert rig.out.replies == [] and "No active alerts" in rig.say("ALERTS")


def test_hourly_limit_keeps_the_worst_and_never_holds_extreme():
    rig = Rig(max_announcements_per_hour=2)
    for i, severity in enumerate(("Minor", "Severe", "Extreme", "Moderate", "Extreme", "Extreme")):
        rig.nws.add_alert(f"a{i}", f"Alert {i}", severity)
    rig.alerts()
    assert [t.split("\n")[0][-1] for t in rig.out.send_all()] == ["2", "4", "5"]
    rig.now += 3700
    rig.alerts()
    assert [t.split("\n")[0][-1] for t in rig.out.send_all()] == ["1", "3"]


def test_failed_check_announces_nothing_and_keeps_alerts(rig):
    rig.nws.add_alert("a1")
    rig.alerts()
    rig.out.send_all()
    rig.nws.online = False
    with pytest.raises(Exception):
        rig.alerts()
    assert "Winter Storm" in rig.say("ALERTS")


def test_recorded_alert_can_be_read(rig):
    rig.nws.alerts = recorded("alerts_active_zone")["features"]
    found = rig.weather._nws.alerts(45, -122)
    assert found[0]["event"] == "Flood Watch" and len(found[0]["replaces"]) == 4


@pytest.mark.parametrize("event", ["X" * 60, "Special Weather Statement"])
def test_announcement_always_fits_one_packet(rig, event):
    rig.nws.add_alert("a1", event, instruction="Word " * 100)
    rig.alerts()
    assert len(rig.out.replies[0].packets[0].encode()) <= 200


# --- sun and scheduler ---------------------------------------------------------------------------

def test_sun_times():
    rise, fall = sun_times(41.185, -74.533, date(2026, 6, 21))
    assert datetime.fromtimestamp(rise, NEW_YORK).strftime("%H:%M") == "05:25"
    assert datetime.fromtimestamp(fall, NEW_YORK).strftime("%H:%M") == "20:34"
    assert sun_times(80, 0, date(2026, 12, 21)) is None


def test_scheduler_retries_sooner_after_a_failure():
    import threading
    now, runs, broken = [0.0], [], [True]

    def job():
        runs.append(now[0])
        if broken[0]:
            raise RuntimeError("offline")

    s = Scheduler(threading.Event(), clock=lambda: now[0])
    s.add("job", 3600, job)
    for now[0] in range(0, 400, 10):
        s.run_due()
    assert runs == [0, 60, 180]                 # waits 60, then 120, then 240 seconds
    broken[0] = False
    for now[0] in range(420, 8000, 10):
        s.run_due()
    assert runs[3:] == [420, 4020, 7620]
    s.run_now("job")
    s.run_due()
    assert len(runs) == 7
