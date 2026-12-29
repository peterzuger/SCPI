#!/usr/bin/env python
import time
from typing import Optional

from SCPI.device import Device, SerialDevice
from SCPI.hp344xx import (
    _RESISTANCE_RANGES,
    _VOLTAGE_AC_RANGES,
    _VOLTAGE_RANGES,
    HP344xx,
)

_F = HP344xx.Function


class HP34401A(HP344xx):
    """HP/Agilent 34401A 6½ digit multimeter over RS-232.

    The RS-232 interface uses 8 data bits without parity (set in the front panel
    I/O menu, the factory setting is 7 data bits with even parity) and the
    DTR/DSR handshake, so the meter must be connected with a null-modem cable
    that carries DTR and DSR. On connecting, a running measurement is aborted
    and the meter is put into remote mode.
    """

    BAUDRATE = 9600  # factory baudrate

    FUNCTIONS = frozenset(set(_F) - {_F.Capacitance, _F.Temperature})
    RANGE_FUNCTIONS = frozenset(
        {_F.VoltageDC, _F.VoltageAC, _F.CurrentDC, _F.CurrentAC, _F.Resistance,
         _F.Resistance4W}
    )  # fmt: skip
    RESOLUTION_FUNCTIONS = frozenset(
        {_F.VoltageDC, _F.VoltageAC, _F.CurrentDC, _F.CurrentAC, _F.Resistance,
         _F.Resistance4W}
    )  # fmt: skip
    RANGES = {
        _F.VoltageDC: _VOLTAGE_RANGES,
        _F.VoltageAC: _VOLTAGE_AC_RANGES,
        _F.CurrentDC: (0.01, 0.1, 1, 3),
        _F.CurrentAC: (1, 3),
        _F.Resistance: _RESISTANCE_RANGES,
        _F.Resistance4W: _RESISTANCE_RANGES,
    }
    NPLC_FUNCTIONS = frozenset(
        {_F.VoltageDC, _F.CurrentDC, _F.Resistance, _F.Resistance4W}
    )
    NPLC_VALUES = (0.02, 0.2, 1, 10, 100)
    NULL_FUNCTIONS = frozenset(FUNCTIONS - {_F.Continuity, _F.Diode})
    FREQUENCY_APERTURES = (0.01, 0.1, 1)
    # s the meter needs to process a Ctrl-C (device clear)
    CLEAR_DELAY = 0.3

    def __init__(self, device: Device | str, baudrate=BAUDRATE, **kwargs):
        kwargs.setdefault("dsrdtr", True)
        super().__init__(device, baudrate=baudrate, **kwargs)
        if isinstance(self.device, SerialDevice):
            self.abort()
            self.system_remote()

    def abort(self):
        """Abort a measurement and discard pending output (Ctrl-C, the RS-232
        device clear).

        Also returns from an infinite trigger count. Settings, status registers and
        the error queue are kept.
        """
        self._info("abort")
        if not isinstance(self.device, SerialDevice):
            self._write(b"\x03", end=False)
            return
        # the meter holds DSR low while measuring, which would block the handshake
        self.device.interrupt(b"\x03")
        time.sleep(self.CLEAR_DELAY)
        self.device.reset_input()

    def synchronize(self):
        """Discard late responses after a communication error.

        Over RS-232 `abort` first: while a reading is measured the meter holds DSR
        low, so the query of `SCPI.synchronize` would time out (100 PLC take 4 s).
        The Ctrl-C also discards a `system_remote` the meter hasn't processed yet,
        e.g. the one of the constructor right before, so enter remote mode again.
        """
        if isinstance(self.device, SerialDevice):
            self.abort()
            self.system_remote()
        super().synchronize()

    def ac_bandwidth(
        self, function: HP344xx.Function, bandwidth: Optional[float] = None
    ) -> float:
        """Set or query the ac filter by the lowest expected frequency in Hz.

        Like on the 34410A, but VoltageAC and CurrentAC share the setting
        (`detector_bandwidth`), `function` must be one of them.
        """
        self._assert_function(function, (_F.VoltageAC, _F.CurrentAC))
        return self.detector_bandwidth(bandwidth)

    def _assert_present_function(self, function: HP344xx.Function):
        self._assert_function(function, self.NULL_FUNCTIONS)
        present = self.function()
        if function != present:
            raise ValueError(
                f"the null only applies to the present function {present.name}"
            )

    def null(self, function: HP344xx.Function, state: Optional[bool] = None) -> bool:
        """Enable, disable or query the null of `function`, the present function
        (`Math.Null`).

        Unlike on the 34410A, enabling it clears `null_value` and the next reading
        becomes the null value; set another value afterwards. Changing the function
        switches it off. Not for Continuity and Diode.
        """
        self._assert_present_function(function)
        if state is None:
            state = self.math_state() and self.math_function() == self.Math.Null
        elif state:
            self.math_function(self.Math.Null)
            self.math_state(True)
        else:
            self.math_state(False)
        return state

    def null_value(
        self, function: HP344xx.Function, value: Optional[float] = None
    ) -> float:
        """Set or query the null value of `function`, the present function
        (`null_offset`); see `null`."""
        self._assert_present_function(function)
        return self.null_offset(value)

    def data_feed(self, state: Optional[bool] = None) -> bool:
        """Set or query whether `initiate()` stores readings in reading memory
        (DATA:FEED).

        Without storage the readings can't be fetched, which is useful to only collect
        `statistics()`. CONFigure and MEASure? enable it.
        """
        if state is None:
            state = self._query_string("DATA:FEED?") != ""
        else:
            self._write(f'DATA:FEED RDG_STORE, "{"CALC" if state else ""}"')
        self._info("store readings: %s", state)
        return state

    # RS-232 interface
    def system_local(self):
        """Return to local mode, all front panel keys work again (SYSTem:LOCal).

        Over RS-232 the meter then rejects `read()` and `measure()` with 550 "Command
        not allowed in local" (the call times out) until `system_remote()` is called;
        other commands and settings still work.
        """
        self._info("system local")
        self._write("SYST:LOC")

    def local(self) -> bool:
        """Return to front panel operation with `system_local`, see there."""
        self.system_local()
        return True

    def system_remote(self):
        """Enter remote mode, front panel keys except LOCAL are disabled
        (SYSTem:REMote)."""
        self._info("system remote")
        self._write("SYST:REM")

    def system_lock(self):
        """Enter remote mode with all front panel keys disabled, including LOCAL
        (SYSTem:RWLock)."""
        self._info("system remote with lock")
        self._write("SYST:RWL")
