#!/usr/bin/env python
import math
import re
from dataclasses import dataclass
from enum import Enum, IntFlag
from typing import Optional

from SCPI import SCPI

# reading returned for an overload (+/-)
OVERLOAD = 9.9e37


def _parse_number(value: str) -> float:
    """Convert a reply like "+2.84730041E-03 VDC" to a float, ignoring the unit."""
    match = re.match(r"\s*([-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)", value)
    if match is None:
        raise ValueError(f"not a number: {value!r}")
    return float(match.group(1))


class HP344xx(SCPI):
    """Commands shared by the HP/Agilent 34401A and 34410A digital multimeters.

    Use the model classes `HP34401A` and `HP34410A`; they restrict the functions
    and values to what the model supports.
    """

    class Function(Enum):
        Voltage = "VOLT:DC"
        VoltageAC = "VOLT:AC"
        VoltageRatio = "VOLT:DC:RAT"  # 34401A only
        Current = "CURR:DC"
        CurrentAC = "CURR:AC"
        Resistance = "RES"
        FResistance = "FRES"
        Frequency = "FREQ"
        Period = "PER"
        Continuity = "CONT"
        Diode = "DIOD"
        Capacitance = "CAP"  # 34410A only
        Temperature = "TEMP"  # 34410A only

        @classmethod
        def _missing_(cls, value):
            # queries return the short form without the default DC node
            return {
                "VOLT": cls.Voltage,
                "VOLT:RAT": cls.VoltageRatio,
                "CURR": cls.Current,
            }.get(value)

    @dataclass(frozen=True)
    class Configuration:
        """Measurement function with range and resolution (None if not used).

        Temperature measurements also have a transducer and its type.
        """

        function: "HP344xx.Function"
        range: Optional[float] = None
        resolution: Optional[float] = None
        transducer: Optional[Enum] = None
        transducer_type: Optional[int] = None

    # model capabilities, overridden by the model classes
    FUNCTIONS: frozenset = frozenset(Function)
    RANGE_FUNCTIONS: frozenset = frozenset()
    RESOLUTION_FUNCTIONS: frozenset = frozenset()
    NPLC_FUNCTIONS: frozenset = frozenset()
    NPLC_VALUES: tuple = ()
    FREQUENCY_APERTURES: tuple = ()
    # functions with a continuously variable aperture besides frequency and period
    APERTURE_FUNCTIONS: frozenset = frozenset()
    MAX_SAMPLE_COUNT = 50000
    MAX_TRIGGER_COUNT = 50000
    DBM_REFERENCES = (50, 75, 93, 110, 124, 125, 135, 150, 250, 300, 500, 600, 800,
                      900, 1000, 1200, 8000)  # fmt: skip

    # helper methods
    def _query(self, command: str) -> str:
        self.device.write(command)
        return self.device.readline()

    def _query_float(self, command: str) -> float:
        return _parse_number(self._query(command))

    def _query_int(self, command: str) -> int:
        return int(self._query_float(command))

    def _query_bool(self, command: str) -> bool:
        return self._query(command) == "1"

    def _query_string(self, command: str) -> str:
        """Query a string, removing the quotes of a quoted response."""
        response = self._query(command)
        if len(response) >= 2 and response[0] == response[-1] == '"':
            response = response[1:-1].replace('""', '"')
        return response

    @staticmethod
    def _quote(text: str) -> str:
        return '"' + text.replace('"', '""') + '"'

    @staticmethod
    def _assert_range(name: str, value, lo, hi):
        if not lo <= value <= hi:
            raise ValueError(f"{lo} <= {name} <= {hi} (got {value})")

    @staticmethod
    def _assert_choice(name: str, value, choices):
        if value not in choices:
            if isinstance(value, Enum):
                raise ValueError(
                    f"{name} must be {' or '.join(c.name for c in choices)} "
                    f"(got {value.name})"
                )
            raise ValueError(f"{name} must be one of {list(choices)} (got {value})")

    def _assert_function(self, function: Function, supported=None):
        model = type(self).__name__
        if function not in self.FUNCTIONS:
            raise ValueError(f"{function.name} is not supported by the {model}")
        if supported is not None and function not in supported:
            raise ValueError(
                f"not available for {function.name} on the {model}, only for "
                + ", ".join(f.name for f in self.Function if f in supported)
            )

    def _range_resolution(
        self, function: Function, range: Optional[float], resolution: Optional[float]
    ) -> str:
        """Return the range/resolution arguments of CONFigure and MEASure?."""
        F = self.Function
        if function in (F.Continuity, F.Diode, F.Temperature):
            if range is not None or resolution is not None:
                raise ValueError(f"{function.name} has a fixed range and resolution")
            return ""
        if resolution is None:
            return "" if range is None else f" {range}"
        if range is None:
            # the meter reports a settings conflict for a resolution with autorange
            raise ValueError("a resolution requires a range")
        return f" {range},{resolution}"

    def _parse_configuration(
        self, function: Function, params: list[str]
    ) -> Configuration:
        return self.Configuration(function, *[float(value) for value in params])

    def _decode_block(self, data: bytes) -> list[float]:
        return [float(value) for value in data.split(b",") if value.strip()]

    def _read_readings(self) -> float | list[float]:
        """Read one or more comma separated readings (or a binary block)."""
        first = self.device.read_raw(1)
        if first == b"#":
            digits = int(self.device.read_raw(1))
            length = int(self.device.read_raw(digits)) if digits else 0
            data = self.device.read_raw(length)
            self.device.readline()
            values = self._decode_block(data)
        else:
            line = first + self.device.readline(decode=False)
            values = [float(value) for value in line.split(b",") if value.strip()]
        return values[0] if len(values) == 1 else values

    # MEASure? and CONFigure
    def configure(
        self,
        function: Optional[Function] = None,
        range: Optional[float] = None,
        resolution: Optional[float] = None,
    ) -> Configuration:
        """Configure a measurement (CONFigure) or query the configuration (CONF?).

        Queries the present configuration if `function` is None, otherwise presets
        the meter for `function` (a `Function` member) and returns the resulting
        configuration. `range` is the expected input value in the function's unit
        (None selects autorange); `resolution` is in the same unit, not in digits
        (None selects the default, a resolution requires a range). This also
        resets the math, trigger and sample settings to their defaults.
        """
        if function is None:
            name, _, params = self._query_string("CONF?").partition(" ")
            config = self._parse_configuration(
                self.Function(name), params.split(",") if params else []
            )
            self._info("configuration: %s", config)
            return config

        self._assert_function(function)
        args = self._range_resolution(function, range, resolution)
        self._info("configure %s%s", function.name, args)
        self.device.write(f"CONF:{function.value}{args}")
        return self.configure()

    def measure(
        self,
        function: Function,
        range: Optional[float] = None,
        resolution: Optional[float] = None,
    ) -> float | list[float]:
        """Configure `function` and take a single reading (MEASure?).

        `range` and `resolution` work like for `configure`. Returns the reading
        in the function's unit; an overload returns +/-9.9E37.
        """
        self._assert_function(function)
        args = self._range_resolution(function, range, resolution)
        self._info("measure %s%s", function.name, args)
        self.device.write(f"MEAS:{function.value}?{args}")
        return self._read_readings()

    # Triggering
    def read(self) -> float | list[float]:
        """Start a measurement with the present configuration and return the readings
        (READ?).

        Returns a float, or a list if more than one reading (sample count times
        trigger count) is taken. Waits for the trigger source, so with BUS or
        EXTernal triggers this blocks until the trigger arrives.
        """
        self._info("read")
        self.device.write("READ?")
        return self._read_readings()

    def initiate(self):
        """Wait for triggers and store the readings in reading memory (INIT).

        Retrieve them with `fetch()`.
        """
        self._info("initiate")
        self.device.write("INIT")

    def _nothing_to_fetch(self) -> bool:
        # DATA:POIN? is answered after a running measurement has completed
        return self.data_points() == 0

    def fetch(self) -> float | list[float]:
        """Return the readings taken since the last `initiate()` (FETCh?).

        Waits until the measurement has completed.

        Raises:
            ValueError: If reading memory is empty. The instrument does not
                answer `FETCh?` in that case, so the query would time out.
        """
        self._info("fetch")
        if self._nothing_to_fetch():
            raise ValueError(
                "reading memory is empty, nothing to fetch; "
                "call initiate() first (or read() for a single measurement)"
            )
        self.device.write("FETC?")
        return self._read_readings()

    # Measurement configuration
    def function(self, function: Optional[Function] = None) -> Function:
        """Set or query the measurement function (FUNCtion) without changing other
        settings.

        Queries the current value if `function` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if function is None:
            function = self.Function(self._query_string("FUNC?"))
        else:
            self._assert_function(function)
            self.device.write(f"FUNC {self._quote(function.value)}")
        self._info("function: %s", function.name)
        return function

    def _range_command(self, function: Function) -> str:
        self._assert_function(function, self.RANGE_FUNCTIONS)
        if function in (self.Function.Frequency, self.Function.Period):
            # for frequency and period the range applies to the signal voltage
            return f"{function.value}:VOLT:RANG"
        return f"{function.value}:RANG"

    def range(self, function: Function, upper: Optional[float] = None) -> float:
        """Set or query the measurement range of `function` (RANGe).

        Queries the current value if `upper` is None, otherwise selects the range for
        `upper` and turns autorange off. For frequency and period this is the range of
        the signal voltage. Returns the queried value or the value passed in.
        """
        command = self._range_command(function)
        if upper is None:
            upper = self._query_float(f"{command}?")
        else:
            self.device.write(f"{command} {upper}")
        self._info("%s range: %g", function.name, upper)
        return upper

    def autorange(self, function: Function, state: Optional[bool] = None) -> bool:
        """Set or query autoranging of `function` (RANGe:AUTO).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        command = self._range_command(function)
        if state is None:
            state = self._query_bool(f"{command}:AUTO?")
        else:
            self.device.write(f"{command}:AUTO {self._bool_state(state)}")
        self._info("%s autorange: %s", function.name, state)
        return state

    def resolution(
        self, function: Function, resolution: Optional[float] = None
    ) -> float:
        """Set or query the resolution of `function` (RESolution).

        The resolution is in the function's unit, not in digits. Setting it with
        autorange on is a settings conflict, select a `range` first. Queries the current
        value if `resolution` is None, otherwise sets it. Returns the queried value or
        the value passed in.
        """
        self._assert_function(function, self.RESOLUTION_FUNCTIONS)
        if resolution is None:
            resolution = self._query_float(f"{function.value}:RES?")
        else:
            self.device.write(f"{function.value}:RES {resolution}")
        self._info("%s resolution: %g", function.name, resolution)
        return resolution

    def nplc(self, function: Function, cycles: Optional[float] = None) -> float:
        """Set or query the integration time of `function` in power line cycles (NPLC).

        Queries the current value if `cycles` is None, otherwise sets it to one of
        `NPLC_VALUES`. Returns the queried value or the value passed in.
        """
        self._assert_function(function, self.NPLC_FUNCTIONS)
        if cycles is None:
            cycles = self._query_float(f"{function.value}:NPLC?")
        else:
            self._assert_choice("cycles", cycles, self.NPLC_VALUES)
            self.device.write(f"{function.value}:NPLC {cycles}")
        self._info("%s integration time: %g PLC", function.name, cycles)
        return cycles

    def _assert_aperture(self, function: Function, seconds: float):
        self._assert_function(function, (self.Function.Frequency, self.Function.Period))
        self._assert_choice("seconds", seconds, self.FREQUENCY_APERTURES)

    def aperture(self, function: Function, seconds: Optional[float] = None) -> float:
        """Set or query the aperture (gate time) of `function` in s (APERture).

        Queries the current value if `seconds` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if seconds is None:
            F = self.Function
            self._assert_function(
                function, self.APERTURE_FUNCTIONS | {F.Frequency, F.Period}
            )
            seconds = self._query_float(f"{function.value}:APER?")
        else:
            self._assert_aperture(function, seconds)
            self.device.write(f"{function.value}:APER {seconds}")
        self._info("%s aperture: %g s", function.name, seconds)
        return seconds

    def detector_bandwidth(self, bandwidth: Optional[float] = None) -> float:
        """Set or query the ac filter by the lowest expected frequency in Hz
        (DETector:BANDwidth).

        `bandwidth` is 3 (slow), 20 (medium) or 200 (fast). Queries the current value if
        `bandwidth` is None, otherwise sets it. Returns the queried value or the value
        passed in.
        """
        if bandwidth is None:
            bandwidth = self._query_float("DET:BAND?")
        else:
            self._assert_choice("bandwidth", bandwidth, (3, 20, 200))
            self.device.write(f"DET:BAND {bandwidth}")
        self._info("ac filter bandwidth: %g Hz", bandwidth)
        return bandwidth

    def autozero(self, state: Optional[bool] = None) -> bool:
        """Set or query autozero (ZERO:AUTO).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            state = self._query_bool("ZERO:AUTO?")
        else:
            self.device.write(f"ZERO:AUTO {self._bool_state(state)}")
        self._info("autozero: %s", state)
        return state

    def autozero_once(self):
        """Take one zero measurement now and turn autozero off (ZERO:AUTO ONCE)."""
        self._info("autozero once")
        self.device.write("ZERO:AUTO ONCE")

    def input_impedance_auto(self, state: Optional[bool] = None) -> bool:
        """Set or query the automatic dc voltage input impedance (INPut:IMPedance:AUTO).

        False: 10 MOhm on all ranges. True: >10 GOhm on the 100 mV to 10 V ranges.
        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            state = self._query_bool("INP:IMP:AUTO?")
        else:
            self.device.write(f"INP:IMP:AUTO {self._bool_state(state)}")
        self._info("input impedance auto: %s", state)
        return state

    class Terminals(Enum):
        Front = "FRON"
        Rear = "REAR"

    def terminals(self) -> Terminals:
        """Return the input terminals selected by the front panel switch (ROUTe:TERMinals?)."""
        terminals = self.Terminals(self._query("ROUT:TERM?"))
        self._info("terminals: %s", terminals.name)
        return terminals

    # Math operations
    class Math(Enum):
        Null = "NULL"
        dB = "DB"
        dBm = "DBM"
        Statistics = "AVER"  # min/max/average
        Limit = "LIM"

    def math_function(self, function: Optional[Math] = None) -> Math:
        """Set or query the math function (CALCulate:FUNCtion).

        Queries the current value if `function` is None, otherwise sets it. Returns the
        queried value or the value passed in. Enable it with `math_state(True)`.
        """
        if function is None:
            function = self.Math(self._query("CALC:FUNC?"))
        else:
            self.device.write(f"CALC:FUNC {function.value}")
        self._info("math function: %s", function.name)
        return function

    def math_state(self, state: Optional[bool] = None) -> bool:
        """Enable, disable or query the math function (CALCulate:STATe).

        Enabling clears the math registers (statistics, limits, null value and dB
        reference). Queries the current value if `state` is None, otherwise sets it.
        Returns the queried value or the value passed in.
        """
        if state is None:
            state = self._query_bool("CALC:STAT?")
        else:
            self.device.write(f"CALC:STAT {self._bool_state(state)}")
        self._info("math state: %s", state)
        return state

    def statistics(self) -> dict[str, float]:
        """Return the statistics (minimum, maximum, average, count) of the readings
        taken since the `Math.Statistics` function was enabled (CALCulate:AVERage).
        """
        stats = {
            "minimum": self._query_float("CALC:AVER:MIN?"),
            "maximum": self._query_float("CALC:AVER:MAX?"),
            "average": self._query_float("CALC:AVER:AVER?"),
            "count": self._query_int("CALC:AVER:COUN?"),
        }
        self._info("statistics: %s", stats)
        return stats

    def null_offset(self, value: Optional[float] = None) -> float:
        """Set or query the value of the `Math.Null` function (CALCulate:NULL:OFFSet).

        The null function must be selected and enabled before setting a value; without a
        value the first reading is used. Queries the current value if `value` is None,
        otherwise sets it. Returns the queried value or the value passed in.
        """
        if value is None:
            value = self._query_float("CALC:NULL:OFFS?")
        else:
            self.device.write(f"CALC:NULL:OFFS {value}")
        self._info("null offset: %g", value)
        return value

    def db_reference(self, dbm: Optional[float] = None) -> float:
        """Set or query the relative value of the `Math.dB` function in dBm
        (CALCulate:DB:REFerence).

        The dB function must be selected and enabled before setting a value. Queries the
        current value if `dbm` is None, otherwise sets it (-200 to 200). Returns the
        queried value or the value passed in.
        """
        if dbm is None:
            dbm = self._query_float("CALC:DB:REF?")
        else:
            self._assert_range("dbm", dbm, -200, 200)
            self.device.write(f"CALC:DB:REF {dbm}")
        self._info("dB reference: %g dBm", dbm)
        return dbm

    def dbm_reference(self, ohms: Optional[float] = None) -> float:
        """Set or query the reference resistance of the dB and dBm functions in Ohm
        (CALCulate:DBM:REFerence).

        Queries the current value if `ohms` is None, otherwise sets it to one of
        `DBM_REFERENCES`. Stored in non-volatile memory. Returns the queried value or
        the value passed in.
        """
        if ohms is None:
            ohms = self._query_float("CALC:DBM:REF?")
        else:
            self._assert_choice("ohms", ohms, self.DBM_REFERENCES)
            self.device.write(f"CALC:DBM:REF {ohms}")
        self._info("dBm reference: %g Ohm", ohms)
        return ohms

    def limit_lower(self, value: Optional[float] = None) -> float:
        """Set or query the lower limit of the `Math.Limit` function
        (CALCulate:LIMit:LOWer).

        A reading below the limit sets `QuestionableRegister.LimitFailLow`. Queries the
        current value if `value` is None, otherwise sets it. Returns the queried value
        or the value passed in.
        """
        if value is None:
            value = self._query_float("CALC:LIM:LOW?")
        else:
            self.device.write(f"CALC:LIM:LOW {value}")
        self._info("lower limit: %g", value)
        return value

    def limit_upper(self, value: Optional[float] = None) -> float:
        """Set or query the upper limit of the `Math.Limit` function
        (CALCulate:LIMit:UPPer).

        A reading above the limit sets `QuestionableRegister.LimitFailHigh`. Queries the
        current value if `value` is None, otherwise sets it. Returns the queried value
        or the value passed in.
        """
        if value is None:
            value = self._query_float("CALC:LIM:UPP?")
        else:
            self.device.write(f"CALC:LIM:UPP {value}")
        self._info("upper limit: %g", value)
        return value

    # Triggering
    class TriggerSource(Enum):
        Immediate = "IMM"
        External = "EXT"
        Bus = "BUS"

    def trigger_source(self, source: Optional[TriggerSource] = None) -> TriggerSource:
        """Set or query the trigger source (TRIGger:SOURce).

        `Bus` triggers come from `trigger()` (*TRG). Queries the current value if
        `source` is None, otherwise sets it. Returns the queried value or the value
        passed in.
        """
        if source is None:
            source = self.TriggerSource(self._query("TRIG:SOUR?"))
        else:
            self.device.write(f"TRIG:SOUR {source.value}")
        self._info("trigger source: %s", source.name)
        return source

    def trigger_delay(self, seconds: Optional[float] = None) -> float:
        """Set or query the delay between the trigger and each sample in s
        (TRIGger:DELay).

        Setting a delay turns the automatic delay off. Queries the current value if
        `seconds` is None, otherwise sets it (0 to 3600). Returns the queried value or
        the value passed in.
        """
        if seconds is None:
            seconds = self._query_float("TRIG:DEL?")
        else:
            self._assert_range("seconds", seconds, 0, 3600)
            self.device.write(f"TRIG:DEL {seconds}")
        self._info("trigger delay: %g s", seconds)
        return seconds

    def trigger_delay_auto(self, state: Optional[bool] = None) -> bool:
        """Set or query the automatic trigger delay (TRIGger:DELay:AUTO).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            state = self._query_bool("TRIG:DEL:AUTO?")
        else:
            self.device.write(f"TRIG:DEL:AUTO {self._bool_state(state)}")
        self._info("automatic trigger delay: %s", state)
        return state

    def trigger_count(self, count: Optional[int] = None) -> int:
        """Set or query the number of triggers before the meter returns to idle
        (TRIGger:COUNt).

        Queries the current value if `count` is None, otherwise sets it: 1 to 50000,
        or 0 (math.inf works as well) to trigger until `abort()`. Returns the queried
        value or the value passed in, 0 for infinite.
        """
        if count is None:
            value = self._query_float("TRIG:COUN?")
            # infinite is answered as 9.9e37
            count = 0 if value >= OVERLOAD else int(value)
        elif count == 0 or count == math.inf:
            self.device.write("TRIG:COUN INF")
            count = 0
        else:
            if count != int(count):
                raise ValueError(f"count must be a whole number (got {count})")
            self._assert_range("count", count, 1, self.MAX_TRIGGER_COUNT)
            count = int(count)
            self.device.write(f"TRIG:COUN {count}")
        self._info("trigger count: %d", count)
        return count

    def sample_count(self, count: Optional[int] = None) -> int:
        """Set or query the number of readings per trigger (SAMPle:COUNt).

        Queries the current value if `count` is None, otherwise sets it (1 to
        `MAX_SAMPLE_COUNT`). Returns the queried value or the value passed in.
        """
        if count is None:
            count = self._query_int("SAMP:COUN?")
        else:
            self._assert_range("count", count, 1, self.MAX_SAMPLE_COUNT)
            self.device.write(f"SAMP:COUN {count}")
        self._info("sample count: %d", count)
        return count

    def data_points(self) -> int:
        """Return the number of readings in reading memory (DATA:POINts?)."""
        points = self._query_int("DATA:POIN?")
        self._info("readings in memory: %d", points)
        return points

    # Display
    def display(self, state: Optional[bool] = None) -> bool:
        """Turn the front panel display on/off or query it (DISPlay).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            state = self._query_bool("DISP?")
        else:
            self.device.write(f"DISP {self._bool_state(state)}")
        self._info("display: %s", state)
        return state

    def display_text(self, text: Optional[str] = None) -> str:
        """Show a message on the front panel or query it (DISPlay:TEXT).

        The display shows up to 12 characters. Queries the current value if `text` is
        None, otherwise sets it. Returns the queried value or the value passed in. Clear
        it with `display_text_clear()`.
        """
        if text is None:
            text = self._query_string("DISP:TEXT?")
        else:
            self.device.write(f"DISP:TEXT {self._quote(text)}")
        self._info("display text: %s", text)
        return text

    def display_text_clear(self):
        """Remove the message from the front panel (DISPlay:TEXT:CLEar)."""
        self._info("clear display text")
        self.device.write("DISP:TEXT:CLE")

    # System
    def test(self) -> bool:
        """Run the self test (*TST?). Returns True if it passed.

        Takes about 15 s on the 34401A and 7 s on the 34410A. Failures are
        reported in the error queue. The 34410A resets its settings afterwards (*RST).
        """
        return super().test()

    def beep(self):
        """Issue a single beep (SYSTem:BEEPer)."""
        self._info("beep")
        self.device.write("SYST:BEEP")

    def beeper(self, state: Optional[bool] = None) -> bool:
        """Enable, disable or query the beeper (SYSTem:BEEPer:STATe).

        Queries the current value if `state` is None, otherwise sets it. Stored in
        non-volatile memory. Returns the queried value or the value passed in.
        """
        if state is None:
            state = self._query_bool("SYST:BEEP:STAT?")
        else:
            self.device.write(f"SYST:BEEP:STAT {self._bool_state(state)}")
        self._info("beeper: %s", state)
        return state

    def system_version(self) -> str:
        """Return the SCPI version the meter complies with (SYSTem:VERSion?)."""
        version = self._query("SYST:VERS?")
        self._info("SCPI version: %s", version)
        return version

    def power_on_status_clear(self, state: Optional[bool] = None) -> bool:
        """Set or query whether the status enable registers are cleared at power on
        (*PSC).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            state = self._query_bool("*PSC?")
        else:
            self.device.write(f"*PSC {int(state)}")
        self._info("power-on status clear: %s", state)
        return state

    # Status reporting
    class QuestionableRegister(IntFlag):
        VoltageOverload = 1
        CurrentOverload = 2
        SampleTimingViolation = 4  # 34410A only
        TemperatureOverload = 16  # 34410A only
        FrequencyOverload = 32  # 34410A only
        CalibrationCorrupt = 256  # 34410A only
        ResistanceOverload = 512
        CapacitanceOverload = 1024  # 34410A only
        LimitFailLow = 2048
        LimitFailHigh = 4096
        MemoryOverflow = 16384  # 34410A only

    def questionable_enable(
        self, mask: Optional[QuestionableRegister] = None
    ) -> QuestionableRegister:
        """Set or query the Questionable Data enable mask (STATus:QUEStionable:ENABle).

        Queries the current value if `mask` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mask is None:
            mask = self.QuestionableRegister(self._query_int("STAT:QUES:ENAB?"))
        else:
            self.device.write(f"STAT:QUES:ENAB {int(mask)}")
        self._info("questionable enable: %s", mask)
        return mask

    def questionable_event(self) -> QuestionableRegister:
        """Read and clear the Questionable Data event register (STATus:QUEStionable?)."""
        event = self.QuestionableRegister(self._query_int("STAT:QUES:EVEN?"))
        self._info("questionable event: %s", event)
        return event

    def status_preset(self):
        """Clear the status enable registers (STATus:PRESet)."""
        self._info("status preset")
        self.device.write("STAT:PRES")

    # Calibration (read only, the calibration procedure is in the service guide)
    def calibration_count(self) -> int:
        """Return the number of calibration points taken (CALibration:COUNt?)."""
        count = self._query_int("CAL:COUN?")
        self._info("calibration count: %d", count)
        return count

    def calibration_secured(self) -> bool:
        """Return True if the calibration memory is secured (CALibration:SECure:STATe?)."""
        secured = self._query_bool("CAL:SEC:STAT?")
        self._info("calibration secured: %s", secured)
        return secured

    def calibration_string(self) -> str:
        """Return the calibration message, e.g. the last calibration date
        (CALibration:STRing?)."""
        message = self._query_string("CAL:STR?").strip()
        self._info("calibration message: %s", message)
        return message
