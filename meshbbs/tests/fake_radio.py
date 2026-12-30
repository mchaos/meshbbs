"""A simulated Meshtastic radio on a virtual serial port.

It speaks the real wire protocol (0x94 0xC3, length, protobuf), so tests run the genuine
Meshtastic library. It cannot show anything about radio range, timing, or real firmware.
"""
import os
import pty
import select
import threading
import time
import tty

from meshtastic.protobuf import admin_pb2, mesh_pb2, portnums_pb2

BBS_NODE = 0x11111111
USER_NODE = 0x22222222


class FakeRadio:
    def __init__(self, ack="recipient", queue_free=16):
        self.ack = ack                  # "recipient", "relay", "nak", or None
        self.queue_free = queue_free
        self.keys = {BBS_NODE: b"B" * 32}
        self.channels = {0: ("", b"\x01", 1)}     # number: (name, key, role)
        self.lora_changes = 0
        self.sent = []                  # packets the BBS transmitted
        self._next_id = 1000
        self._master, slave = pty.openpty()
        tty.setraw(slave)
        self._slave = slave
        self.port = os.ttyname(slave)
        self._open = True
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def unplug(self):
        self._open = False
        self._reader.join()     # a pending read would keep the port alive
        os.close(self._slave)
        os.close(self._master)

    def _to_host(self, message):
        body = message.SerializeToString()
        os.write(self._master, bytes([0x94, 0xC3, len(body) >> 8, len(body) & 255]) + body)

    def usb_write(self, data, patience=0.02):
        """Like the radio's USB: wait briefly for room, then throw the data away."""
        os.set_blocking(self._master, False)
        dropped = 0
        try:
            while data:
                if not select.select([], [self._master], [], patience)[1]:
                    dropped = len(data)
                    break
                try:
                    data = data[os.write(self._master, data[:256]):]
                except BlockingIOError:
                    time.sleep(patience)
                    dropped = len(data)
                    break
        finally:
            os.set_blocking(self._master, True)
        return dropped

    def message_with_debug_text(self, text, lines):
        """Debug text, then the message, as real firmware sends them. Returns bytes lost."""
        log = (b"\x1b[34mDEBUG \x1b[0m| 03:14:31 2881 [Router] handleReceived(REMOTE) "
               b"(id=0x533a5ee2 fr=0x22222222 to=0x11111111, transport = 1, WantAck=1)\r\n")
        lost = sum(self.usb_write(log) for _ in range(lines))
        real, frames = self._to_host, []
        self._to_host = frames.append
        self.user_sends(text)
        self._to_host = real
        body = frames[0].SerializeToString()
        return lost + self.usb_write(
            bytes([0x94, 0xC3, len(body) >> 8, len(body) & 255]) + body)

    def _read(self):
        buffer = b""
        while self._open:
            if not select.select([self._master], [], [], 0.1)[0]:
                continue
            try:
                buffer += os.read(self._master, 1024)
            except OSError:
                return
            while True:
                start = buffer.find(b"\x94\xc3")
                if start < 0 or len(buffer) < start + 4:
                    break
                size = int.from_bytes(buffer[start + 2:start + 4], "big")
                if len(buffer) < start + 4 + size:
                    break
                message = mesh_pb2.ToRadio.FromString(buffer[start + 4:start + 4 + size])
                buffer = buffer[start + 4 + size:]
                self._from_host(message)

    def _from_host(self, m):
        kind = m.WhichOneof("payload_variant")
        if kind == "want_config_id":
            r = mesh_pb2.FromRadio()
            r.my_info.my_node_num = BBS_NODE
            self._to_host(r)
            for number, name in ((BBS_NODE, "BBS"), (USER_NODE, "User")):
                r = mesh_pb2.FromRadio()
                r.node_info.num = number
                r.node_info.user.id = f"!{number:08x}"
                r.node_info.user.long_name = name
                r.node_info.user.public_key = self.keys.get(number, b"")
                self._to_host(r)
            r = mesh_pb2.FromRadio()
            r.config.lora.hop_limit, r.config.lora.use_preset = 3, True
            self._to_host(r)
            for number, (name, key, role) in self.channels.items():
                r = mesh_pb2.FromRadio()
                r.channel.index, r.channel.role = number, role
                r.channel.settings.name, r.channel.settings.psk = name, key
                self._to_host(r)
            self._queue_status(0)
            r = mesh_pb2.FromRadio()
            r.config_complete_id = m.want_config_id
            self._to_host(r)
        elif kind == "packet":
            if m.packet.decoded.portnum == portnums_pb2.ADMIN_APP:
                admin = admin_pb2.AdminMessage.FromString(m.packet.decoded.payload)
                if admin.HasField("add_contact"):
                    self.keys[admin.add_contact.node_num] = admin.add_contact.user.public_key
                if admin.HasField("set_channel"):
                    c = admin.set_channel
                    self.channels[c.index] = (c.settings.name, c.settings.psk, c.role)
                self.lora_changes += admin.HasField("set_config")
                self._queue_status(m.packet.id)
                return
            self.sent.append(m.packet)
            self._queue_status(m.packet.id)
            if self.ack == "recipient":
                self._routing(m.packet.to, m.packet.id, "NONE")
            elif self.ack == "relay":
                self._routing(BBS_NODE, m.packet.id, "NONE")
            elif self.ack == "nak":
                self._routing(BBS_NODE, m.packet.id, "MAX_RETRANSMIT")

    def _queue_status(self, packet_id):
        r = mesh_pb2.FromRadio()
        r.queueStatus.free, r.queueStatus.maxlen = self.queue_free, 16
        r.queueStatus.mesh_packet_id = packet_id
        self._to_host(r)

    def _packet(self, sender, to, port, payload):
        self._next_id += 1
        r = mesh_pb2.FromRadio()
        setattr(r.packet, "from", sender)
        r.packet.to, r.packet.id = to, self._next_id
        r.packet.decoded.portnum, r.packet.decoded.payload = port, payload
        return r

    def _routing(self, sender, request_id, error):
        body = mesh_pb2.Routing()
        body.error_reason = mesh_pb2.Routing.Error.Value(error)
        r = self._packet(sender, BBS_NODE, portnums_pb2.ROUTING_APP, body.SerializeToString())
        r.packet.decoded.request_id = request_id
        self._to_host(r)

    def user_sends(self, text, to=BBS_NODE, sender=USER_NODE, emoji=0, age=0, key=b"U" * 32,
                   channel=0):
        payload = text if isinstance(text, bytes) else text.encode()
        r = self._packet(sender, to, portnums_pb2.TEXT_MESSAGE_APP, payload)
        r.packet.decoded.emoji = emoji
        r.packet.channel = channel
        if key and to != 0xFFFFFFFF:         # real firmware marks messages it decrypted with the sender's key
            r.packet.pki_encrypted, r.packet.public_key = True, key
        r.packet.rx_time = int(time.time() - age)
        self._to_host(r)

    def replies(self, count, timeout=10):
        """Wait until the BBS has sent `count` packets in total; return their text."""
        deadline = time.time() + timeout
        while len(self.sent) < count and time.time() < deadline:
            time.sleep(0.02)
        return [p.decoded.payload.decode() for p in self.sent]
