"""Reads the radio's USB port fast enough for a Pi Zero.

The library reads one byte per system call. Meshtastic radios also print debug text on the
same port, in a burst each time a message arrives. A Pi Zero cannot keep up that way, the
radio's small USB buffer fills, and the radio throws data away, often the message itself.

Here one thread does nothing but empty the port in large reads, and debug text is skipped in
one step instead of byte by byte.
"""
import threading
import time

from meshtastic.serial_interface import SerialInterface

START = b"\x94"             # first byte of every packet; never appears in debug text


class FastSerialInterface(SerialInterface):
    # LIBRARY: relies on _readBytes(), _disconnected() and _rxBuf in StreamInterface.

    def __init__(self, *args, **kwargs):
        self._incoming = bytearray()        # filled by the port thread
        self._arrived = threading.Condition()
        self._port_error = None
        self._port_thread = None
        self._port_stop = False
        self._chunk, self._pos = b"", 0     # used only by the library's reader thread
        super().__init__(*args, **kwargs)

    def _empty_port(self, stream):
        try:
            while not self._port_stop:
                data = stream.read(max(1, stream.in_waiting))
                if data:
                    with self._arrived:
                        self._incoming += data
                        self._arrived.notify()
        except Exception as e:
            with self._arrived:
                self._port_error = e
                self._arrived.notify()

    def _readBytes(self, length):
        """Called by the library for one byte at a time. Empty means nothing arrived."""
        if self._port_thread is None:
            if self.stream is None:
                time.sleep(0.1)
                return None
            self._port_thread = threading.Thread(
                target=self._empty_port, args=(self.stream,), name="usb port", daemon=True)
            self._port_thread.start()
        if self._pos >= len(self._chunk):
            with self._arrived:
                if not self._incoming and self._port_error is None:
                    self._arrived.wait(0.5)
                if not self._incoming and self._port_error is not None:
                    raise self._port_error
                self._chunk, self._pos = bytes(self._incoming), 0
                self._incoming.clear()
        if not self._rxBuf:                 # between packets: jump to the next one
            start = self._chunk.find(START, self._pos)
            self._pos = len(self._chunk) if start < 0 else start
        data = self._chunk[self._pos:self._pos + length]
        self._pos += len(data)
        return data

    def _disconnected(self):
        # Stop using the port before the library closes it.
        self._port_stop = True
        if self._port_thread is not None:
            self._port_thread.join(2)
        super()._disconnected()
