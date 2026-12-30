# MeshBBS

A bulletin board that people reach by sending direct messages over Meshtastic. It runs on a
Raspberry Pi Zero W or Zero 2 W with a Meshtastic radio on USB.

**This is version 0.6.0, Phase 4 of 8:** radio link, commands, user accounts, weather for several
areas with automatic alerts, and park notices. News, boards and mail come in later phases.

## What you need

- Raspberry Pi Zero W or Zero 2 W with Raspberry Pi OS Lite (32-bit for the Zero W)
- A Meshtastic radio with its region set, and working with your phone
- A micro-USB OTG adapter and a USB **data** cable. Some cables only charge.
- A second Meshtastic radio with a phone, to test with

Plug the radio into the Pi's port marked **USB**, not the one marked **PWR IN**.

## Install

Copy the zip to the Pi, then on the Pi:

    sudo apt update && sudo apt install -y unzip
    unzip -o meshbbs.zip
    cd meshbbs
    sudo bash install.sh

The Pi needs internet for this step only. Then watch it connect:

    journalctl -u meshbbs -f

You should see `Radio connected as !xxxxxxxx`. The BBS now starts whenever the Pi boots.

## Phase 1 acceptance test

1. On your phone, connected to the **second** radio, find the BBS node in the node list.
2. Send it a **direct message**: `HELP`
3. You should get the command list back, and the Pi's log should say `confirmed`.
4. Unplug the BBS radio, wait 10 seconds, plug it back in, and send `STATUS`.
5. Run `sudo reboot`, wait for the Pi to come back, and send `HELP` again.

## Commands

| Command | Also | What it does |
|---|---|---|
| HELP | H, ? | List commands. `HELP STATUS` explains one |
| MENU | M | Main menu; reply with a letter or number |
| STATUS | S | Uptime, radio link, queue, delivery counts |
| INFO | I, ABOUT | About this BBS |
| MORE | | Next page of a long reply |
| WEATHER | W, WX | Your areas by town. Reply with a number to open one |
| WEATHER 10001 | | One-time weather for any US ZIP code |
| FORECAST | F | Next 2 days, by area. `FORECAST WEEK 2` shows 7 days for area 2. Takes a ZIP too |
| ALERTS | A | Weather alerts. `ALERTS 1` shows the full text of the first |
| PARKS | K | List of parks. `PARKS 6` opens one, `PARKS 6.1` reads its first notice |
| PARKNEWS | PN | Newest notices from every park |
| PARKSEARCH `<words>` | PS | Search. `PARKSEARCH CLOSURES` also finds "closed" |
| REGISTER `<name>` | REG, JOIN | Create an account |
| PROFILE | P | Your account. `PROFILE Tom` shows someone else's |
| PROFILE ABOUT `<text>` | | Describe yourself; leave the text out to remove it |
| USERS | U | Who is registered |
| ADMIN | | Manage users; only staff can see it |

Try them without a radio (nothing is saved):

    sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --console

After any numbered list (areas, alerts, parks), just send the number. Sending any other command
ends the list, and numbers open the main menu again. A list stays open for 15 minutes.

## Accounts and administrators

An account belongs to a radio **and its encryption key**. Someone who fakes your node ID does
not get into your account, and nobody has a password to send over the air.

Make yourself administrator, on the Pi, using your own radio's node ID:

    sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --set-role '!yourid' admin

Then send `REGISTER <name>` from that radio, if you haven't already. Administrators can use:

| Command | What it does |
|---|---|
| ADMIN USERS | Everyone's name, node ID and role |
| ADMIN ROLE Tom MOD | Set a role: USER, MOD or ADMIN |
| ADMIN LOCATION 07462 | Watch another area, by ZIP code or by `41.2,-74.5`. Up to 10 |
| ADMIN LOCATION | List the watched areas |
| ADMIN LOCATION REMOVE 2 | Stop watching area 2. A ZIP or town name works too |
| ADMIN ALERTS OFF, ADMIN ALERTS ON | Stop or start sending weather alerts to the mesh |
| ADMIN PARKNOTE 1 Gate locked | Post your own notice for park 1. Stays up 30 days |
| ADMIN PARKCLEAR 1 | Remove all staff notices from park 1 |
| ADMIN ALERTS TEST | See how one alert for all your areas would look. Sent only to you |
| ADMIN CHANNELS | Which channels get alerts, and where the BBS listens. See Channels below |
| ADMIN BLOCK Tom, ADMIN UNBLOCK Tom | Ignore someone. A node ID such as `!a1b2c3d4` works too |
| ADMIN RENAME Tom Tommy | Change a name |
| ADMIN RESETKEY Tom | Accept Tom's new key after he erased or replaced his radio |
| ADMIN REMOVE Tom | Delete an account |

Moderators can only block and unblock ordinary users, and post or clear park notices. Every change is kept in an audit log in
the database. If your own radio is erased, reset your key on the Pi:

    sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --reset-key '!yourid'

Check it is really that person before resetting a key: the next key used gets the account.

## Channels

At first, alerts go to the main channel (0) and the BBS answers only direct messages. Both can be
changed for each channel the BBS radio has.

### 1. Put the channel on the BBS radio

In the Meshtastic app, connected to a radio that has the channel, share it and copy the link.
On the Pi, with the link in single quotes:

    sudo systemctl stop meshbbs
    sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --add-channel 'LINK'
    sudo systemctl start meshbbs

This adds only the named channels in the link. It changes no other settings. The link contains
the channel's key, so treat it like a password.

### 2. Choose what the BBS does there

Send these as direct messages from an administrator's radio:

| Command | What it does |
|---|---|
| ADMIN CHANNELS | List the channels and how each is used |
| ADMIN CHANNEL 1 ALERTS ON | Send weather alerts to channel 1. OFF stops |
| ADMIN CHANNEL 1 LISTEN ON | Answer `!htux` on channel 1, for everyone there to see |
| ADMIN CHANNEL 1 LISTEN DM | Listen on channel 1, but answer by direct message |
| ADMIN CHANNEL 1 LISTEN OFF | Stop listening |
| ADMIN CHANNEL WORD !name | Change the word that calls the BBS |

Alerts can go to several channels. Each one costs another transmission.

### 3. Use it

`!htux MENU`, `!htux WEATHER`, then `!htux 2`. Every message needs the word, even a number.
`!htux` alone shows the menu.

- Channel messages do not prove who sent them, and everyone can read the answers. So REGISTER,
  PROFILE, USERS and ADMIN work only by direct message.
- The BBS gives at most 10 answers a minute on each channel, and ignores the rest.
- LISTEN DM keeps a busy channel quiet, but only reaches people whose radio has exchanged keys
  with the BBS radio. If it fails, the BBS says so on the channel.
- If channels are moved or replaced on the radio, the BBS stops using that number until you
  choose it again. `ADMIN CHANNELS` shows it as CHANGED.

## Weather

Weather comes from the US National Weather Service, so it covers the US and its territories.
Add each area from your administrator radio with `ADMIN LOCATION <ZIP>`. ZIP codes are looked
up on the Pi, so this works offline too. With one area, `WEATHER` opens it directly; with more, it
lists them by town.

`WEATHER` with any other ZIP code fetches it once, which takes a few seconds and needs internet.
The answer is reused for 15 minutes. Areas looked up this way are not watched for alerts.

To test the Pi's connection to the Weather Service without the radio:

    sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --check-weather 07462 07422

| Information | Checked every |
|---|---|
| Alerts | 5 minutes |
| Current weather | 15 minutes |
| Forecast | 1 hour |

Without internet the BBS shows the last information it has, marked with its age.

### Automatic alerts

New alerts for the watched areas are sent once to **channel 0, the main channel, where everyone
in range sees them**, unless you choose others with `ADMIN CHANNEL`. Only the title, times and a line of advice are sent; people send `ALERTS`
for the rest. `ADMIN ALERTS OFF` stops this, and `ALERTS` keeps working.

- **One message for each kind of alert, listing every area it covers.** Areas with different
  times get a line each. `ALERTS` groups them the same way.
- If another area gets the same kind of alert later, a new message marked MORE AREAS names only
  that area. Warnings are never held back to wait for others.
- After you add areas, alerts already in effect there go out together, once you have stopped
  adding for 3 minutes. Extreme alerts, and alerts for your other areas, do not wait.
- An alert the Weather Service reissues is not repeated unless it has become more severe. A
  watch that becomes a warning is sent as a new alert.
- At most 6 alerts an hour are sent, the most severe first. Extreme alerts, such as many
  tornado warnings, are never held back.
- Choose the channels with `ADMIN CHANNEL`. Change the limit in the `weather` section of
  `config.yaml`.
- Turning alerts back on sends any that are still in effect and were not sent before.

**Do not rely on this as your only warning.** An alert can arrive minutes late, or not at all if
the Pi has no internet, the radio is down, or someone is out of range. Keep a NOAA weather radio
or phone alerts as well.

## Parks

| Source | Covers |
|---|---|
| New York State Parks website | Sterling Forest, Harriman, Bear Mountain |
| NY-NJ Trail Conference trail alerts | Any listed park it mentions; the rest is under `PARKS 0` |
| Your own notes, with `ADMIN PARKNOTE` | Any park |

**New Jersey's park website blocks programs**, so the BBS cannot read official notices for
Wawayanda, High Point, Stokes or Hewitt. It says so, and shows the phone number instead.

- Sources are checked every 3 hours. New York asks programs to wait 5 minutes between pages, so
  after a first start its parks fill in one at a time over about 15 minutes.
- Every notice shows the date it was posted. Parks leave old ones up, so those over a year old
  are marked.
- Park notices are never sent to the mesh on their own.

To see it working without the radio:

    sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --check-parks

### Add a park or a feed

    sudo nano /opt/meshbbs/config/parks.yaml
    sudo systemctl restart meshbbs

The file explains each setting. Any park on parks.ny.gov can be read from its page. Other parks
can use an RSS feed, your own notes, or both.

## Behaviour to know about

- **Direct messages only, at first.** Messages on channels are ignored until you turn on
  listening, and then only those starting with `!htux` are read.
- **Emoji reactions are ignored.**
- **One packet at a time.** Each waits for its confirmation, or 45 seconds, before the next.
- **"Confirmed" means the recipient's radio acknowledged it.** Hearing another node relay it
  does not count.
- **If a packet fails, the rest of that reply is dropped.**
- **After 3 unknown messages in a row the BBS goes quiet** to that user until they send a real
  command. This stops two bots replying to each other forever.
- **Old messages are skipped.** The radio holds messages while the BBS is off; any older than
  10 minutes are not answered.
- **The log records who used which command, never what they wrote.**

## Configuration

Every option is explained in `/opt/meshbbs/config/config.yaml`.

    sudo nano /opt/meshbbs/config/config.yaml
    sudo systemctl restart meshbbs

A mistake stops the BBS with a message naming the setting; see `journalctl -u meshbbs -n 20`.

## Upgrade and recovery

| Task | How |
|---|---|
| Upgrade | Unpack the new version and run `sudo bash install.sh`. Config, database and logs are kept, and the database is backed up first |
| Undo an upgrade | `sudo bash install.sh --rollback` |
| Repair a broken install | Run `sudo bash install.sh` again |
| Reset the configuration | `sudo rm /opt/meshbbs/config/config.yaml`, then `sudo bash install.sh` |
| Back up the database | `sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --backup`. The newest 10 are kept in `/opt/meshbbs/data/backups` |
| Save your settings | Copy `/opt/meshbbs/config/config.yaml` somewhere safe |

### Restore the database

    sudo systemctl stop meshbbs
    sudo ls /opt/meshbbs/data/backups
    sudo rm -f /opt/meshbbs/data/meshbbs.db-wal /opt/meshbbs/data/meshbbs.db-shm
    sudo install -o meshbbs -g meshbbs -m 640 /opt/meshbbs/data/backups/FILE.db /opt/meshbbs/data/meshbbs.db
    sudo systemctl start meshbbs

Replace `FILE.db` with a name from the list. Anything newer than that backup is lost.

Rollback keeps the current database. It restores the previous code and package versions. It needs internet if the versions differ.

## Troubleshooting

| Log says | Try |
|---|---|
| No Meshtastic radio found on USB | Check the cable carries data, the OTG adapter, and the port. `lsusb` should list the radio |
| Several serial devices found | Set `radio.port` to a path from `ls /dev/serial/by-id/` |
| Timed out waiting for connection completion | Close anything else using the radio. On a big mesh, set `load_node_list: false` |
| failed: MAX_RETRANSMIT | The user's radio never answered; usually range |
| failed: PKI_... or NO_CHANNEL | The two radios lack each other's keys. See below |
| Ignored message ... too old | The radio's clock is wrong, or the message waited while the BBS was off |
| Nothing after a HELP | See below |

### The app says "recipient needs your key", or HELP never reaches the log

The BBS radio does not hold your radio's public key. The first message to a new node can fail
this way; wait a minute and send it again. If it keeps failing, see what the radio knows:

    sudo systemctl stop meshbbs
    sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --radio-check

Your radio should be listed with a key. If it isn't, or the key is not yours, copy the public
key from your own radio's Security settings in the app, then:

    sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --add-key '!yourid' 'YOURKEY='
    sudo systemctl start meshbbs

Never enter a **private** key.

Logs: `journalctl -u meshbbs`, or `sudo less /opt/meshbbs/logs/meshbbs.log`.

## Files

| File | Purpose |
|---|---|
| `main.py` | Starts everything and handles shutdown |
| `core/config.py` | Loads and checks the configuration |
| `core/command_processor.py` | Finds and runs commands. Later phases register theirs here |
| `core/basic_commands.py` | HELP, MENU, STATUS, INFO |
| `core/message_handler.py` | Filters, rate limits, duplicate checks |
| `services/weather.py` | Local copy of the weather, and announcing alerts |
| `services/nws.py`, `services/http.py` | Talk to the National Weather Service |
| `core/channels.py`, `admin/channel_commands.py` | Which channels get alerts, and where the BBS listens |
| `core/lookups.py` | Runs slow internet lookups without holding up other users |
| `services/weather_commands.py` | WEATHER, FORECAST, ALERTS and their ADMIN commands |
| `services/locations.py`, `services/zipcodes.csv.gz` | ZIP code lookup |
| `services/parks.py` | Local copy of park notices, and when to fetch them |
| `services/park_sources.py` | Reads parks.yaml, New York park pages and RSS feeds |
| `services/park_commands.py` | PARKS, PARKNEWS, PARKSEARCH and their ADMIN commands |
| `services/sun.py` | Sunrise and sunset |
| `scheduler/scheduler.py` | Runs the background updates |
| `core/settings.py` | Settings changed by ADMIN commands |
| `core/user_manager.py` | Accounts, and checking who sent a message |
| `core/permissions.py` | Roles |
| `core/user_commands.py` | REGISTER, PROFILE, USERS |
| `admin/admin_commands.py` | ADMIN |
| `database/` | SQLite storage, its layout, and backups |
| `core/response_manager.py` | Splits replies into packets; MORE |
| `radio/meshtastic_interface.py` | Talks to the Meshtastic library |
| `radio/fast_serial.py` | Reads USB fast enough for a Pi Zero, so messages are not lost |
| `radio/radio_check.py` | `--radio-check`, `--add-key` and `--add-channel` |
| `radio/connection_manager.py` | Connects and reconnects |
| `radio/message_queue.py` | Paced sending and delivery tracking |
| `deploy/meshbbs.service` | systemd service |
| `install.sh` | Install, upgrade, rollback |
| `tests/` | Automated tests and a simulated radio |

## Running the tests

On a computer rather than the Pi, for speed (Linux):

    python3 -m venv venv
    venv/bin/pip install -r requirements.txt -r requirements-dev.txt
    venv/bin/pip install --no-deps -r requirements-meshtastic.txt
    venv/bin/python -m pytest
