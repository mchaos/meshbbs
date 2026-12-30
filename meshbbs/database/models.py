"""The database layout, as a list of steps.

Each release adds steps to the end. Never edit a step that has been released, and only ever
add tables or columns, so that an older version still runs after a rollback.
"""

MIGRATIONS = [
    # 1: users, permissions, audit log (0.2.0)
    """
    CREATE TABLE users (
        node          INTEGER PRIMARY KEY,              -- Meshtastic node number
        name          TEXT NOT NULL UNIQUE COLLATE NOCASE,
        public_key    TEXT NOT NULL,                    -- the radio's key when registering
        about         TEXT NOT NULL DEFAULT '',
        registered_at INTEGER NOT NULL,
        last_active   INTEGER NOT NULL,
        message_count INTEGER NOT NULL DEFAULT 0
    );
    -- Kept apart from users: a node can be blocked, or made admin, before it registers.
    CREATE TABLE permissions (
        node       INTEGER PRIMARY KEY,
        role       TEXT NOT NULL CHECK (role IN ('blocked', 'moderator', 'admin')),
        granted_by INTEGER,                             -- NULL: set on the Pi itself
        granted_at INTEGER NOT NULL
    );
    CREATE TABLE audit_log (
        id     INTEGER PRIMARY KEY,
        at     INTEGER NOT NULL,
        actor  INTEGER,                                 -- NULL: done on the Pi itself
        action TEXT NOT NULL
    );
    """,
    # 2: saved settings and weather (0.3.0). Times are Unix seconds. `place` is "lat,lon".
    """
    CREATE TABLE settings (
        key        TEXT PRIMARY KEY,
        value      TEXT NOT NULL,
        changed_at INTEGER NOT NULL
    );
    CREATE TABLE updates (                              -- how each source is doing
        source       TEXT PRIMARY KEY,
        last_success INTEGER,
        last_error   TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE weather_observations (
        place       TEXT PRIMARY KEY,
        station     TEXT NOT NULL,
        observed_at INTEGER NOT NULL,
        fetched_at  INTEGER NOT NULL,
        conditions  TEXT NOT NULL,
        temp_f      REAL,
        feels_f     REAL,
        humidity    REAL,
        wind_mph    REAL,
        wind_from   REAL,
        gust_mph    REAL,
        rain_in     REAL
    );
    CREATE TABLE weather_forecasts (
        place      TEXT NOT NULL,
        starts_at  INTEGER NOT NULL,
        ends_at    INTEGER NOT NULL,
        fetched_at INTEGER NOT NULL,
        name       TEXT NOT NULL,
        daytime    INTEGER NOT NULL,
        temp_f     INTEGER,
        rain_pct   INTEGER,
        wind       TEXT NOT NULL,
        summary    TEXT NOT NULL,
        PRIMARY KEY (place, starts_at)
    );
    CREATE TABLE weather_alerts (
        id           TEXT PRIMARY KEY,                  -- the Weather Service's own ID
        place        TEXT NOT NULL,
        active       INTEGER NOT NULL,
        event        TEXT NOT NULL,
        severity     TEXT NOT NULL,
        area         TEXT NOT NULL,
        description  TEXT NOT NULL,
        instruction  TEXT NOT NULL,
        starts_at    INTEGER NOT NULL,
        ends_at      INTEGER NOT NULL,
        fetched_at   INTEGER NOT NULL,
        announced_at INTEGER                            -- NULL: not sent to the mesh
    );
    """,
    # 3: parks (0.4.0)
    """
    ALTER TABLE updates ADD COLUMN last_attempt INTEGER;
    CREATE TABLE parks (                                -- copied from parks.yaml at startup
        id       INTEGER PRIMARY KEY,
        name     TEXT NOT NULL UNIQUE,
        short    TEXT NOT NULL,
        state    TEXT NOT NULL,
        phone    TEXT NOT NULL,
        page     TEXT NOT NULL,
        position INTEGER NOT NULL                       -- the number users type
    );
    CREATE TABLE park_announcements (
        id         INTEGER PRIMARY KEY,
        park_id    INTEGER NOT NULL,                    -- 0: regional, not one park
        source     TEXT NOT NULL,                       -- who published it
        source_id  TEXT NOT NULL,                       -- the publisher's own ID
        source_url TEXT NOT NULL,
        title      TEXT NOT NULL,
        body       TEXT NOT NULL,
        posted_at  INTEGER,                             -- NULL: the publisher gave no date
        first_seen INTEGER NOT NULL,
        UNIQUE (park_id, source, source_id)
    );
    """,
    # 4: several weather areas (0.5.0). One alert can cover many areas. The columns place,
    # active and announced_at of weather_alerts are no longer used.
    """
    CREATE TABLE weather_alert_areas (
        alert_id     TEXT NOT NULL,
        area         TEXT NOT NULL,                     -- "lat,lon", as in other tables
        active       INTEGER NOT NULL,
        announced_at INTEGER,                           -- NULL: not sent to the mesh
        PRIMARY KEY (alert_id, area)
    );
    INSERT INTO weather_alert_areas SELECT id, place, active, announced_at FROM weather_alerts;
    """,
]
