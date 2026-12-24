#!/usr/bin/env python
import logging
import time
from enum import IntFlag
from typing import Optional

from .device import Device, SerialDevice, make_device

logger = logging.getLogger(__name__)


class SCPI:
    """Base class for SCPI instruments.

    Implements the IEEE-488.2 common commands that almost all devices support,
    plus raw command access for anything not covered by a driver method.
    """

    # names of methods the instrument model does not support
    UNSUPPORTED: frozenset[str] = frozenset()
    # s to wait at least for the result of the self test
    TEST_TIMEOUT = 30.0

    def __init__(self, device: Device, **kwargs):
        self.device = make_device(device, **kwargs)

    def _log(self, level, msg, *args):
        logger.log(level, "%s %s", self.device.name, msg % args)

    def _debug(self, msg, *args):
        self._log(logging.DEBUG, msg, *args)

    def _info(self, msg, *args):
        self._log(logging.INFO, msg, *args)

    def _write(self, command: str | bytes):
        """Send a command, drivers can override it to e.g. add delays."""
        self.device.write(command)

    def synchronize(self):
        """Discard late responses after a communication error.

        Some instruments only send an overdue response when they receive the next
        command, so send a query and discard everything that comes back. Does nothing
        for sockets and USB-TMC, reopening these already discards old responses.
        """
        if not isinstance(self.device, SerialDevice):
            return
        self._info("synchronize")
        self._write(b"*IDN?")
        self.device.drain()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.device.close()

    # helper methods
    @staticmethod
    def _bool_state(state: bool):
        return "ON" if state else "OFF"

    # raw access
    def scpi_write(self, command: str):
        """Send a raw SCPI command without reading a response."""
        self._info("raw write: %s", command)
        self._write(command)

    def scpi_query(self, command: str) -> str:
        """Send a raw SCPI query and return the response line."""
        self._write(command)
        response = self.device.readline()
        self._info("raw query: %s -> %s", command, response)
        return response

    def scpi_query_binary(self, command: str) -> bytes:
        """Send a raw SCPI query and return the IEEE-488.2 binary block response."""
        self._write(command)
        data = self.device.read_binary_block()
        self._info("raw binary query: %s -> %d bytes", command, len(data))
        return data

    # IEEE-488.2 common commands and queries
    def identification(self) -> str:
        """Query the identification string (manufacturer, model, serial, firmware)."""
        self._write(b"*IDN?")
        identification = self.device.readline()
        self._info("identification code: %s", identification)
        return identification

    def reset(self):
        """Reset the instrument to its factory default state (*RST)."""
        self._info("reset")
        # ensure previous commands are ignored with the initial newline
        self._write(b"\n*RST")

    def test(self):
        """Run the instrument self test. Returns True if it passed."""
        self._info("self test")
        with self.device.minimum_timeout(self.TEST_TIMEOUT):
            self._write(b"*TST?")
            return not self.device.read_bool()

    def operation_complete(self, timeout: float = 10.0):
        """Wait until all pending operations have completed (*OPC?).

        Returns True, or raises TimeoutError after `timeout` seconds.
        """
        self._info("operation complete?")
        self._write(b"*OPC?")

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                ret = self.device.readline()
            except TimeoutError:
                continue
            if "1" in ret:
                return True
        raise TimeoutError(f"operation not complete after {timeout}s")

    def wait(self):
        """Make the instrument finish pending commands before executing new ones (*WAI)."""
        self._info("wait")
        self._write(b"*WAI")

    def clear(self):
        """Clear the status registers and the error queue (*CLS)."""
        self._info("clear")
        self._write(b"*CLS")

    class EventStatusRegister(IntFlag):
        OperationComplete = 1
        TriggerQuery = 2
        QueryError = 4
        DeviceDependentError = 8
        ExecutionError = 16
        CommandError = 32
        UserRequest = 64
        PowerON = 128

    def event_status_enable(self, mask: Optional[EventStatusRegister] = None):
        """Set or query the Event Status Enable register mask (*ESE).

        Queries the current mask if `mask` is None, otherwise sets it. Returns the mask.
        """
        if mask is None:
            self._write(b"*ESE?")
            mask = self.EventStatusRegister(self.device.read_int())
        else:
            self._write(f"*ESE {mask.value}")
        self._info("Event Status Register mask %s", mask.name)
        return mask

    def event_status_register(self):
        """Query and clear the Event Status Register (*ESR?)."""
        self._write(b"*ESR?")
        val = self.EventStatusRegister(self.device.read_int())
        self._info("Event Status Register: %s", val.name)
        return val

    class ServiceRequestRegister(IntFlag):
        MeasurmentSummaryBit = 1
        ErrorAvailable = 4
        QuestionableSummaryBit = 8
        MessageAvailable = 16
        EventSummaryBit = 32
        RequestService = 64
        OperationSummaryBit = 128

    def service_request_enable(self, mask: Optional[ServiceRequestRegister] = None):
        """Set or query the Service Request Enable register mask (*SRE).

        Queries the current mask if `mask` is None, otherwise sets it. Returns the mask.
        """
        if mask is None:
            self._write(b"*SRE?")
            mask = self.ServiceRequestRegister(self.device.read_int())
        else:
            self._write(f"*SRE {mask.value}")
        self._info("Service Request Register mask %s", mask.name)
        return mask

    def service_request_register(self):
        """Query the Status Byte register (*STB?)."""
        self._write(b"*STB?")
        val = self.ServiceRequestRegister(self.device.read_int())
        self._info("Service Request Register: %s", val.name)
        return val

    def trigger(self):
        """Send a bus trigger to the instrument (*TRG)."""
        self._info("trigger")
        self._write(b"*TRG")
