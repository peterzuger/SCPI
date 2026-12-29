#!/usr/bin/env python
import logging
import time
from enum import IntFlag
from typing import Optional

from .device import Device, SerialDevice, make_device
from .device.util import Missing

logger = logging.getLogger(__name__)


class SCPI:
    """Base class for SCPI instruments.

    Implements the IEEE-488.2 common commands that almost all devices support,
    plus raw command access for anything not covered by a driver method.

    Set/query methods query the setting if its value argument is None, otherwise
    set it, and return the queried or passed value. Type hints give the expected types.
    """

    # names of methods the instrument model does not support
    UNSUPPORTED: frozenset[str] = frozenset()
    # descriptions for instruments that only answer SYST:ERR? with the code
    ERRORS = {
        -100: "Command error (unknown command)",
        -101: "Invalid character",
        -102: "Syntax error",
        -103: "Invalid separator",
        -104: "Data type error",
        -105: "GET not allowed",
        -108: "Parameter not allowed",
        -109: "Missing parameter",
        -112: "Program mnemonic too long",
        -113: "Undefined header",
        -121: "Invalid character in number",
        -123: "Numeric overflow",
        -124: "Too many digits",
        -128: "Numeric data not allowed",
        -130: "Suffix error",
        -131: "Invalid suffix",
        -138: "Suffix not allowed",
        -140: "Character data error",
        -141: "Invalid character data",
        -144: "Character data too long",
        -148: "Character data not allowed",
        -150: "String data error",
        -151: "Invalid string data",
        -158: "String data not allowed",
        -160: "Block data error",
        -161: "Invalid block data",
        -168: "Block data not allowed",
        -170: "Expression error",
        -171: "Invalid expression",
        -178: "Expression data not allowed",
        -200: "Execution error",
        -211: "Trigger ignored",
        -221: "Settings conflict",
        -222: "Data out of range",
        -223: "Too much data",
        -310: "System error",
        -350: "Too many errors",
        -400: "Query error",
        -410: "Query INTERRUPTED",
        -420: "Query UNTERMINATED",
        -430: "Query DEADLOCKED",
        -440: "Query UNTERMINATED after indefinite response",
    }
    # s to wait at least for the result of the self test
    TEST_TIMEOUT = 30.0

    def __init__(self, device: Device, **kwargs):
        self.device = make_device(device, **kwargs)

    def _log(self, level, msg, *args):
        # like logging, only format with arguments ("set 100%" has none)
        logger.log(level, "%s %s", self.device.name, msg % args if args else msg)

    def _debug(self, msg, *args):
        self._log(logging.DEBUG, msg, *args)

    def _info(self, msg, *args):
        self._log(logging.INFO, msg, *args)

    def _write(self, command: str | bytes, end=Missing):
        """Send a command, drivers can override it to e.g. add delays.

        All commands go through here, `end` is passed on to `Device.write`.
        """
        self.device.write(command, end=end)

    def _timeout(self, timeout: Optional[float], minimum: float = 0.0):
        """Context manager for the timeout argument of a slow method: `timeout` if it
        is given, otherwise the connection timeout raised to at least `minimum`."""
        if timeout is None:
            return self.device.minimum_timeout(minimum)
        if timeout <= 0:
            raise ValueError(f"timeout must be positive (got {timeout})")
        return self.device.use_timeout(timeout)

    def _write_binary_block(self, command: str | bytes, block: bytes):
        """Send `command` followed by `block` as an IEEE-488.2 binary block."""
        self._write(command, end=None)
        self.device.write_binary_block(block)

    def synchronize(self):
        """Discard late responses after a communication error.

        Call it after a timeout or when connecting to an instrument that may still
        be busy from an earlier connection; drivers extend it where the instrument
        needs more (e.g. a device clear) to answer the next query correctly.

        Some instruments only send an overdue response when they receive the next
        command, so send a query and discard everything that comes back. Does nothing
        for sockets and USB-TMC, reopening these already discards old responses, and
        USB-TMC clears the instrument after a read timeout.
        """
        if not isinstance(self.device, SerialDevice):
            return
        self._info("synchronize")
        self._write(b"*IDN?")
        self.device.drain()

    def local(self) -> bool:
        """Return the instrument to front panel operation, e.g. before disconnecting.

        Returns True, or False if the instrument can't be returned to local over this
        connection; then its own Local key does it. Drivers override this.
        """
        return False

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

    def _parse_error(self, response: str) -> tuple[int, str]:
        """Parse an error like '-113,"Undefined header"', "-113" or "No Error"."""
        code, _, message = response.partition(",")
        try:
            number = int(code)
        except ValueError:
            if "no error" in response.lower():
                return 0, "No error"
            raise ValueError(f"invalid error response: {response!r}") from None
        if not message:
            message = "No error" if number == 0 else self.ERRORS.get(number, "")
        return number, message.strip().strip('"')

    def system_error(self) -> tuple[int, str]:
        """Read and remove the oldest entry of the error queue (SYSTem:ERRor?).

        Returns (code, message); code 0 means no error.
        """
        error = self._parse_error(self.scpi_query("SYST:ERR?"))
        self._info("system error: %s", error)
        return error

    def system_errors(self, limit: int = 20) -> list[tuple[int, str]]:
        """Read and remove up to `limit` entries of the error queue as
        (code, message) tuples."""
        errors = []
        for _ in range(limit):
            error = self.system_error()
            if error[0] == 0:
                break
            errors.append(error)
        return errors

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

    def operation_complete(self, timeout: float = 10.0) -> bool:
        """Wait until all pending operations have completed (*OPC?).

        Returns True, or raises TimeoutError after `timeout` seconds (longer or
        shorter than the timeout of the connection).
        """
        if timeout <= 0:
            raise ValueError(f"timeout must be positive (got {timeout})")
        self._info("operation complete?")
        deadline = time.monotonic() + timeout
        # one read with the whole timeout: on USB-TMC a read timeout clears the
        # instrument, which aborts the operation that is waited for
        with self.device.use_timeout(timeout):
            try:
                self._write(b"*OPC?")
                while time.monotonic() < deadline:
                    if "1" in self.device.readline():
                        return True
            except TimeoutError:
                pass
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
        RequestControl = 2
        QueryError = 4
        DeviceDependentError = 8
        ExecutionError = 16
        CommandError = 32
        UserRequest = 64
        PowerON = 128

    def event_status_enable(
        self, mask: Optional[EventStatusRegister] = None
    ) -> EventStatusRegister:
        """Set or query the Event Status Enable register mask (*ESE).

        Enabled events set EventSummaryBit in the status byte. RequestControl (bit 1) is
        only used by bus controllers, most instruments never set it.
        """
        if mask is None:
            self._write(b"*ESE?")
            mask = self.EventStatusRegister(self.device.read_int())
        else:
            self._write(f"*ESE {mask.value}")
        self._info("Event Status Register mask %s", mask.name)
        return mask

    def event_status_register(self) -> EventStatusRegister:
        """Query and clear the Event Status Register (*ESR?).

        Returns the events that occurred since the last query as flags, e.g.
        CommandError or ExecutionError after a rejected command.
        """
        self._write(b"*ESR?")
        val = self.EventStatusRegister(self.device.read_int())
        self._info("Event Status Register: %s", val.name)
        return val

    class ServiceRequestRegister(IntFlag):
        MeasurementSummaryBit = 1
        ErrorAvailable = 4
        QuestionableSummaryBit = 8
        MessageAvailable = 16
        EventSummaryBit = 32
        RequestService = 64
        OperationSummaryBit = 128

    def service_request_enable(
        self, mask: Optional[ServiceRequestRegister] = None
    ) -> ServiceRequestRegister:
        """Set or query the Service Request Enable register mask (*SRE).

        RequestService (bit 6) can't be enabled, the instrument ignores it.
        """
        if mask is None:
            self._write(b"*SRE?")
            mask = self.ServiceRequestRegister(self.device.read_int())
        else:
            self._write(f"*SRE {mask.value}")
        self._info("Service Request Register mask %s", mask.name)
        return mask

    def service_request_register(self) -> ServiceRequestRegister:
        """Query the Status Byte register (*STB?) as flags, without clearing it.

        Which bits an instrument sets depends on the model, unused ones stay 0.
        """
        self._write(b"*STB?")
        val = self.ServiceRequestRegister(self.device.read_int())
        self._info("Service Request Register: %s", val.name)
        return val

    def trigger(self):
        """Send a bus trigger to the instrument (*TRG).

        Only has an effect while the instrument waits for a bus trigger; otherwise it
        is ignored (on many instruments with -211 Trigger ignored in the error queue).
        """
        self._info("trigger")
        self._write(b"*TRG")
