#!/usr/bin/env python
import logging
import socket

from .util import Device


class SocketDevice(Device):
    def __init__(self, host, port, name=None, end=b"\n", timeout=None):
        super().__init__(name or f"{host}:{port}", end)

        self.host = host
        self.port = port
        self._timeout = timeout
        self._sock = None
        self._file = None

        self.open()

    def open(self):
        if self._sock is None:
            self._sock = socket.create_connection(
                (self.host, self.port), timeout=self._timeout
            )
            self._file = self._sock.makefile("rb")

    def _set_timeout(self, timeout):
        super()._set_timeout(timeout)
        if self._sock:
            self._sock.settimeout(timeout)

    def close(self):
        if self._sock:
            self._file.close()
            self._file = None
            self._sock.close()
            self._sock = None

    def _read(self, n=1):
        return self._file.read(n)

    def _readline(self):
        return self._file.readline().strip()

    def _write(self, buf):
        self._sock.sendall(buf)
        return len(buf)
