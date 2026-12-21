#!/usr/bin/env python
from .util import Device


class LoopbackDevice(Device):
    """In-memory device for testing without hardware.

    Every message terminated with `end` is recorded in `written`. If a message
    matches a key in `responses`, the mapped value is queued as the response.
    Responses can also be queued directly with `queue()`. Reading from an
    empty response buffer raises `TimeoutError`, like a real device with a
    timeout would.
    """

    def __init__(self, responses=None, name="loopback", end=b"\n"):
        super().__init__(name, end)

        self.responses = dict(responses or {})
        self.written = []
        self.raw = bytearray()
        self._pending = bytearray()
        self._rx = bytearray()

    def queue(self, data: bytes | str):
        if isinstance(data, str):
            data = data.encode("utf-8")
        self._rx.extend(data)

    def _respond(self, message: str):
        response = self.responses.get(message)
        if response is None:
            return
        if isinstance(response, str):
            response = response.encode("utf-8")
        self.queue(response if response.endswith(b"\n") else response + b"\n")

    def _write(self, buf):
        self.raw.extend(buf)
        self._pending.extend(buf)
        while (idx := self._pending.find(self.end)) >= 0:
            message = self._pending[:idx].decode("utf-8", errors="replace")
            del self._pending[: idx + len(self.end)]
            if message:
                self.written.append(message)
                self._respond(message)
        return len(buf)

    def _read(self, n=1):
        data = bytes(self._rx[:n])
        del self._rx[:n]
        return data

    def _readline(self):
        idx = self._rx.find(b"\n")
        if idx < 0:
            raise TimeoutError("no response queued")
        line = bytes(self._rx[:idx])
        del self._rx[: idx + 1]
        return line.strip()
