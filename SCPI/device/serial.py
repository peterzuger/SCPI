#!/usr/bin/env python
import logging
import time

import serial

from .util import Device


class SerialDevice(Device):
    """Serial (RS-232) device.

    With `dsrdtr` writes follow the DTR/DSR handshake used by e.g. the
    HP 34401A: data is only sent while the instrument asserts DSR. pyserial
    does not implement DSR flow control on Linux, so it is done here.
    """

    # bytes written per DSR check, smaller than the input buffer of instruments
    HANDSHAKE_CHUNK = 32
    # s to wait after a message terminator: the instrument drops DSR a few ms
    # after it received the terminator while it processes the command, and USB
    # serial adapters report the change with some latency
    HANDSHAKE_DELAY = 0.05

    def __init__(
        self, port, baudrate, name=None, end=b"\n", timeout=None, dsrdtr=False
    ):
        super().__init__(name or port, end)

        self.port = port
        self._baudrate = baudrate
        self._timeout = timeout
        self._dsrdtr = dsrdtr
        self._ser = None

        self.open()

    def open(self):
        if self._ser is None:
            self._ser = serial.Serial(self.port, self._baudrate, timeout=self._timeout)

    def _set_timeout(self, timeout):
        super()._set_timeout(timeout)
        if self._ser:
            self._ser.timeout = timeout

    def close(self):
        if self._ser:
            self._ser.close()
            self._ser = None

    def baudrate(self, baudrate):
        self._debug(f"changing baudrate from {self._ser.baudrate} to {baudrate}")
        self._ser.baudrate = baudrate

    def interrupt(self, data: bytes = b"\x03"):
        """Send `data` (default Ctrl-C) immediately, bypassing the DTR/DSR handshake.

        DTR is dropped while sending: an instrument that holds DSR low while it
        is busy only recognizes the data then.
        """
        self._debug("interrupt: %r", data)
        self._ser.dtr = False
        try:
            time.sleep(0.005)
            self._ser.write(data)
            self._ser.flush()
            time.sleep(0.005)
        finally:
            self._ser.dtr = True

    def reset_input(self):
        """Discard received data that has not been read."""
        self._ser.reset_input_buffer()

    def drain(self, quiet: float = 1.0):
        """Discard received data until nothing arrives for `quiet` seconds."""
        self._ser.timeout = quiet
        try:
            while self._ser.read(1):
                self._ser.reset_input_buffer()
        finally:
            self._ser.timeout = self._timeout

    def _read(self, n=1):
        return self._ser.read(n)

    def _readline(self):
        line = self._ser.readline()
        if self._timeout is not None and not line.endswith(b"\n"):
            raise TimeoutError(f"readline timed out after {self._timeout}s")
        return line.strip()

    def _wait_dsr(self):
        deadline = None if self._timeout is None else time.monotonic() + self._timeout
        while not self._ser.dsr:
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError(f"DSR not asserted after {self._timeout}s")
            time.sleep(0.001)

    def _write(self, buf):
        if not self._dsrdtr:
            return self._ser.write(buf)

        for i in range(0, len(buf), self.HANDSHAKE_CHUNK):
            chunk = buf[i : i + self.HANDSHAKE_CHUNK]
            self._wait_dsr()
            self._ser.write(chunk)
            self._ser.flush()
            if chunk.endswith(self.end):
                time.sleep(self.HANDSHAKE_DELAY)
        return len(buf)
