#!/usr/bin/env python
import time
from typing import Optional

from SCPI import SCPI
from SCPI.device import SerialDevice


class MP711127(SCPI):
    """Multicomp Pro MP7111xx programmable DC power supply.

    Set/query methods query the setting if its value argument is None, otherwise
    set it, and return the queried or passed value.
    Setters of `voltage`, `current` and the limits read the value back and return
    that; they raise ValueError if the unit rejects the value.
    """

    BAUDRATE = 115200  # only baudrate that seems to work (not documented)
    MAX_VOLTAGE = 30.0
    MAX_CURRENT = 5.0
    MAX_POWER = 150.0
    # maxima of the protection limits, None for MAX_VOLTAGE + 1 and MAX_CURRENT + 0.1
    MAX_VOLTAGE_LIMIT: Optional[float] = None
    MAX_CURRENT_LIMIT: Optional[float] = None
    # the unit answers the status register commands and *WAI with "N/A"; *CLS,
    # *OPC?, *TRG and *TST? are not in the manual and have no visible effect
    UNSUPPORTED = frozenset(
        {
            "clear",
            "operation_complete",
            "trigger",
            "test",
            "system_error",
            "system_errors",
            "event_status_enable",
            "event_status_register",
            "service_request_enable",
            "service_request_register",
            "wait",
        }
    )

    # s to wait for an answer to the wake-up line
    WAKE_DELAY = 0.2

    def __init__(self, device: SerialDevice | str, baudrate=BAUDRATE, **kwargs):
        super().__init__(device, baudrate=baudrate, **kwargs)
        if isinstance(self.device, SerialDevice):
            # after power-up the first line is answered with nothing or an empty
            # line; an empty line is ignored otherwise, so send one and discard it
            self.device.write(b"")
            time.sleep(self.WAKE_DELAY)
            self.device.reset_input()

    def system_error(self) -> tuple[int, str]:
        """Not supported by this instrument (SYST:ERR?)."""
        raise ValueError(f"error queue not supported by {type(self).__name__}")

    def _no_status_registers(self):
        raise ValueError(f"status registers not supported by {type(self).__name__}")

    def event_status_enable(self, mask: Optional[SCPI.EventStatusRegister] = None):
        """Not supported by this instrument (*ESE)."""
        self._no_status_registers()

    def event_status_register(self):
        """Not supported by this instrument (*ESR?)."""
        self._no_status_registers()

    def service_request_enable(
        self, mask: Optional[SCPI.ServiceRequestRegister] = None
    ):
        """Not supported by this instrument (*SRE)."""
        self._no_status_registers()

    def service_request_register(self):
        """Not supported by this instrument (*STB?)."""
        self._no_status_registers()

    def wait(self):
        """Not supported by this instrument (*WAI); its answer would shift the next."""
        raise ValueError(f"*WAI not supported by {type(self).__name__}")

    def clear(self):
        """Not supported by this instrument (*CLS)."""
        raise ValueError(f"*CLS not supported by {type(self).__name__}")

    def operation_complete(self, timeout: float = 10.0) -> bool:
        """Not supported by this instrument (*OPC?)."""
        raise ValueError(f"*OPC? not supported by {type(self).__name__}")

    def trigger(self):
        """Not supported by this instrument (*TRG)."""
        raise ValueError(f"*TRG not supported by {type(self).__name__}")

    def test(self):
        """Not supported by this instrument (*TST?)."""
        raise ValueError(f"self test not supported by {type(self).__name__}")

    def reset(self):
        """Reset the instrument (*RST).

        Seen on the MP711131: the voltage, current and limit settings are kept and the
        output stays off.
        """
        super().reset()

    # Measurement Commands
    def measure_voltage(self) -> float:
        """Measure and return the actual output voltage in V."""
        self.device.write(b"MEAS:VOLT?")
        value = self.device.read_float()
        self._info("Measure Voltage: %g", value)
        return value

    def measure_current(self) -> float:
        """Measure and return the actual output current in A."""
        self.device.write(b"MEAS:CURR?")
        value = self.device.read_float()
        self._info(f"Measure Current: %g", value)
        return value

    def measure_power(self) -> float:
        """Measure and return the actual output power in W."""
        self.device.write(b"MEAS:POW?")
        value = self.device.read_float()
        self._info(f"Measure Power: %g", value)
        return value

    def measure_all(self, info: bool = False) -> dict:
        """Measure output voltage (V) and current (A) and return them as a dict.

        If `info` is True, the dict also has power (W), overvoltage/overcurrent/
        overtemperature flags and mode (STDBY, CV, CC or fail).
        """
        self.device.write(f'MEAS:ALL{":INFO" if info else ""}?')
        value = self.device.readline()
        self._info(f"Measure ALL: %s", value)

        if info:
            u, i, p, overvoltage, overcurrent, overtemp, mode = value.split(",")
            return {
                "voltage": float(u),
                "current": float(i),
                "power": float(p),
                "overvoltage": True if overvoltage == "ON" else False,
                "overcurrent": True if overcurrent == "ON" else False,
                "overtemperature": True if overtemp == "ON" else False,
                "mode": {0: "STDBY", 1: "CV", 2: "CC", 3: "fail"}[int(mode)],
            }
        else:
            u, i = value.split(",")
            return {"voltage": float(u), "current": float(i)}

    # Output Commands
    def output(self, state: Optional[bool] = None) -> bool:
        """Turn the power supply output on/off or query its state (changes the
        instrument output).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b"OUTP?")
            state = self.device.read_bool()
        else:
            self.device.write(f"OUTP {self._bool_state(state)}")
        self._info("output %s", state)
        return state

    @staticmethod
    def _assert_value(value, maximum):
        if not 0.0 <= value <= maximum:
            raise ValueError(f"0.0 <= value <= {maximum} (got {value})")

    @classmethod
    def _assert_current(cls, current):
        cls._assert_value(current, cls.MAX_CURRENT)

    @classmethod
    def _assert_voltage(cls, voltage):
        cls._assert_value(voltage, cls.MAX_VOLTAGE)

    @classmethod
    def _assert_current_limit(cls, current):
        cls._assert_value(current, cls.MAX_CURRENT_LIMIT or cls.MAX_CURRENT + 0.1)

    @classmethod
    def _assert_voltage_limit(cls, voltage):
        cls._assert_value(voltage, cls.MAX_VOLTAGE_LIMIT or cls.MAX_VOLTAGE + 1.0)

    def _set(self, command: str, value: float) -> float:
        """Send `command` with `value` and return the value read back.

        The unit has no error queue: it answers a rejected setting with a line
        "ERR" and accepted ones with nothing, so the setting is queried at once.
        """
        self.device.write(f"{command} {value}")
        self.device.write(f"{command}?")
        answer = self.device.readline()
        if answer == "ERR":
            actual = self.device.readline()
            raise ValueError(
                f"{command} {value} rejected by the {type(self).__name__}, "
                f"still {actual}"
            )
        return float(answer)

    def current(self, value: Optional[float] = None) -> float:
        """Set or query the output current setpoint in A; changes the output.

        0 to the model maximum (MP711131: 10 A). The unit lowers the setpoint to stay
        within its power rating (MP711131: about 310 W, so about 5.2 A at 60 V); the
        read back value shows it.

        Queries the current value if `value` is None, otherwise sets it and reads it
        back. Returns the queried or read back value; raises ValueError if the unit
        rejects the value.
        """
        if value is None:
            self.device.write(b"CURR?")
            value = self.device.read_float()
        else:
            self._assert_current(value)
            value = self._set("CURR", value)
        self._info("Current: %s", value)
        return value

    def current_limit(self, value: Optional[float] = None) -> float:
        """Set or query the overcurrent protection limit in A.

        0 to the model maximum + 0.1 A (MP711131: 10.2 A).

        Queries the current value if `value` is None, otherwise sets it and reads it
        back. Returns the queried or read back value; raises ValueError if the unit
        rejects the value.
        """
        if value is None:
            self.device.write(b"CURR:LIM?")
            value = self.device.read_float()
        else:
            self._assert_current_limit(value)
            value = self._set("CURR:LIM", value)
        self._info("Current Limit: %s", value)
        return value

    def voltage(self, value: Optional[float] = None) -> float:
        """Set or query the output voltage setpoint in V; changes the output.

        0 to the model maximum (MP711131: 60 V).

        Queries the current value if `value` is None, otherwise sets it and reads it
        back. Returns the queried or read back value; raises ValueError if the unit
        rejects the value.
        """
        if value is None:
            self.device.write(b"VOLT?")
            value = self.device.read_float()
        else:
            self._assert_voltage(value)
            value = self._set("VOLT", value)
        self._info("Voltage: %s", value)
        return value

    def voltage_limit(self, value: Optional[float] = None) -> float:
        """Set or query the overvoltage protection limit in V.

        0 to the model maximum + 1 V (MP711131: 62 V).

        Queries the current value if `value` is None, otherwise sets it and reads it
        back. Returns the queried or read back value; raises ValueError if the unit
        rejects the value.
        """
        if value is None:
            self.device.write(b"VOLT:LIM?")
            value = self.device.read_float()
        else:
            self._assert_voltage_limit(value)
            value = self._set("VOLT:LIM", value)
        self._info("Voltage Limit: %s", value)
        return value

    # System Commands
    def system_local(self):
        """Switch the instrument to local (front panel) control."""
        self._info("local mode")
        self.device.write(":SYST:LOC")

    def system_remote(self):
        """Switch the instrument to remote control."""
        self._info("remote mode")
        self.device.write(":SYST:REM")


class MP711128(MP711127):
    MAX_VOLTAGE = 30.0
    MAX_CURRENT = 10.0
    MAX_POWER = 200.0


class MP711129(MP711127):
    MAX_VOLTAGE = 60.0
    MAX_CURRENT = 10.0
    MAX_POWER = 200.0


class MP711130(MP711127):
    MAX_VOLTAGE = 60.0
    MAX_CURRENT = 5.0
    MAX_POWER = 300.0


class MP711131(MP711127):
    MAX_VOLTAGE = 60.0
    MAX_CURRENT = 10.0
    MAX_POWER = 300.0
    # measured, the unit rejects higher limits
    MAX_VOLTAGE_LIMIT = 62.0
    MAX_CURRENT_LIMIT = 10.2


# Multimeter not implemented
class MP711132(MP711127):
    MAX_VOLTAGE = 30.0
    MAX_CURRENT = 5.0
    MAX_POWER = 150.0


class MP711133(MP711127):
    MAX_VOLTAGE = 60.0
    MAX_CURRENT = 5.0
    MAX_POWER = 300.0


class MP711134(MP711127):
    MAX_VOLTAGE = 30.0
    MAX_CURRENT = 10.0
    MAX_POWER = 300.0


class MP711135(MP711127):
    MAX_VOLTAGE = 60.0
    MAX_CURRENT = 10.0
    MAX_POWER = 300.0
