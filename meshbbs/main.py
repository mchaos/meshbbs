#!/usr/bin/env python3
"""MeshBBS entry point.

  main.py                  run the BBS
  main.py --console        try the commands in this terminal, without a radio
  main.py --check-config   check the configuration, then exit
  main.py --radio-check    show what the radio knows and hears (stop the BBS first)
  main.py --add-key ID KEY store a user's public key in the BBS radio (stop the BBS first)
  main.py --add-channel LINK
                           add a channel to the BBS radio from its share link (stop the BBS
                           first)
  main.py --set-role ID ROLE
                           make a node admin, moderator, user or blocked
  main.py --reset-key ID   accept a new key from a registered node, after a radio was
                           erased or replaced
  main.py --check-weather ZIP [ZIP ...]
                           fetch the weather for ZIP codes and show it. Changes nothing
  main.py --check-parks    fetch one park page and the trail feeds and show them. Changes
                           nothing
  main.py --backup         copy the database into data/backups

Run anything that touches the database as the BBS's own user: sudo -u meshbbs ...
"""
import argparse
import logging
import logging.handlers
import os
import re
import signal
import sqlite3
import sys
import threading

from admin.admin_commands import AdminCommands
from admin.channel_commands import ChannelCommands
from core import config
from core.basic_commands import BasicCommands
from core.channels import Channels
from core.command_processor import CommandProcessor
from core.permissions import Role, parse_role
from core.response_manager import ResponseManager
from core.settings import Settings
from core.user_commands import UserCommands
from core.user_manager import UserManager
from core.version import VERSION
from database.backups import back_up
from database.database import Database, DatabaseError

BASE = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger("meshbbs")


def set_up_logging(cfg):
    settings = cfg["logging"]
    directory = config.log_directory(cfg, BASE)
    os.makedirs(directory, exist_ok=True)
    to_file = logging.handlers.RotatingFileHandler(
        os.path.join(directory, "meshbbs.log"),
        maxBytes=settings["max_file_kb"] * 1024,
        backupCount=settings["backup_files"],
        encoding="utf-8",
    )
    logging.basicConfig(
        level=logging.WARNING,      # for libraries; the BBS's own level is set below
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[to_file, logging.StreamHandler()],
    )
    log.setLevel(settings["level"])


def make_responses(cfg):
    traffic = cfg["traffic"]
    return ResponseManager(traffic["max_packet_bytes"], traffic["packets_per_reply"],
                           cfg["sessions"]["timeout_seconds"])


def make_users(cfg, db):
    return UserManager(db, cfg["users"]["max_accounts"], cfg["users"]["require_encryption"])


def make_weather(cfg, db, on_radio=lambda: None):
    # Imported here so the other command-line tools start quickly.
    from services.http import Http
    from services.nws import WeatherService
    from services.weather import Weather
    settings = Settings(db)
    channels = Channels(settings, cfg["weather"]["announce_channel"],
                        cfg["bbs"]["channel_word"], on_radio)
    return Weather(db, settings, WeatherService(Http(cfg["internet"]["contact"])),
                   cfg["weather"], cfg["traffic"]["max_packet_bytes"], channels=channels)


def load_parks(args):
    """parks.yaml sits beside config.yaml. Without one, use the list that comes with the BBS."""
    from services.park_sources import load_parks_file
    path = os.path.join(os.path.dirname(os.path.abspath(args.config)), "parks.yaml")
    if not os.path.exists(path):
        path = os.path.join(BASE, "config", "parks.example.yaml")
    return load_parks_file(path)


def make_parks(cfg, db, listed):
    from services.http import Http
    from services.parks import Parks
    parks = Parks(db, Http(cfg["internet"]["contact"]), cfg["parks"], listed)
    parks.sync()
    return parks


def add_commands(cfg, processor, users, weather, parks, link=None, queue=None):
    from services.park_commands import ParkCommands
    from services.weather_commands import WeatherCommands
    BasicCommands(processor, cfg["bbs"], users, link, queue).register()
    admin = AdminCommands(processor, users)
    WeatherCommands(processor, admin, weather, cfg["weather"]).register()
    ParkCommands(processor, admin, parks).register()
    ChannelCommands(admin, weather.channels).register()
    UserCommands(processor, users).register()
    admin.register()


def add_jobs(cfg, scheduler, weather, parks, queue):
    def alerts():
        try:
            weather.refresh_alerts()
        finally:
            weather.announce(queue)     # one failing area must not silence the others

    minutes = cfg["weather"]
    scheduler.add("Weather alerts", minutes["alert_minutes"] * 60, alerts)
    scheduler.add("Current weather", minutes["current_minutes"] * 60, weather.refresh_current)
    scheduler.add("Forecast", minutes["forecast_minutes"] * 60, weather.refresh_forecast)
    weather.on_location_change = lambda: scheduler.run_now(
        "Weather alerts", "Current weather", "Forecast")
    scheduler.add("Parks", 60, parks.refresh_next)


def run_console(cfg, listed):
    processor, responses = CommandProcessor(), make_responses(cfg)
    db = Database(":memory:")
    users, weather = make_users(cfg, db), make_weather(cfg, db)
    users.set_role(1, Role.ADMIN, None)
    add_commands(cfg, processor, users, weather, make_parks(cfg, db, listed))
    weather.on_location_change = lambda: fetch_all(weather)
    print("Console mode: no radio, and nothing is saved. You become an admin when you\n"
          "REGISTER. Type HELP, or press Ctrl-D to leave.")
    while True:
        try:
            text = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not text:
            continue
        packets = responses.more(1) if text.upper() == "MORE" else None
        if not packets:
            result = processor.run(users.identify(1, "console", True), text)
            packets = responses.packets(1, result.later() if result.later else result.text)
        for p in packets:
            print(f"{p}\n  -- packet, {len(p.encode())} bytes --")


def fetch_all(weather):
    """Fetch everything at once. Returns a list of problems."""
    problems = []
    for job in (weather.refresh_current, weather.refresh_forecast, weather.refresh_alerts):
        try:
            job()
        except Exception as e:
            problems.append(f"{job.__name__}: {e or type(e).__name__}")
    return problems


def check_parks(cfg, listed):
    db, processor = Database(":memory:"), CommandProcessor()
    users, parks = make_users(cfg, db), make_parks(cfg, db, listed)
    add_commands(cfg, processor, users, make_weather(cfg, db), parks)
    problems = parks.try_each_kind()
    for command in ("PARKS", "PARKNEWS", *(f"PARKS {p['position']}" for p in parks.with_news())):
        print(f"--- {command}\n{processor.run(users.identify(1), command).text}\n")
    print("Only one New York page was fetched, because that site asks programs to wait 5\n"
          "minutes between pages. The BBS itself fetches the rest a few minutes apart.")
    for problem in problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    return 1 if problems else 0


def check_weather(cfg, where, listed):
    from core.user_manager import UserError
    db, processor = Database(":memory:"), CommandProcessor()
    users, weather = make_users(cfg, db), make_weather(cfg, db)
    add_commands(cfg, processor, users, weather, make_parks(cfg, db, listed))
    try:
        for text in where:
            weather.add_place(text, None)
    except UserError as e:
        print(e, file=sys.stderr)
        return 1
    problems = fetch_all(weather)
    commands = ["WEATHER", "FORECAST 1", "FORECAST WEEK 1", "ALERTS"]
    if len(where) > 1:
        commands[1:1] = [f"WEATHER {n}" for n in range(1, len(where) + 1)]
    for command in commands:
        print(f"--- {command}\n{processor.run(users.identify(1), command).text}\n")
    for group in weather.alert_groups():
        print(f"--- would be announced\n{weather.announcement(group)}\n")
    for problem in problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    return 1 if problems else 0


def run_bbs(cfg, listed):
    # Imported here so --console and --check-config work without the radio library.
    from core.lookups import Lookups
    from core.message_handler import MessageHandler
    from radio.connection_manager import ConnectionManager
    from radio.message_queue import OutboundQueue
    from scheduler.scheduler import Scheduler

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    try:
        db = Database(config.database_path(cfg, BASE))
    except DatabaseError as e:
        log.critical("%s", e)
        return 1
    users = make_users(cfg, db)
    processor = CommandProcessor(cfg["sessions"]["timeout_seconds"])
    link = ConnectionManager(cfg["radio"], lambda m: handler.submit(m), stop)
    queue = OutboundQueue(link, cfg["traffic"], stop)
    lookups = Lookups()
    weather, parks = make_weather(cfg, db, link.channels), make_parks(cfg, db, listed)
    scheduler = Scheduler(stop)
    handler = MessageHandler(processor, users, make_responses(cfg), queue, cfg["traffic"],
                             lookups=lookups, channels=weather.channels)
    add_commands(cfg, processor, users, weather, parks, link, queue)
    add_jobs(cfg, scheduler, weather, parks, queue)

    log.info("MeshBBS %s starting", VERSION)
    parts = (handler, lookups, queue, link, scheduler)
    for part in parts:
        part.start()

    failed = None
    while not failed and not stop.wait(2):
        failed = next((p.thread.name for p in parts if not p.thread.is_alive()), None)
    if stop.is_set():       # threads end normally during a shutdown
        failed = None
    if failed:
        log.critical("The %s thread stopped. Exiting so systemd can restart the BBS.", failed)
    else:
        log.info("Stopping")
    stop.set()
    link.thread.join(5)
    queue.thread.join(5)
    scheduler.thread.join(5)
    link.radio.close()
    db.close()
    return 1 if failed else 0


def run_database_tool(cfg, args):
    path = config.database_path(cfg, BASE)
    folder = os.path.dirname(path)
    if os.geteuid() == 0 and os.path.isdir(folder) and os.stat(folder).st_uid != 0:
        # Files made by root would lock the BBS out of its own database.
        print("Run this as the BBS's own user: sudo -u meshbbs ...", file=sys.stderr)
        return 1
    try:
        if args.backup:
            print(f"Saved {back_up(path)}")
            return 0
        node_text = args.reset_key or args.set_role[0]
        role = parse_role(args.set_role[1]) if args.set_role else None
        if not re.fullmatch(r"![0-9a-fA-F]{8}", node_text) or (args.set_role and role is None):
            print("Use: --set-role '!a1b2c3d4' admin   (or moderator, user, blocked)\n"
                  "     --reset-key '!a1b2c3d4'", file=sys.stderr)
            return 1
        node = int(node_text[1:], 16)
        db = Database(path)
        users = make_users(cfg, db)
        if args.reset_key:
            user = users.get(node)
            if user is None:
                print(f"{node_text} has no account.", file=sys.stderr)
                return 1
            users.reset_key(user, None)
            print(f"Done. {user.name}'s next message sets their new key.")
            return 0
        users.set_role(node, role, None)
    except (DatabaseError, OSError, sqlite3.Error) as e:
        print(e, file=sys.stderr)
        return 1
    print(f"{node_text} is now {role.label}.")
    if role > Role.USER:
        print("It takes effect once that radio has registered.")
    return 0


def run_radio_tool(cfg, args):
    from radio import radio_check
    from radio.meshtastic_interface import RadioError
    try:
        if args.add_key:
            radio_check.add_key(cfg["radio"], *args.add_key)
        elif args.add_channel:
            radio_check.add_channel(cfg["radio"], args.add_channel)
        else:
            radio_check.run_check(cfg["radio"], args.radio_check)
    except RadioError as e:
        print(f"\n{e}", file=sys.stderr)
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description="MeshBBS, a BBS for Meshtastic")
    parser.add_argument("--config", default=os.path.join(BASE, "config", "config.yaml"))
    parser.add_argument("--console", action="store_true", help="try commands without a radio")
    parser.add_argument("--check-config", action="store_true")
    parser.add_argument("--radio-check", nargs="?", type=int, const=180, metavar="SECONDS",
                        help="show what the radio knows and hears")
    parser.add_argument("--add-key", nargs=2, metavar=("NODE_ID", "PUBLIC_KEY"),
                        help="store a user's public key in the BBS radio")
    parser.add_argument("--add-channel", metavar="LINK",
                        help="add a channel to the BBS radio from its share link")
    parser.add_argument("--set-role", nargs=2, metavar=("NODE_ID", "ROLE"),
                        help="make a node admin, moderator, user or blocked")
    parser.add_argument("--reset-key", metavar="NODE_ID",
                        help="accept a new key from a registered node")
    parser.add_argument("--check-weather", nargs="+", metavar="ZIP",
                        help="fetch and show the weather for ZIP codes")
    parser.add_argument("--check-parks", action="store_true",
                        help="fetch and show some park news")
    parser.add_argument("--backup", action="store_true", help="back up the database")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    try:
        cfg, listed = config.load(args.config), load_parks(args)
    except config.ConfigError as e:
        print(f"Configuration problem: {e}", file=sys.stderr)
        return 2
    if args.check_config:
        print("Configuration OK")
        return 0
    if args.check_weather:
        return check_weather(cfg, args.check_weather, listed)
    if args.check_parks:
        return check_parks(cfg, listed)
    if args.console:
        return run_console(cfg, listed)
    if args.backup or args.set_role or args.reset_key:
        return run_database_tool(cfg, args)
    if args.radio_check is not None or args.add_key or args.add_channel:
        return run_radio_tool(cfg, args)
    try:
        set_up_logging(cfg)
    except OSError as e:
        print(f"Cannot write logs: {e}", file=sys.stderr)
        return 2
    return run_bbs(cfg, listed)


if __name__ == "__main__":
    sys.exit(main())
