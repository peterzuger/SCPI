#!/usr/bin/env python
import logging

import serial

from .util import Device


class SerialDevice(Device):
    def __init__(self, port, baudrate, name=None, end=b"\n", timeout=None):
        super().__init__(name or port, end)

        self.port = port
        self._baudrate = baudrate
        self._timeout = timeout
        self._ser = None

        self.open()

    def open(self):
        if self._ser is None:
            self._ser = serial.Serial(self.port, self._baudrate, timeout=self._timeout)

    def close(self):
        if self._ser:
            self._ser.close()
            self._ser = None

    def baudrate(self, baudrate):
        self._debug(f"changing baudrate from {self._ser.baudrate} to {baudrate}")
        self._ser.baudrate = baudrate

    def _read(self, n=1):
        return self._ser.read(n)

    def _readline(self):
        line = self._ser.readline()
        if self._timeout is not None and not line.endswith(b"\n"):
            raise TimeoutError(f"readline timed out after {self._timeout}s")
        return line.strip()

    def _write(self, buf):
        return self._ser.write(buf)
