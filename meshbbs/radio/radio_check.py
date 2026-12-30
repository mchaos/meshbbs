"""Shows what the BBS radio knows and hears, and loads a user's key into it.

Used by hand when messages do not get through. The BBS must be stopped first, because only
one program can use the radio.
"""
import base64
import binascii
import time

from meshtastic.protobuf import admin_pb2, apponly_pb2, channel_pb2, config_pb2
from pubsub import pub

from radio.meshtastic_interface import MeshtasticRadio, RadioError

BROADCAST = 0xFFFFFFFF


def parse_node_id(text):
    try:
        number = int(text.strip().lstrip("!"), 16)
    except ValueError:
        number = 0
    if not 0 < number < BROADCAST:
        raise RadioError(f"'{text}' is not a node ID. It should look like !a1b2c3d4.")
    return number


def parse_key(text):
    try:
        key = base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != 32:
        raise RadioError("That is not a public key. It should be 44 characters ending in =.")
    return key


def ago(timestamp):
    if not timestamp:
        return "never / unknown"
    seconds = int(time.time() - timestamp)
    if seconds < 0:
        return "in the future (a clock is wrong)"
    if seconds < 120:
        return f"{seconds}s ago"
    return f"{seconds // 60} min ago" if seconds < 7200 else f"{seconds // 3600} h ago"


def key_of(iface, node):
    return ((iface.nodesByNum or {}).get(node, {}).get("user") or {}).get("publicKey", "")


def show_report(iface):
    mine = iface.myInfo.my_node_num
    user = iface.nodesByNum.get(mine, {}).get("user", {})
    lora = iface.localNode.localConfig.lora
    names = config_pb2.Config.LoRaConfig
    metadata = getattr(iface, "metadata", None)
    print(f"\nTHIS RADIO   !{mine:08x}  {user.get('longName', '(no name)')}")
    print(f"  Firmware   {metadata.firmware_version if metadata else 'unknown'}")
    print(f"  Region     {names.RegionCode.Name(lora.region)}")
    preset = names.ModemPreset.Name(lora.modem_preset) if lora.use_preset else "custom"
    print(f"  Preset     {preset}, slot {lora.channel_num}")
    print(f"  Public key {user.get('publicKey') or 'NONE - direct messages cannot work'}")
    for channel in iface.localNode.channels or []:
        if channel.role:
            kind = {b"\x01": "default key", b"": "no key"}.get(channel.settings.psk, "private key")
            name = channel.settings.name or "(default name)"
            print(f"  Channel {channel.index}  {name}, {kind}")

    others = [n for n in iface.nodesByNum.values() if n.get("num") != mine]
    others.sort(key=lambda n: n.get("lastHeard") or 0, reverse=True)
    print(f"\nNODES IT KNOWS ({len(others)}), newest first")
    for n in others[:40]:
        user = n.get("user") or {}
        key = f"key {user['publicKey'][:8]}..." if user.get("publicKey") else "NO KEY         "
        print(f"  !{n['num']:08x}  {key}  heard {ago(n.get('lastHeard')):<18} "
              f"{user.get('longName', '(no name yet)')}")
    if not others:
        print("  None. This radio has not heard anyone.")


def describe(packet, iface):
    """One line about a packet. Never includes message text."""
    mine, sender, to = iface.myInfo.my_node_num, packet.get("from", 0), packet.get("to", 0)
    target = {mine: "ME", BROADCAST: "everyone"}.get(to, f"!{to:08x}")
    data = packet.get("decoded")
    if data:
        what = data.get("portnum", "?")
        error = (data.get("routing") or {}).get("errorReason")
        if error:
            what += f" {error}"
        if what == "TEXT_MESSAGE_APP" and to == mine:
            what = "DIRECT TEXT MESSAGE, decrypted OK"
    else:
        what = "ENCRYPTED, this radio cannot read it"
    return f"  {time.strftime('%H:%M:%S')}  !{sender:08x} -> {target}  {what}"


def listen(iface, seconds):
    def heard(packet, interface):
        print(describe(packet, interface), flush=True)

    pub.subscribe(heard, "meshtastic.receive")
    print(f"\nLISTENING for {seconds} seconds. Send HELP to this node now. Ctrl-C stops.",
          flush=True)
    try:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and iface.isConnected.is_set():
            time.sleep(0.2)
        if not iface.isConnected.is_set():
            print("  THE RADIO DISCONNECTED OR RESTARTED")
    except KeyboardInterrupt:
        pass
    finally:
        pub.unsubscribe(heard, "meshtastic.receive")


def connect(radio_config):
    radio = MeshtasticRadio(radio_config, lambda message: None, lambda: None)
    for attempt in (1, 2):
        try:
            print("Connecting to the radio (up to a minute)...", flush=True)
            radio.open()
            return radio
        except RadioError as e:
            if attempt == 2:
                raise RadioError(f"{e}\nIf the BBS is running, stop it first: "
                                 "sudo systemctl stop meshbbs") from None
            print(f"{e} Trying once more.")
            time.sleep(2)


def run_check(radio_config, seconds):
    radio = connect(radio_config)
    try:
        show_report(radio.library)
        listen(radio.library, seconds)
    finally:
        radio.close()


def add_key(radio_config, node_text, key_text):
    """Store a user's public key in the BBS radio, then read it back."""
    node, key = parse_node_id(node_text), parse_key(key_text)
    radio = connect(radio_config)
    try:
        iface = radio.library
        if node == iface.myInfo.my_node_num:
            raise RadioError("That is the BBS radio's own ID. Use the ID of YOUR radio.")
        known = (iface.nodesByNum.get(node) or {}).get("user") or {}
        old = key_of(iface, node)
        if old:
            same = base64.b64decode(old) == key
            print(f"The radio already has {'this same' if same else 'a DIFFERENT'} key for it.")
        message = admin_pb2.AdminMessage()
        contact = message.add_contact
        contact.node_num = node
        contact.user.id = f"!{node:08x}"
        contact.user.long_name = known.get("longName", f"Node {node & 0xFFFF:04x}")
        contact.user.short_name = known.get("shortName", f"{node & 0xFFFF:04x}")
        contact.user.public_key = key
        # LIBRARY: addContactURL() does the same, but only from a contact link.
        iface.localNode.ensureSessionKey()
        time.sleep(1)
        iface.localNode._sendAdmin(message)
        time.sleep(3)
    finally:
        radio.close()
    time.sleep(2)
    print("Reading it back...")
    radio = connect(radio_config)
    try:
        stored = key_of(radio.library, node)
    finally:
        radio.close()
    if not stored or base64.b64decode(stored) != key:
        raise RadioError("The radio did not keep the key. Its firmware may be too old.")
    print(f"Done. The BBS radio now has the key for !{node:08x}.")


def parse_channel_link(link):
    """The named channels in a Meshtastic share link, and its LoRa settings (or None)."""
    code = link.strip().rpartition("#")[2] if "#" in link else ""
    shared = apponly_pb2.ChannelSet()
    try:
        shared.ParseFromString(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)))
    except Exception:           # bad base64, or not a channel set
        shared.Clear()
    if not shared.settings:
        raise RadioError("That isn't a channel link. Share the channel from the Meshtastic app; "
                         "the link has a # in it. Put it in single quotes.")
    named = [s for s in shared.settings if s.name]
    if not named:
        raise RadioError("That link only has the default channel, which every radio has already.")
    return named, shared.lora_config if shared.HasField("lora_config") else None


def add_channel(radio_config, link):
    """Add the link's named channels to free places on the radio. Changes nothing else.

    LIBRARY: Node.setURL(addOnly=True) also overwrites the LoRa settings, even with blanks.
    """
    wanted, lora = parse_channel_link(link)
    radio = connect(radio_config)
    try:
        node = radio.library.localNode
        mine = node.localConfig.lora
        if lora and lora.use_preset and mine.use_preset and lora.modem_preset != mine.modem_preset:
            print("NOTE: the link comes from a radio with a different preset. Radios only hear "
                  "each other on the same preset. This radio's was not changed.")
        added = []
        for settings in wanted:
            if any(c.role and c.settings.name == settings.name for c in node.channels):
                print(f"The radio already has a channel called {settings.name}. Left as it is.")
                continue
            place = next((c for c in node.channels if not c.role), None)
            if place is None:
                raise RadioError("The radio's 8 channel places are all in use.")
            place.settings.CopyFrom(settings)
            place.role = channel_pb2.Channel.Role.SECONDARY
            node.writeChannel(place.index)
            added.append((place.index, settings.name))
            time.sleep(1)
        time.sleep(2)
    finally:
        radio.close()
    if not added:
        return
    time.sleep(2)
    print("Reading it back...")
    radio = connect(radio_config)
    try:
        now = radio.channels or {}
    finally:
        radio.close()
    for number, name in added:
        if now.get(number, {}).get("name") != name:
            raise RadioError(f"The radio did not keep channel {name}.")
        print(f"Added channel {number}: {name}")
    print("Start the BBS again, then send it ADMIN CHANNELS.")
