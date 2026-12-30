# MeshBBS

A bulletin board for [Meshtastic](https://meshtastic.org) that runs on a Raspberry Pi. People
send it a message such as `WEATHER` from their radio, and it answers over the mesh. They need no
internet or cell service.

```
You:  WEATHER 07462
BBS:  current weather for Vernon, NJ

You:  !htux MENU          (on a channel)
BBS:  the main menu
```

**Features**

- Current weather, 2-day and 7-day forecasts for up to 10 towns, plus any US ZIP code on request
- Automatic National Weather Service alerts, combined into one message for all your towns
- Park notices from New York State Parks and the NY-NJ Trail Conference, plus your own
- User accounts tied to each radio's encryption key, so there are no passwords
- Works by direct message, and on the channels you choose
- Managed over the radio by administrators and moderators
- Keeps running without internet, showing the last information it has and its age
- Starts on boot, and reconnects by itself if the radio is unplugged

**Status:** version 0.6.2, still in development. News, message boards, mail, games and a web admin
page are planned but not included yet.

**Contents:** [What you need](#what-you-need) · [Install](#install) ·
[First-time setup](#first-time-setup) · [Commands](#commands) · [Channels](#channels) ·
[Weather](#weather) · [Parks](#parks) · [Configuration](#configuration) ·
[Upgrade, backup and recovery](#upgrade-backup-and-recovery) ·
[Troubleshooting](#troubleshooting) · [Development](#development) · [License](#license)

## What you need

- A Raspberry Pi. MeshBBS is designed for the Zero W and Zero 2 W
- Raspberry Pi OS Lite with Python 3.10 or newer (32-bit for the Zero W)
- A Meshtastic radio with its region set
- A USB **data** cable (some cables only charge), and on a Pi Zero a micro-USB OTG adapter
- A second Meshtastic radio with a phone, to use the BBS from

On a Pi Zero, plug the radio into the port marked **USB**, not the one marked **PWR IN**.

## Install

The Pi needs internet for this step. Replace `YOUR-NAME` with the GitHub account this page is on:

```
sudo apt update && sudo apt install -y git
git clone https://github.com/YOUR-NAME/meshbbs.git
cd meshbbs
sudo bash install.sh
```

Installing can take several minutes on a Pi Zero W. Then watch it connect:

```
journalctl -u meshbbs -f
```

You should see `Radio connected as !xxxxxxxx`. Press **Ctrl+C** to stop watching. The BBS keeps
running, and starts whenever the Pi boots.

<details>
<summary>Install from a zip file instead</summary>

```
sudo apt update && sudo apt install -y unzip
unzip -o meshbbs.zip
cd meshbbs
sudo bash install.sh
```

If you used GitHub's **Download ZIP** button, the file and folder have the branch name added,
such as `meshbbs-main`.
</details>

## First-time setup

1. **Test it.** From your other radio, send the BBS radio a **direct message**: `HELP`. You should
   get a list of commands. If not, see [Troubleshooting](#troubleshooting).
2. **Make yourself administrator.** On the Pi, use your own radio's node ID, not the BBS radio's:
   ```
   sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --set-role '!a1b2c3d4' admin
   ```
3. **Register.** From your radio, send `REGISTER <name>`.
4. **Add your towns.** Send `ADMIN LOCATION 07462` with your own ZIP code. Repeat for up to 10.
5. **Decide about alerts.** Weather alerts go to the main channel, where everyone in range sees
   them. Send `ADMIN ALERTS OFF` to stop that, or see [Channels](#channels) to move them.
6. **Name your BBS.** Edit `name` and `description` as shown in [Configuration](#configuration).

## Commands

In a direct message, send the command by itself. On a channel, start with `!htux`. Capitals don't
matter. After a numbered list, send just the number; the list stays open for 15 minutes, or until
you send another command.

On the Pi, `man meshbbs` shows all of these.

### Everyone

| Command | Short | What it does |
|---|---|---|
| `HELP` | `H`, `?` | List commands. `HELP WEATHER` explains one |
| `MENU` | `M` | Main menu |
| `STATUS` | `S` | Uptime, radio link, delivery counts |
| `INFO` | `I`, `ABOUT` | About this BBS |
| `MORE` | | Next page of a long reply |
| `WEATHER` | `W`, `WX` | List the towns. `WEATHER 2` opens the second |
| `WEATHER 10001` | | One-time weather for any US ZIP code |
| `FORECAST 2` | `F` | Next 2 days for town 2. Takes a ZIP code too |
| `FORECAST WEEK 2` | | 7 days for town 2, or a ZIP code |
| `ALERTS` | `A` | Weather alerts. `ALERTS 1` shows the full text of the first |
| `PARKS` | `K` | List parks. `PARKS 6` opens one, `PARKS 6.1` reads its first notice |
| `PARKNEWS` | `PN` | Newest notices from every park |
| `PARKSEARCH closures` | `PS` | Search the park notices |

### Accounts (direct message only)

| Command | Short | What it does |
|---|---|---|
| `REGISTER Tom` | `REG`, `JOIN` | Create an account |
| `PROFILE` | `P` | Your account. `PROFILE Tom` shows someone else's |
| `PROFILE ABOUT <text>` | | Describe yourself. Leave the text out to remove it |
| `USERS` | `U` | Who is registered |

### Moderators and administrators (direct message only)

| Command | What it does |
|---|---|
| `ADMIN` | List the staff commands you can use |
| `ADMIN BLOCK Tom`, `ADMIN UNBLOCK Tom` | Ignore someone, or undo it. A node ID works too |
| `ADMIN PARKNOTE 1 Gate locked` | Post your own notice for park 1. Stays up 30 days |
| `ADMIN PARKCLEAR 1` | Remove all staff notices from park 1 |

Moderators can block only ordinary users.

### Administrators only (direct message only)

| Command | What it does |
|---|---|
| `ADMIN USERS` | Everyone's name, node ID and role |
| `ADMIN ROLE Tom MOD` | Set a role: `USER`, `MOD` or `ADMIN` |
| `ADMIN RENAME Tom Tommy` | Change a name |
| `ADMIN RESETKEY Tom` | Accept Tom's new key after his radio was erased or replaced |
| `ADMIN REMOVE Tom` | Delete an account |
| `ADMIN LOCATION` | List the watched towns |
| `ADMIN LOCATION 07462` | Watch another town, by ZIP code or by `41.2,-74.5` |
| `ADMIN LOCATION REMOVE 2` | Stop watching town 2 |
| `ADMIN ALERTS` | Show whether alerts are sent, and where |
| `ADMIN ALERTS ON`, `ADMIN ALERTS OFF` | Start or stop sending alerts to the mesh |
| `ADMIN ALERTS TEST` | See a sample combined alert. Sent only to you |
| `ADMIN CHANNELS` | How each channel is used. See [Channels](#channels) for the rest |

An account belongs to a radio **and its encryption key**, so someone who fakes your node ID does
not get into it. Before resetting a key, check it is really that person: the next key used gets
the account. If your own radio is erased, reset your key on the Pi with `--reset-key`.

### On the Pi

Put this before each option: `sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py`

| Option | What it does |
|---|---|
| `--console` | Try commands without a radio. Nothing is saved |
| `--check-config` | Check the settings files |
| `--check-weather 07462` | Test the live weather |
| `--check-parks` | Test the live park sources |
| `--set-role '!id' admin` | Set a role: `admin`, `moderator`, `user` or `blocked` |
| `--reset-key '!id'` | Accept a radio's new key |
| `--backup` | Back up the database |
| `--radio-check` | Show what the radio knows and hears |
| `--add-channel 'LINK'` | Add a channel to the radio from its share link |
| `--add-key '!id' 'KEY='` | Store a user's public key in the radio |

Stop the BBS before the last three (`sudo systemctl stop meshbbs`), and start it again after.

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

If `!htux` gets no answer, stop the BBS and run `--radio-check` (see Troubleshooting), then send
`!htux MENU` on the channel. It says what happened to each message. Send from another radio: a
phone connected to the BBS radio itself cannot call the BBS.

The BBS reads the channel list when it connects to the radio. After adding or changing channels
in the app, send `ADMIN CHANNEL RELOAD` and wait a minute. Then disconnect the phone from the BBS
radio, because a connected phone can take messages meant for the BBS.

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
in range sees them**, unless you choose others with `ADMIN CHANNEL`. Only the title, times and a
line of advice are sent; people send `ALERTS` for the rest. `ADMIN ALERTS OFF` stops this, and `ALERTS` keeps working.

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
| New York State Parks website | Parks you give a `page` for. At first: Sterling Forest, Harriman, Bear Mountain |
| NY-NJ Trail Conference trail alerts | Any listed park it mentions; the rest is under `PARKS 0` |
| Your own notes, with `ADMIN PARKNOTE` | Any park |

**New Jersey's park website blocks programs**, so the BBS cannot read official notices for New
Jersey parks. It says so, and shows the park's phone number instead.

- Sources are checked every 3 hours. New York asks programs to wait 5 minutes between pages, so
  its parks fill in one at a time.
- Every notice shows the date it was posted. Those over a year old are marked.
- Park notices are never sent to the mesh on their own.

### Add or remove a park

```
sudo nano /opt/meshbbs/config/parks.yaml
```

To add one, put a block like this under `parks:`, indented with spaces like the others:

```yaml
  - name: Sterling Forest State Park
    short: Sterling Forest
    state: NY
    phone: 845-351-5907
    page: https://parks.ny.gov/visit/state-parks/sterling-forest-state-park
    keywords: [Sterling Forest]
```

| Setting | Meaning |
|---|---|
| `name` | Full name. The only one required |
| `short` | Name used in lists |
| `state` | Two letters |
| `phone` | Shown so people can check with the park |
| `page` | The park's page on parks.ny.gov. No other website works |
| `keywords` | Feed items containing one of these belong to this park. Be specific |

To remove one, delete its whole block. Its saved notices and staff notes are deleted too. Parks
are numbered in the order listed, so add new ones at the end to keep the numbers the same.

RSS feeds are listed at the bottom of the same file. Then check the file and restart:

```
sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --check-config
sudo systemctl restart meshbbs
```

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

Every setting is explained in the file itself:

```
sudo nano /opt/meshbbs/config/config.yaml
sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --check-config
sudo systemctl restart meshbbs
```

The BBS won't start with a mistake in this file. `--check-config` names the setting to fix.

## Upgrade, backup and recovery

| Task | How |
|---|---|
| Upgrade | In the `meshbbs` folder: `git pull`, then `sudo bash install.sh`. From a zip: unpack it and run the same script |
| Undo an upgrade | `sudo bash install.sh --rollback` |
| Repair a broken install | Run `sudo bash install.sh` again |
| Reset the configuration | `sudo rm /opt/meshbbs/config/config.yaml`, then `sudo bash install.sh` |
| Back up the database | `sudo -u meshbbs /opt/meshbbs/venv/bin/python /opt/meshbbs/main.py --backup`. The newest 10 are kept in `/opt/meshbbs/data/backups` |

Upgrades keep your settings, database and logs, and back up the database first. Rollback restores
the earlier program but keeps the current database. It needs internet if package versions differ.

### Move to another Pi, or keep a full backup

On the old Pi:

```
sudo systemctl stop meshbbs
sudo tar czf ~/meshbbs-mydata.tar.gz -C /opt/meshbbs config data
sudo systemctl start meshbbs
```

Leave out the last line if you are moving. **Keep this file private:** it holds your users' node
IDs and your settings.

On the new Pi, [install](#install) MeshBBS, copy the file to your home folder, then:

```
sudo systemctl stop meshbbs
sudo rm -f /opt/meshbbs/data/meshbbs.db*
sudo tar xzf ~/meshbbs-mydata.tar.gz -C /opt/meshbbs
sudo chown -R meshbbs:meshbbs /opt/meshbbs/data
sudo chown -R root:meshbbs /opt/meshbbs/config
sudo systemctl start meshbbs
```

### Restore a database backup

```
sudo systemctl stop meshbbs
sudo ls /opt/meshbbs/data/backups
sudo rm -f /opt/meshbbs/data/meshbbs.db-wal /opt/meshbbs/data/meshbbs.db-shm
sudo install -o meshbbs -g meshbbs -m 640 /opt/meshbbs/data/backups/FILE.db /opt/meshbbs/data/meshbbs.db
sudo systemctl start meshbbs
```

Replace `FILE.db` with a name from the list. Anything newer than that backup is lost.

### Uninstall

**This deletes the BBS, its settings and all its data:**

```
sudo systemctl disable --now meshbbs
sudo rm -rf /opt/meshbbs /etc/systemd/system/meshbbs.service /usr/local/share/man/man1/meshbbs.1
sudo userdel meshbbs
sudo systemctl daemon-reload
```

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

## Development

Run the tests on a Linux computer rather than the Pi, for speed. They use a simulated radio:

```
python3 -m venv venv
venv/bin/pip install -r requirements.txt -r requirements-dev.txt
venv/bin/pip install --no-deps -r requirements-meshtastic.txt
venv/bin/python -m pytest
```

<details>
<summary>What each file does</summary>

| File | Purpose |
|---|---|
| `main.py` | Starts everything and handles shutdown |
| `core/config.py` | Loads and checks the configuration |
| `core/command_processor.py` | Finds and runs commands. |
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
| `deploy/meshbbs.1` | Manual page, for `man meshbbs` |

</details>

## License

No license has been chosen for MeshBBS yet.

It uses the [Meshtastic Python library](https://github.com/meshtastic/python), which is licensed
under GPL-3.0. The ZIP code table comes from the
[zipcodes](https://github.com/seanpianka/zipcodes) package, under the MIT license in
`services/zipcodes.LICENSE.txt`. Weather comes from the US National Weather Service.

MeshBBS is an independent project, not made or endorsed by Meshtastic or the National Weather
Service.
