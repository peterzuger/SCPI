#!/usr/bin/env python
import fcntl
import os
import struct

from .util import Device

# ioctls of the Linux usbtmc driver (include/uapi/linux/usb/tmc.h)
_USBTMC_IOCTL_CLEAR = 0x5B02
_USBTMC_IOCTL_ABORT_BULK_IN = 0x5B04
_USBTMC_IOCTL_CLEAR_OUT_HALT = 0x5B06
_USBTMC_IOCTL_CLEAR_IN_HALT = 0x5B07
_USBTMC_IOCTL_SET_TIMEOUT = 0x40045B0A
_USBTMC_MIN_TIMEOUT = 0.1
_USBTMC_DEFAULT_TIMEOUT = 5.0


class usbtmcDevice(Device):
    """USB Test & Measurement Class device using the Linux usbtmc driver.

    The kernel driver always applies a timeout to transfers; `timeout=None`
    keeps the driver default (5 s). After a read timeout the pending transfer
    is aborted and the instrument cleared, so a late response can't end up
    as the answer to the next query. Opening the device clears it as well,
    which aborts a running measurement.
    """

    READ_SIZE = 4096

    def __init__(self, port, name=None, end=b"\n", timeout=None):
        super().__init__(name or port, end)

        self.port = port
        self._timeout = _USBTMC_DEFAULT_TIMEOUT if timeout is None else timeout
        self._fd = None
        self._buffer = bytearray()
        self._pending = bytearray()

        self.open()

    def open(self):
        if self._fd is None:
            self._fd = os.open(self.port, os.O_RDWR)
            self._buffer.clear()
            self._pending.clear()
            self._set_timeout(self._timeout)
            # discard data the instrument sent after a previous connection
            # died, it would desync the first query after a reconnect
            self.clear()

    def _set_timeout(self, timeout):
        super()._set_timeout(timeout)
        if self._fd is not None:
            ms = struct.pack("I", int(max(timeout, _USBTMC_MIN_TIMEOUT) * 1000))
            fcntl.ioctl(self._fd, _USBTMC_IOCTL_SET_TIMEOUT, ms)

    def close(self):
        if self._fd is not None:
            try:
                self._flush()
            finally:
                os.close(self._fd)
            self._fd = None

    def _ioctl(self, request):
        try:
            fcntl.ioctl(self._fd, request)
        except OSError as e:
            self._debug("ioctl 0x%x failed: %s", request, e)

    def clear(self):
        """Abort pending transfers and send a device clear to the instrument.

        Like an IEEE-488 device clear this aborts a running measurement and
        empties the instrument's input and output buffers.
        """
        self._debug("device clear")
        self._buffer.clear()
        self._pending.clear()
        self._ioctl(_USBTMC_IOCTL_ABORT_BULK_IN)
        self._ioctl(_USBTMC_IOCTL_CLEAR)

    def _fill(self):
        self._flush()
        try:
            data = os.read(self._fd, self.READ_SIZE)
        except TimeoutError:
            self.clear()
            raise
        except BrokenPipeError:
            self._ioctl(_USBTMC_IOCTL_CLEAR_IN_HALT)
            self.clear()
            raise
        if not data:
            self.clear()
            raise TimeoutError("read returned 0 bytes")
        self._buffer.extend(data)

    def _read(self, n=1):
        if not self._buffer:
            self._fill()
        data = bytes(self._buffer[:n])
        del self._buffer[:n]
        return data

    def _readline(self):
        while (idx := self._buffer.find(b"\n")) < 0:
            self._fill()
        line = bytes(self._buffer[:idx])
        del self._buffer[: idx + 1]
        return line.strip()

    def _flush(self):
        if not self._pending:
            return
        data = bytes(self._pending)
        self._pending.clear()
        try:
            os.write(self._fd, data)
        except BrokenPipeError:
            # a halted bulk-out endpoint (e.g. left by an earlier session)
            # rejects every write until it is cleared
            self._debug("bulk-out endpoint halted, clearing")
            self._ioctl(_USBTMC_IOCTL_CLEAR_OUT_HALT)
            os.write(self._fd, data)

    def _write(self, buf):
        # every write() is a USBTMC message ending with EOM, so collect the
        # parts of a command and send them as one message
        self._pending.extend(buf)
        if self._pending.endswith(self.end):
            self._flush()
        return len(buf)
