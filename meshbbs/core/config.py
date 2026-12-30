"""Loads config.yaml, fills in defaults, and rejects bad values with clear messages."""
import copy
import os

import yaml

from core.channels import WORD_RULE


class ConfigError(Exception):
    """The configuration file is missing, unreadable, or has a bad value."""


DEFAULTS = {
    "bbs": {"name": "MeshBBS", "description": "Off-grid info and community board.",
            "channel_word": "!htux"},
    "radio": {
        "port": "auto",
        "connect_timeout_seconds": 60,
        "reconnect_min_seconds": 5,
        "reconnect_max_seconds": 60,
        "load_node_list": True,
    },
    "traffic": {
        "max_packet_bytes": 200,
        "packets_per_reply": 3,
        "packet_delay_seconds": 3,
        "ack_timeout_seconds": 45,
        "reply_expiry_seconds": 300,
        "max_queued_replies": 30,
        "commands_per_minute": 8,
        "max_request_age_seconds": 600,
    },
    "users": {"max_accounts": 500, "require_encryption": True},
    "weather": {
        "location": "",
        "current_minutes": 15,
        "forecast_minutes": 60,
        "alert_minutes": 5,
        "announce_channel": 0,
        "max_announcements_per_hour": 6,
    },
    "parks": {"check_hours": 3, "note_days": 30},
    "internet": {"contact": ""},
    "database": {"path": "data/meshbbs.db"},
    "sessions": {"timeout_seconds": 900},
    "logging": {"level": "INFO", "directory": "logs", "max_file_kb": 1024, "backup_files": 3},
}

# (section, key): (lowest, highest)
RANGES = {
    ("radio", "connect_timeout_seconds"): (10, 600),
    ("radio", "reconnect_min_seconds"): (1, 3600),
    ("radio", "reconnect_max_seconds"): (1, 3600),
    ("traffic", "max_packet_bytes"): (50, 230),
    ("traffic", "packets_per_reply"): (1, 10),
    ("traffic", "packet_delay_seconds"): (0, 300),
    ("traffic", "ack_timeout_seconds"): (0, 300),
    ("traffic", "reply_expiry_seconds"): (10, 86400),
    ("traffic", "max_queued_replies"): (1, 500),
    ("traffic", "commands_per_minute"): (1, 60),
    ("traffic", "max_request_age_seconds"): (10, 86400),
    ("weather", "current_minutes"): (5, 1440),
    ("weather", "forecast_minutes"): (15, 1440),
    ("weather", "alert_minutes"): (1, 1440),
    ("weather", "announce_channel"): (0, 7),
    ("weather", "max_announcements_per_hour"): (1, 60),
    ("parks", "check_hours"): (1, 168),
    ("parks", "note_days"): (1, 365),
    ("users", "max_accounts"): (1, 10000),
    ("sessions", "timeout_seconds"): (30, 86400),
    ("logging", "max_file_kb"): (16, 102400),
    ("logging", "backup_files"): (1, 50),
}
WHOLE_NUMBERS = {
    "max_packet_bytes", "packets_per_reply", "max_queued_replies",
    "commands_per_minute", "max_file_kb", "backup_files", "max_accounts",
    "announce_channel", "max_announcements_per_hour",
}
MAY_BE_BLANK = {("weather", "location"), ("internet", "contact")}
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def load(path):
    """Return the full configuration as nested dictionaries."""
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except FileNotFoundError:
        raise ConfigError(
            f"No configuration at {path}. Copy config.example.yaml to that path."
        ) from None
    except PermissionError:
        raise ConfigError(f"No permission to read {path}.") from None
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path} is not valid YAML: {e}") from None
    return build(data or {})


def build(data):
    """Merge user settings over the defaults, then validate the result."""
    if not isinstance(data, dict):
        raise ConfigError("The configuration must be a set of named sections.")
    cfg = copy.deepcopy(DEFAULTS)
    for section, values in data.items():
        if section not in cfg:
            raise ConfigError(f"Unknown section '{section}'. Known: {', '.join(cfg)}.")
        if values is None:
            continue
        if not isinstance(values, dict):
            raise ConfigError(f"Section '{section}' must contain settings.")
        for key, value in values.items():
            if key not in cfg[section]:
                raise ConfigError(
                    f"Unknown setting '{section}.{key}'. Known: {', '.join(cfg[section])}."
                )
            cfg[section][key] = value
    _validate(cfg)
    return cfg


def _validate(cfg):
    for section, values in DEFAULTS.items():
        for key, default in values.items():
            value, name = cfg[section][key], f"{section}.{key}"
            if isinstance(default, bool):
                if not isinstance(value, bool):
                    raise ConfigError(f"{name} must be true or false.")
            elif isinstance(default, (int, float)):
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ConfigError(f"{name} must be a number.")
                if key in WHOLE_NUMBERS and not isinstance(value, int):
                    raise ConfigError(f"{name} must be a whole number.")
                low, high = RANGES[(section, key)]
                if not low <= value <= high:
                    raise ConfigError(f"{name} must be between {low} and {high}.")
            elif not isinstance(value, str):
                raise ConfigError(f'{name} must be text. Put quotes around it, like "07462".')
            elif not value.strip() and (section, key) not in MAY_BE_BLANK:
                raise ConfigError(f"{name} must not be blank.")
    if not WORD_RULE.fullmatch(cfg["bbs"]["channel_word"]):
        raise ConfigError("bbs.channel_word must be 2-12 characters starting with a symbol, "
                          "like !htux.")
    if len(cfg["bbs"]["name"].encode()) > 30:
        raise ConfigError("bbs.name must be 30 bytes or less.")
    if cfg["radio"]["reconnect_max_seconds"] < cfg["radio"]["reconnect_min_seconds"]:
        raise ConfigError("radio.reconnect_max_seconds is below reconnect_min_seconds.")
    cfg["logging"]["level"] = cfg["logging"]["level"].upper()
    if cfg["logging"]["level"] not in LEVELS:
        raise ConfigError(f"logging.level must be one of {', '.join(LEVELS)}.")


def database_path(cfg, base):
    return os.path.join(base, cfg["database"]["path"])


def log_directory(cfg, base):
    return os.path.join(base, cfg["logging"]["directory"])
