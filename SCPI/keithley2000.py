#!/usr/bin/env python
from collections.abc import Iterator
from enum import Enum, Flag, IntFlag
from typing import Optional

from SCPI import SCPI
from SCPI.device import SerialDevice

INF = float("9.9E+37")


class Keithley2000(SCPI):
    """Keithley 2000 6½ digit multimeter.

    Set/query methods query the setting if its value argument is None, otherwise
    set it, and return the queried or passed value.
    """

    BAUDRATE = 4800  # factory baudrate

    def __init__(self, device: SerialDevice | str, baudrate=BAUDRATE, **kwargs):
        super().__init__(device, baudrate=baudrate, **kwargs)

    # SCPI commands
    class Function(Enum):
        Current = "CURR:DC"
        CurrentAC = "CURR:AC"
        Voltage = "VOLT:DC"
        VoltageAC = "VOLT:AC"
        Resistance = "RES"
        FResistance = "FRES"
        Period = "PER"
        Frequency = "FREQ"
        Temperature = "TEMP"
        Diode = "DIOD"
        Continuity = "CONT"

    # functions with a range, and with relative mode and digits
    RANGE_FUNCTIONS = frozenset(
        {Function.Current, Function.CurrentAC, Function.Voltage, Function.VoltageAC,
         Function.Resistance, Function.FResistance}
    )  # fmt: skip
    REFERENCE_FUNCTIONS = frozenset(
        set(Function) - {Function.Diode, Function.Continuity}
    )

    def configure(self, function: Optional[Function] = None) -> Function:
        """Set or query the configured measurement function (:CONF).

        Setting puts the meter into one-shot mode: `function` is selected and all its
        settings return to the *RST defaults (autorange, NPLC 1, default digits, filter
        off), `continuous` is switched off, the trigger source becomes Immediate,
        trigger and sample count 1, trigger delay 0, and math, buffer and scanning are
        switched off. Take readings with `read` afterwards. To change the function
        without touching its settings use `function`. Setting waits for operation
        complete.

        Queries the current value if `function` is None, otherwise sets it. Returns the
        queried value or the value passed in. `function` is a `Keithley2000.Function`
        member.
        """
        if function is None:
            self.device.write(b":CONF?")
            _function = self.Function(self.device.read_string())
        else:
            self.device.write(f":CONF:{function.value}")
            _function = function
            self.operation_complete()
        self._info("configured as %s", _function.name)
        return _function

    def fetch(self) -> float | list[float] | None:
        """Return the latest reading (:FETC?) as a float, a list of `sample_count`
        readings, or None if it can't be parsed.

        Does not trigger a new measurement, but waits until a reading is available (slow
        measurement, `hold_state`, waiting for a trigger), and the meter answers nothing
        else meanwhile. If that takes longer than the connection timeout the call fails
        and the meter stays blocked until the reading comes; with hold on and an
        unstable input it never comes, then only `scpi_write("\\x03")` (Ctrl-C) followed
        by `disconnect` frees it. Raises ValueError after the timeout if there is no
        valid reading, e.g. after changing the configuration, `continuous(False)` or
        `sample_count` while idle (`data` still returns the last reading then). Returns
        the CALC1 result while `calculate_state(1)` is on, `data` the raw reading.
        """
        self._info("fetch")
        self.device.write(b":FETC?")
        try:
            return self.device.read_float()
        except ValueError:
            return None
        except TimeoutError:
            # without a reading the query is not answered, only an error is queued
            try:
                codes = [code for code, _ in self.system_errors()]
            except ValueError:
                codes = []  # not an error but the late reading
            if -230 in codes:
                raise ValueError("no valid reading, use read() first") from None
            raise

    def read(self) -> float | list[float] | None:
        """Trigger and return a new reading (:READ? = abort, initiate, fetch) as a
        float, or a list of `sample_count` readings.

        Needs `continuous(False)`: with continuous initiation on the meter reports -213
        "Init ignored" and the call fails, use `fetch()` or `data()` there. Set
        `trigger_count(1)` first, with an infinite count the meter keeps measuring after
        the call. With `sample_count` above 1 the buffer must be empty (`trace_clear`),
        otherwise the meter reports -225 "Out of memory" and doesn't answer. The whole
        measurement must finish within the timeout, otherwise the call fails and the
        meter answers nothing until it is done; for long measurements use `immediate`,
        `operation_complete(timeout)` and `fetch`. Returns the CALC1 result while
        `calculate_state(1)` is on. Falls back to `fetch()` if the response can't be
        parsed.
        """
        self._info("read")
        self.device.write(b":READ?")
        try:
            return self.device.read_float()
        except ValueError:
            return self.fetch()

    def measure(self, function: Function) -> float | list[float] | None:
        """Configure `function` and return a single reading (:MEAS?) as a float.

        Configures like `configure`: all settings of `function` return to the *RST
        defaults and `continuous` is switched off, the meter is idle afterwards. Takes
        up to about 4 s (VoltageAC). 9.9e37 means overflow (e.g. an open input for
        resistance), Frequency and Period return 0 without a signal. Falls back to
        `fetch()` if the response can't be parsed.
        """
        self._info("measure %s", function.name)
        self.device.write(f":MEAS:{function.value}?")
        try:
            return self.device.read_float()
        except ValueError:
            return self.fetch()

    # CALCulate subsystem
    class CALC1Format(Enum):
        NONE = "NONE"
        MXB = "MXB"
        Percent = "PERC"

    class CALC2Format(Enum):
        NONE = "NONE"
        Mean = "MEAN"
        StandardDeviation = "SDEV"
        Max = "MAX"
        Min = "MIN"

    def calculate_format(
        self,
        calc: int,
        form: Optional[CALC1Format | CALC2Format] = None,
    ) -> CALC1Format | CALC2Format:
        """Set or query the math format of calculate subsystem `calc` (1 or 2).

        Queries the current value if `form` is None, otherwise sets it. Returns the
        queried value or the value passed in. Use a `CALC1Format` member (NONE, MXB,
        Percent) for calc 1, a `CALC2Format` member (NONE, Mean, StandardDeviation, Max,
        Min) for calc 2.
        """
        self._assert_calc(calc, 1, 2)
        if form is None:
            self.device.write(f":CALC{calc}:FORM?")
            _format = self.CALC1Format if calc == 1 else self.CALC2Format
            form = _format(self.device.readline())
        else:
            valid = self.CALC1Format if calc == 1 else self.CALC2Format
            try:
                # NONE of the other enum is accepted as well
                form = valid(form.value)
            except ValueError:
                raise ValueError(
                    f"{form.name} is not a format of CALC{calc}, valid: "
                    f"{[f.name for f in valid]}"
                ) from None
            self.device.write(f":CALC{calc}:FORM {form.value}")
        self._info("calculate %d format %s", calc, form.name)
        return form

    def calculate_state(self, calc: int, state: Optional[bool] = None) -> bool:
        """Enable/disable or query calculate subsystem `calc` (1 or 2).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_calc(calc, 1, 2)
        if state is None:
            self.device.write(f":CALC{calc}:STAT?")
            state = self.device.read_bool()
        else:
            self.device.write(f":CALC{calc}:STAT {int(state)}")
        self._info("calculate %d state %s", calc, state)
        return state

    def calculate_data(self, calc: int) -> float | list[float] | None:
        """Return the result of calculate subsystem `calc` (1 or 2) as a float, or None
        if it can't be parsed.

        CALC1 is the mx+b or percent result of the last reading (the plain reading while
        `calculate_state(1)` is off), CALC2 the statistic of the buffer after
        `calculate_immediate(2)` (9.91e37 if none was computed).
        """
        self._assert_calc(calc, 1, 2)
        self.device.write(f":CALC{calc}:DATA?")
        self._info("calculate %d data", calc)
        try:
            return self.device.read_float()
        except ValueError:
            return None

    @staticmethod
    def _assert_calc(calc: int, *valid: int):
        # the instrument doesn't answer queries a calculate subsystem doesn't have
        if calc not in valid:
            raise ValueError(f"not available for CALC{calc}, valid: {list(valid)}")

    def calculate_immediate(self, calc: int, read: bool = False) -> Optional[float]:
        """Recalculate calculate subsystem `calc` (e.g. CALC2 statistics on buffer
        data).

        `calc` is 2 or 3; for 3 it does the same as `calculate_limit_immediate`. If
        `read` is True (CALC2 only), also returns the result as a float; otherwise
        returns None.
        """
        self._assert_calc(calc, 2, *(() if read else (3,)))
        val = None
        if read:
            self.device.write(f":CALC{calc}:IMM?")
            val = self.device.read_float()
        else:
            self.device.write(f":CALC{calc}:IMM")
        self._info("calculate %s immediate %s", calc, val)
        return val

    # KMATH
    def calculate_kmath_factors(
        self,
        calc: int,
        m: Optional[float] = None,
        b: Optional[float] = None,
    ) -> tuple[float, float]:
        """Set or query the mx+b scale factor `m` and offset `b` of calculate subsystem
        `calc` (must be 1).

        Both -100e6 to 100e6. Each of `m`/`b` is queried if None, otherwise set; they
        are sent separately, so if one value is rejected the other one is still set.
        Returns the tuple (m, b).
        """
        self._assert_calc(calc, 1)
        if m is None:
            self.device.write(f":CALC{calc}:KMAT:MMF?")
            m = self.device.read_float()
        else:
            self.device.write(f":CALC{calc}:KMAT:MMF {m}")

        if b is None:
            self.device.write(f":CALC{calc}:KMAT:MBF?")
            b = self.device.read_float()
        else:
            self.device.write(f":CALC{calc}:KMAT:MBF {b}")

        self._info("calculate %s mx+b factors: %gx+%g", calc, m, b)
        return m, b

    def calculate_kmath_units(self, calc: int, unit: Optional[str] = None) -> str:
        """Set or query the mx+b unit name of calculate subsystem `calc` (must be 1).

        Queries the current value if `unit` is None, otherwise sets it. Returns the
        queried value or the value passed in. `unit` must be exactly 3 letters (A-Z,
        lower case is kept); digits, blanks and other characters are rejected (-224).
        """
        self._assert_calc(calc, 1)
        if unit is None:
            self.device.write(f":CALC{calc}:KMAT:MUN?")
            unit = self.device.read_string()
        else:
            if len(unit) != 3:
                raise ValueError(f"Unit must be 3 characters: {unit}")
            self.device.write(f':CALC{calc}:KMAT:MUN "{unit}"')
        self._info("calculate %s unit %s", calc, unit)
        return unit

    def calculate_kmath_percent(
        self, calc: int, target: Optional[float] = None
    ) -> float:
        """Set or query the target value of the percent calculation of `calc` (must be
        1).

        The result is (reading - target) / target * 100 %. -100e6 to 100e6, 0 is
        rejected (-220).

        Queries the current value if `target` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_calc(calc, 1)
        if target is None:
            self.device.write(f":CALC{calc}:KMAT:PERC?")
            target = self.device.read_float()
        else:
            self.device.write(f":CALC{calc}:KMAT:PERC {target}")
        self._info("calculate %s percentage target %g", calc, target)
        return target

    def calculate_kmath_acquire(self, calc: int):
        """Use the current input reading as the percent calculation target of `calc`."""
        self._assert_calc(calc, 1)
        self._info("calculate %s acquire percentage target", calc)
        self.device.write(f":CALC{calc}:KMAT:PERC:ACQ")

    # LIMITS
    def calculate_limits(
        self,
        calc: int,
        lower: Optional[float] = None,
        upper: Optional[float] = None,
    ) -> tuple[float, float]:
        """Set or query the lower and upper limits of calculate subsystem `calc` (must
        be 3).

        In the unit of the function, -100e6 to 100e6; the meter doesn't check that lower
        is below upper. Each of `lower`/`upper` is queried if None, otherwise set; they
        are sent separately, so if one value is rejected the other one is still set.
        Returns the tuple (lower, upper).
        """
        self._assert_calc(calc, 3)
        if lower is None:
            self.device.write(f":CALC{calc}:LIM:LOW?")
            lower = self.device.read_float()
        else:
            self.device.write(f":CALC{calc}:LIM:LOW {lower}")

        if upper is None:
            self.device.write(f":CALC{calc}:LIM:UPP?")
            upper = self.device.read_float()
        else:
            self.device.write(f":CALC{calc}:LIM:UPP {upper}")

        self._info("calculate %s limits: lower: %g, upper: %g", calc, lower, upper)
        return lower, upper

    def calculate_limit_state(self, calc: int, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the limit test of calculate subsystem `calc`.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_calc(calc, 3)
        if state is None:
            self.device.write(f":CALC{calc}:LIM:STAT?")
            state = self.device.read_bool()
        else:
            self.device.write(f":CALC{calc}:LIM:STAT {int(state)}")
        self._info("calculate %d limit state %s", calc, state)
        return state

    def calculate_limit_fail(self, calc: int) -> bool:
        """Return True if the limit test of calculate subsystem `calc` (3) failed."""
        # the manual documents 1 as passed, the instrument returns 1 on failure
        self._assert_calc(calc, 3)
        self._info("calculate %s fail?", calc)
        self.device.write(f":CALC{calc}:LIM:FAIL?")
        return self.device.read_bool()

    def calculate_limit_clear(self, calc: int):
        """Clear the latched limit test failure of calculate subsystem `calc`."""
        self._assert_calc(calc, 3)
        self._info("calculate %s clear", calc)
        self.device.write(f":CALC{calc}:LIM:CLE")

    def calculate_limit_clear_auto(
        self, calc: int, state: Optional[bool] = None
    ) -> bool:
        """Enable/disable or query automatic clearing of the limit test failure of
        `calc`.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_calc(calc, 3)
        if state is None:
            self.device.write(f":CALC{calc}:LIM:CLE:AUTO?")
            state = self.device.read_bool()
        else:
            self.device.write(f":CALC{calc}:LIM:CLE:AUTO {int(state)}")
        self._info("calculate %s auto clear %s", calc, state)
        return state

    def calculate_limit_immediate(self, calc: int):
        """Re-run the limit test of calculate subsystem `calc` (must be 3) on the
        current data.

        A passed re-run doesn't clear a failure that was latched before, use
        `calculate_limit_clear`.
        """
        self._assert_calc(calc, 3)
        self._info("calculate %s limit immediate", calc)
        self.device.write(f":CALC{calc}:IMM")

    # DISPlay subsystem
    def display(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the front panel display.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":DISP:ENAB?")
            state = self.device.read_bool()
        else:
            self.device.write(f":DISP:ENAB {int(state)}")
        self._info("display %s", state)
        return state

    def display_text(self, data: Optional[str] = None) -> str:
        """Set or query the custom display text message.

        `data` is at most 12 ASCII characters without double quotes; enable it with
        `text_state(True)`.

        Queries the current value if `data` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if data is None:
            self.device.write(b":DISP:TEXT:DATA?")
            data = self.device.read_string()
        else:
            if len(data) > 12:
                raise ValueError(f"text too long (max 12 characters, got {len(data)})")
            if not data.isascii() or '"' in data:
                raise ValueError(f"only ASCII characters without '\"' (got {data!r})")
            self.device.write(f':DISP:TEXT:DATA "{data}"')
        self._info("text: %s", data)
        return data

    def text_state(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query display of the custom text message.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":DISP:TEXT:STAT?")
            state = self.device.read_bool()
        else:
            self.device.write(f":DISP:TEXT:STAT {int(state)}")
        self._info("text %s", state)
        return state

    # FORMat subsystem
    # :FORMat[:DATA] <type> -> ASCII only with RS-232
    # :FORMat:BORDer <name> -> ignored for ASCII

    class FormatElements(Flag):
        Reading = 1
        Channel = 2
        Unit = 4

        def to_elements(self):
            """Return the comma separated :FORM:ELEM element list for this flag."""
            cls = type(self)
            names = {cls.Reading: "READ", cls.Channel: "CHAN", cls.Unit: "UNIT"}
            return ",".join(name for flag, name in names.items() if flag in self)

        @classmethod
        def from_elements(cls, val):
            """Create a FormatElements flag from a :FORM:ELEM response string."""
            reading = cls.Reading if "READ" in val else cls(0)
            channel = cls.Channel if "CHAN" in val else cls(0)
            unit = cls.Unit if "UNIT" in val else cls(0)
            return cls(reading | channel | unit)

    def format_elements(
        self, elements: Optional[FormatElements] = None
    ) -> FormatElements:
        """Set or query which data elements (reading, channel, unit) are returned with
        readings.

        Queries the current value if `elements` is None, otherwise sets it. Returns the
        queried value or the value passed in. `elements` is a
        `Keithley2000.FormatElements` flag combination. With Unit `read`, `fetch` and
        `data` can't parse the reading and return None, with Channel they also return
        the channel number.
        """
        if elements is None:
            self.device.write(b":FORM:ELEM?")
            elements = self.FormatElements.from_elements(self.device.readline())
        else:
            if not elements:
                raise ValueError("at least one element is needed")
            self.device.write(f":FORM:ELEM {elements.to_elements()}")
        self._info("format elements: %s", elements.name)
        return elements

    # ROUTe subsystem
    @staticmethod
    def _assert_channels(channels: list[int], last: int):
        if not channels:
            raise ValueError("at least one channel is needed")
        for channel in channels:
            if not 1 <= channel <= last:
                raise ValueError(f"1 <= channel <= {last} (got {channel})")

    def route_close(self, channel: int):
        """Close scanner card `channel` and open all others.

        1-10 in 2-wire functions; in FResistance 1-5, which closes the pair `channel`
        and `channel` + 5 (6-10 give -221 Settings conflict). Not possible while a scan
        is selected (`route_select`, -221). Query with `route_state`.
        """
        self._assert_channels([channel], 10)
        self._info("route close %d", channel)
        self.device.write(f":ROUT:CLOS (@{channel})")

    @staticmethod
    def _parse_channels(response: str) -> list[int]:
        """Parse a channel list like "(@1,3:5)" into [1, 3, 4, 5]."""
        channels = []
        for item in response.strip().removeprefix("(@").removesuffix(")").split(","):
            if item:
                first, _, last = item.partition(":")
                channels.extend(range(int(first), int(last or first) + 1))
        return channels

    def route_state(self) -> list[int]:
        """Return the channel closed with `route_close` as a list (empty if none).

        Shows only the first channel of a 4-wire pair, not the channels closed with
        `route_multi_close`, and after a scan possibly a stale number;
        `route_multi_state` lists all closed relays.
        """
        self._info("route state?")
        self.device.write(b":ROUT:CLOS:STAT?")
        return self._parse_channels(self.device.readline())

    def route_open_all(self):
        """Open channels 1-10 of the scanner card and set `route_select` to NONE.

        Channel 11 (the 2-pole/4-pole relay) is not changed.
        """
        self._info("route open all")
        self.device.write(b":ROUT:OPEN:ALL")

    def route_multi_close(self, channels: list[int]):
        """Close `channels` (1-11) in addition to those already closed.

        Several inputs can be connected at once this way. Channel 11 is the
        2-pole/4-pole relay: closed = 2-pole (normal operation), open = 4-pole. Channels
        closed this way are reported by `route_multi_state`, not by `route_state`.
        """
        self._assert_channels(channels, 11)
        self._info("route multiple close %s", channels)
        self.device.write(f':ROUT:MULT:CLOS (@{",".join(str(x) for x in channels)})')

    def route_multi_state(self) -> list[int]:
        """Return all closed channels of the scanner card.

        Includes the paired channel in 4-wire mode and 11 (the 2-pole relay, closed in
        normal operation).
        """
        self._info("route multiple state?")
        self.device.write(b":ROUT:MULT:CLOS:STAT?")
        return self._parse_channels(self.device.readline())

    def route_multi_open(self, channels: list[int]):
        """Open `channels` (1-11), the others stay as they are.

        Opening 11 selects the 4-pole mode.
        """
        self._assert_channels(channels, 11)
        self._info("route multiple open %s", channels)
        self.device.write(f':ROUT:MULT:OPEN (@{",".join(str(x) for x in channels)})')

    class Route(Enum):
        NONE = "NONE"
        Internal = "INT"
        External = "EXT"

    def route_scan(
        self, route: Route, channels: Optional[list[int]] = None
    ) -> list[int]:
        """Set or query the scan list `channels` for the internal or external scan.

        The channels must be consecutive and ascending, e.g. [2, 3, 4] (otherwise -260
        Expression error): 1-10 for Internal, 1-800 for External. Setting the list
        doesn't start the scan, see `route_select`.

        Queries the current value if `channels` is None, otherwise sets it. Returns the
        queried value or the value passed in. `route` must be
        `Keithley2000.Route.Internal` or `Route.External`.
        """
        if route is self.Route.NONE:
            raise ValueError("scan route must be Internal or External")
        if channels is None:
            self.device.write(f":ROUT:SCAN:{route.value}?")
            channels = self._parse_channels(self.device.readline())
        else:
            self.device.write(
                f':ROUT:SCAN:{route.value} (@{",".join(str(x) for x in channels)})'
            )
        self._info("route %s scan list %s", route.name, channels)
        return channels

    def route_select(self, route: Optional[Route] = None) -> Route:
        """Select or query the scan operation (none, internal or external).

        Internal steps through the `route_scan` list of the scanner card, one channel
        per reading, at once if `continuous` is on; External counts the channels of an
        external switch system. NONE stops scanning, but the last channel stays closed
        (use `route_open_all`). While a scan is selected `route_close` fails with -221.
        Add Channel to `format_elements` to get the channel with each reading.

        Queries the current value if `route` is None, otherwise sets it. Returns the
        queried value or the value passed in. `route` is a `Keithley2000.Route` member.
        """
        if route is None:
            self.device.write(b":ROUT:SCAN:LSEL?")
            route = self.Route(self.device.readline())
        else:
            self.device.write(f":ROUT:SCAN:LSEL {route.value}")
        self._info("route selected: %s", route.name)
        return route

    # SENSe subsystem
    def function(self, function: Optional[Function] = None) -> Function:
        """Select or query the active measurement function (:FUNC).

        Unlike `configure` all settings (range, NPLC, filter, `continuous`, trigger
        count) are kept. Takes up to 1 s (relays).

        Queries the current value if `function` is None, otherwise sets it. Returns the
        queried value or the value passed in. `function` is a `Keithley2000.Function`
        member.
        """
        if function is None:
            self.device.write(b":FUNC?")
            function = self.Function(self.device.readline()[1:-1])
        else:
            self.device.write(f":FUNC '{function.value}'")
        self._info("selected function: %s", function.name)
        return function

    def data(self) -> float | list[float] | None:
        """Return the last reading (:DATA?) as a float, or None if it can't be parsed.

        Never waits and never fails for lack of a reading, so the value may be older
        than the present configuration (e.g. still a voltage after switching to
        Resistance). Returns the raw reading, before CALC1 math (unlike `fetch`). With
        Unit in `format_elements` it returns None, with Channel [reading, channel].
        """
        self._info("data")
        self.device.write(b":DATA?")
        try:
            return self.device.read_float()
        except ValueError:
            return None

    def hold_window(self, window: Optional[float] = None) -> float:
        """Set or query the hold window in percent (0.01-20, default 1) of the seed
        reading.

        See `hold_state`.

        Queries the current value if `window` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if window is None:
            self.device.write(b":HOLD:WIND?")
            window = self.device.read_float()
        else:
            if not 0.01 <= window <= 20:
                raise ValueError(f"0.01 <= window <= 20 (got {window})")
            self.device.write(f":HOLD:WIND {window}")
        self._info("hold window: %g", window)
        return window

    def hold_count(self, count: Optional[int] = None) -> int:
        """Set or query the hold count (2-100, default 5).

        The number of readings that must be within `hold_window` of the seed reading,
        see `hold_state`.

        Queries the current value if `count` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if count is None:
            self.device.write(b":HOLD:COUN?")
            count = self.device.read_int()
        else:
            if not 2 <= count <= 100:
                raise ValueError(f"2 <= count <= 100 (got {count})")
            self.device.write(f":HOLD:COUN {count}")
        self._info("hold count: %d", count)
        return count

    def hold_state(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the hold feature.

        With hold on a reading is only released after `hold_count` consecutive
        readings are within `hold_window` percent of the first one. `fetch` waits for
        such a reading: with an unstable input it never returns and the meter answers
        nothing until `scpi_write("\\x03")` (Ctrl-C) is sent, then `disconnect`.
        `data` returns the last released reading without waiting.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":HOLD:STAT?")
            state = self.device.read_bool()
        else:
            self.device.write(f":HOLD:STAT {int(state)}")
        self._info("hold state: %s", state)
        return state

    def _assert_function(self, function: Function, valid: frozenset, what: str):
        if function not in valid:
            raise ValueError(
                f"{what} is not available for {function.name}, only for "
                + ", ".join(f.name for f in self.Function if f in valid)
            )

    def range(self, function: Function, upper: Optional[float] = None) -> float:
        """Set or query the range of `function` by the expected maximum reading.

        The meter selects the lowest range that covers `upper` and switches `autorange`
        off; query again to see the range in use. Voltage 0.1-1000 V (the top range
        reads 1010), VoltageAC 0.1-750 V (757.5), Current 0.01-3 A (3.1), CurrentAC 1 or
        3 A (3.1), Resistance and FResistance 100 Ohm-100 MOhm (120e6). Larger and
        negative values are rejected (-222). Only for these six functions; Frequency and
        Period have `threshold`, Diode has `diode_current`.

        Queries the current value if `upper` is None, otherwise sets it. Returns the
        queried value or the value passed in. `function` is a `Keithley2000.Function`
        member.
        """
        self._assert_function(function, self.RANGE_FUNCTIONS, "range")
        if upper is None:
            self.device.write(f":{function.value}:RANG?")
            upper = self.device.read_float()
        else:
            self.device.write(f":{function.value}:RANG {upper}")
        self._info("range %s upper limit: %g", function.name, upper)
        return upper

    def autorange(self, function: Function, state: Optional[bool] = None) -> bool:
        """Enable/disable or query autoranging for `function`.

        Only for Current, CurrentAC, Voltage, VoltageAC, Resistance and FResistance.
        Setting a `range` switches it off.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, self.RANGE_FUNCTIONS, "autorange")
        if state is None:
            self.device.write(f":{function.value}:RANG:AUTO?")
            state = self.device.read_bool()
        else:
            self.device.write(f":{function.value}:RANG:AUTO {int(state)}")
        self._info("autorange %s state: %s", function.name, state)
        return state

    def reference(self, function: Function, state: Optional[bool] = None) -> bool:
        """Enable/disable or query relative (REL) mode for `function`.

        While on, `reference_value` is subtracted from each reading (also from `fetch`
        and `data`). Not for Diode and Continuity.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, self.REFERENCE_FUNCTIONS, "relative mode")
        if state is None:
            self.device.write(f":{function.value}:REF:STAT?")
            state = self.device.read_bool()
        else:
            self.device.write(f":{function.value}:REF:STAT {int(state)}")
        self._info("reference mode %s: %s", function.name, state)
        return state

    def reference_value(
        self, function: Function, value: Optional[float] = None
    ) -> float:
        """Set or query the relative (REL) reference value for `function`.

        In the unit of the function, within its highest range: Voltage +/-1010,
        VoltageAC +/-757.5, Current and CurrentAC +/-3.1, Resistance and FResistance
        0-120e6, Frequency 0-1.5e7, Period 0-1, Temperature about -200 to 1372; other
        values are rejected (-222). Only used while `reference` is on. Not for Diode and
        Continuity.

        Queries the current value if `value` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, self.REFERENCE_FUNCTIONS, "relative mode")
        if value is None:
            self.device.write(f":{function.value}:REF?")
            value = self.device.read_float()
        else:
            self.device.write(f":{function.value}:REF {value}")
        self._info("reference value %s: %g", function.name, value)
        return value

    def reference_acquire(self, function: Function):
        """Use the current reading as the relative (REL) reference value for `function`.

        `function` must be the active function, otherwise -200 Execution error. Doesn't
        switch relative mode on, see `reference`. Not for Diode and Continuity.
        """
        self._assert_function(function, self.REFERENCE_FUNCTIONS, "relative mode")
        self._info("acquire reference value %s", function.name)
        self.device.write(f":{function.value}:REF:ACQ")

    def digits(self, function: Function, digits: Optional[int] = None) -> int:
        """Set or query the display resolution (4-7 digits) for `function`.

        The count includes the leading half digit: 7 means 6.5 digits (default 7 for DC
        and resistance, 6 for AC and Temperature). Not for Diode and Continuity.

        Queries the current value if `digits` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, self.REFERENCE_FUNCTIONS, "digits")
        if digits is None:
            self.device.write(f":{function.value}:DIG?")
            digits = self.device.read_int()
        else:
            if not 4 <= digits <= 7:
                raise ValueError(f"4 <= digits <= 7 (got {digits})")
            self.device.write(f":{function.value}:DIG {digits}")
        self._info("digits %s: %s", function.name, digits)
        return digits

    def _assert_sense_function(self, function: Function):
        F = self.Function
        if function not in (
            F.Current,
            F.CurrentAC,
            F.Voltage,
            F.VoltageAC,
            F.Resistance,
            F.FResistance,
            F.Temperature,
        ):
            raise ValueError(f"not applicable to {function.name}")

    def nplc(self, function: Function, cycles: Optional[float] = None) -> float:
        """Set or query the integration time in power line cycles (0.01-10) for
        `function`.

        Only for DC/AC voltage and current, resistance, 4-wire resistance and
        temperature. For VoltageAC and CurrentAC it can only be set while `bandwidth` is
        300 (otherwise -221 Settings conflict); with 3 or 30 the integration time is
        fixed and the query has no meaning. Stored with a resolution of 0.01.

        Queries the current value if `cycles` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_sense_function(function)
        if cycles is None:
            self.device.write(f"{function.value}:NPLC?")
            cycles = self.device.read_float()
        else:
            if not 0.01 <= cycles <= 10:
                raise ValueError(f"0.01 <= cycles <= 10 (got {cycles})")
            self.device.write(f"{function.value}:NPLC {cycles}")
        self._info("Number of Power Line Cycles %s: %g", function.name, cycles)
        return cycles

    def average(self, function: Function, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the averaging filter for `function`.

        Only for DC/AC voltage and current, resistance, 4-wire resistance and
        temperature. Configure it with `average_type` and `average_count`.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_sense_function(function)
        if state is None:
            self.device.write(f":{function.value}:AVER:STATE?")
            state = self.device.read_bool()
        else:
            self.device.write(f":{function.value}:AVER:STATE {int(state)}")
        self._info("sense average state %s: %s", function.name, state)
        return state

    class AverageType(Enum):
        Repeat = "REP"
        Moving = "MOV"

    def average_type(
        self, function: Function, filter_type: Optional[AverageType] = None
    ) -> AverageType:
        """Set or query the averaging filter type for `function`.

        Repeat: the filter is filled again for every reading (slower, independent
        readings). Moving: each reading is averaged with the previous ones (sliding
        window). Same functions as `average`.

        Queries the current value if `filter_type` is None, otherwise sets it. Returns
        the queried value or the value passed in. `filter_type` is a
        `Keithley2000.AverageType` member.
        """
        self._assert_sense_function(function)
        if filter_type is None:
            self.device.write(f":{function.value}:AVER:TCON?")
            filter_type = self.AverageType(self.device.readline())
        else:
            self.device.write(f":{function.value}:AVER:TCON {filter_type.value}")
        self._info("sense average type %s: %s", function.name, filter_type.name)
        return filter_type

    def average_count(self, function: Function, count: Optional[int] = None) -> int:
        """Set or query the averaging filter count (1-100) for `function`.

        Same functions as `average`.

        Queries the current value if `count` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_sense_function(function)
        if count is None:
            self.device.write(f":{function.value}:AVER:COUN?")
            count = self.device.read_int()
        else:
            if not 1 <= count <= 100:
                raise ValueError(f"1 <= count <= 100 (got {count})")
            self.device.write(f":{function.value}:AVER:COUN {count}")
        self._info("sense average count %s: %d", function.name, count)
        return count

    def bandwidth(self, function: Function, bw: Optional[float] = None) -> float:
        """Set or query the AC measurement bandwidth in Hz for VoltageAC or CurrentAC.

        `bw` is the lowest signal frequency (3 to 300e3); the meter uses the filter 3 (3
        Hz-300 kHz, slow), 30 (default) or 300 (300 Hz-300 kHz, fast) at or below it,
        query to see which. VoltageAC and CurrentAC are separate settings.

        Queries the current value if `bw` is None, otherwise sets it. Returns the
        queried value or the value passed in. `function` must be `Function.VoltageAC` or
        `Function.CurrentAC`.
        """
        if function not in (self.Function.CurrentAC, self.Function.VoltageAC):
            raise ValueError(f"Bandwidth is not applicable to {function.name}")
        if bw is None:
            self.device.write(f":{function.value}:DET:BAND?")
            bw = self.device.read_float()
        else:
            self.device.write(f":{function.value}:DET:BAND {bw}")
        self._info("sense bandwidth %s: %gHz", function.name, bw)
        return bw

    def threshold(self, function: Function, voltage: Optional[float] = None) -> float:
        """Set or query the expected signal level in V (0-1010) for frequency/period.

        The meter selects the threshold range that covers it.

        Queries the current value if `voltage` is None, otherwise sets it. Returns the
        queried value or the value passed in. `function` must be `Function.Frequency` or
        `Function.Period`.
        """
        if function not in (self.Function.Period, self.Function.Frequency):
            raise ValueError(f"Threshold is not applicable to {function.name}")
        if voltage is None:
            self.device.write(f":{function.value}:THR:VOLT:RANG?")
            voltage = self.device.read_float()
        else:
            self.device.write(f":{function.value}:THR:VOLT:RANG {voltage}")
        self._info("sense threshold %s: %gV", function.name, voltage)
        return voltage

    class Thermocouple(Enum):
        J = "J"
        K = "K"
        T = "T"

    def thermocouple(self, t: Optional[Thermocouple] = None) -> Thermocouple:
        """Set or query the thermocouple type (J, K or T).

        Queries the current value if `t` is None, otherwise sets it. Returns the queried
        value or the value passed in. `t` is a `Keithley2000.Thermocouple` member.
        """
        if t is None:
            self.device.write(b":TEMP:TC:TYPE?")
            t = self.Thermocouple(self.device.readline())
        else:
            self.device.write(f":TEMP:TC:TYPE {t.value}")
        self._info("Thermocouple type: %s", t.name)
        return t

    class ThermocoupleReference(Enum):
        Simulated = "SIM"
        Real = "REAL"

    def thermocouple_reference(
        self, ref: Optional[ThermocoupleReference] = None
    ) -> ThermocoupleReference:
        """Set or query the thermocouple reference junction type (simulated or real).

        Queries the current value if `ref` is None, otherwise sets it. Returns the
        queried value or the value passed in. `ref` is a
        `Keithley2000.ThermocoupleReference` member.
        """
        if ref is None:
            self.device.write(b":TEMP:TC:RJUN:RSEL?")
            ref = self.ThermocoupleReference(self.device.readline())
        else:
            self.device.write(f":TEMP:TC:RJUN:RSEL {ref.value}")
        self._info("Thermocouple reference: %s", ref.name)
        return ref

    def thermocouple_simulated_reference(self, temp: Optional[float] = None) -> float:
        """Set or query the simulated reference junction temperature.

        In the current temperature unit: 0-50 °C, 32-122 °F or 273-323 K (default 23
        °C).

        Queries the current value if `temp` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if temp is None:
            self.device.write(b":TEMP:TC:RJUN:SIM?")
            temp = self.device.read_float()
        else:
            self.device.write(f":TEMP:TC:RJUN:SIM {temp}")
        self._info("Thermocouple Simulated reference temperature %g", temp)
        return temp

    def thermocouple_real_reference(
        self,
        coeff: Optional[float] = None,
        offset: Optional[float] = None,
    ) -> tuple[float, float]:
        """Set or query the temperature coefficient and offset of a real reference
        junction.

        `coeff` in V/°C (the manual says °C/V), -0.09999 to 0.09999, default 2e-4;
        `offset` is the voltage at 0 °C in V, -0.09999 to 0.09999, default 0.05463. Each
        of `coeff`/`offset` is queried if None, otherwise set. Returns the tuple (coeff,
        offset).
        """
        if coeff is None:
            self.device.write(b":TEMP:TC:RJUN:REAL:TCO?")
            coeff = self.device.read_float()
        else:
            self.device.write(f":TEMP:TC:RJUN:REAL:TCO {coeff}")

        if offset is None:
            self.device.write(b":TEMP:TC:RJUN:REAL:OFFSET?")
            offset = self.device.read_float()
        else:
            self.device.write(f":TEMP:TC:RJUN:REAL:OFFSET {offset}")

        self._info("Thermocouple Real coefficient: %g, offset: %g", coeff, offset)
        return coeff, offset

    def diode_current(self, current: Optional[float] = None) -> float:
        """Set or query the diode test current range in A: 1e-5, 1e-4 or 1e-3 (default).

        Another value from 0 to 1e-3 selects the next higher range.

        Queries the current value if `current` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if current is None:
            self.device.write(b":DIOD:CURR:RANG?")
            current = self.device.read_float()
        else:
            if not 0 <= current <= 1e-3:
                raise ValueError(f"0 <= current <= 1e-3 (got {current})")
            self.device.write(f":DIOD:CURR:RANG {current}")
        self._info("sense diode current: %g", current)
        return current

    def continuity_threshold(self, threshold: Optional[float] = None) -> float:
        """Set or query the continuity threshold resistance in Ohm (1-1000).

        Queries the current value if `threshold` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if threshold is None:
            self.device.write(b":CONT:THR?")
            threshold = self.device.read_float()
        else:
            if not 1 <= threshold <= 1000:
                raise ValueError(f"1 <= threshold <= 1000 (got {threshold})")
            self.device.write(f":CONT:THR {threshold}")
        self._info("sense continuity threshold: %g", threshold)
        return threshold

    # STATus subsystem
    class MeasurementRegister(IntFlag):
        ReadingOverflow = 1
        LowLimit = 2
        HighLimit = 4
        ReadingAvailable = 32
        BufferAvailable = 128
        BufferHalfFull = 256
        BufferFull = 512

    class QuestionableRegister(IntFlag):
        Temperature = 16
        Calibration = 256
        Warning = 16384

    class OperationRegister(IntFlag):
        Measuring = 16
        Triggering = 32
        Idle = 1024

    StatusValue = MeasurementRegister | QuestionableRegister | OperationRegister

    class Register(Enum):
        Measurement = ("MEAS", "MeasurementRegister")
        Questionable = ("QUES", "QuestionableRegister")
        Operation = ("OPER", "OperationRegister")

        def get_type(self, other):
            """Return the IntFlag register class for this register from `other`."""
            return getattr(other, self.value[1])

    def status_register_event(self, register: Register) -> StatusValue:
        """Read (and clear) the event register of `register`.

        `register` is a `Keithley2000.Register` member; returns the matching IntFlag
        value.
        """
        self.device.write(f":STAT:{register.value[0]}?")
        value = register.get_type(self)(self.device.read_int())
        self._info("register %s value: %s", register.name, value)
        return value

    def status_register_enable(
        self, register: Register, value: Optional[int | StatusValue] = None
    ) -> StatusValue:
        """Set or query the enable mask of status `register`.

        Queries the current value if `value` is None, otherwise sets it. Returns the
        queried value or the value passed in. `register` is a `Keithley2000.Register`
        member; `value` is an int or flags of the matching register
        (`MeasurementRegister`, `QuestionableRegister` or `OperationRegister`), the
        result is always the flags.
        """
        flags = register.get_type(self)
        if value is None:
            self.device.write(f":STAT:{register.value[0]}:ENAB?")
            value = flags(self.device.read_int())
        else:
            if isinstance(value, IntFlag) and not isinstance(value, flags):
                raise ValueError(
                    f"{register.name} needs {flags.__name__} flags, "
                    f"valid: {[f.name for f in flags]}"
                )
            self.device.write(f":STAT:{register.value[0]}:ENAB {int(value)}")
            value = register.get_type(self)(value)
        self._info("enable register %s value: %s", register.name, value)
        return value

    def status_register_condition(self, register: Register) -> StatusValue:
        """Return the condition register of `register` as the matching IntFlag value."""
        self.device.write(f":STAT:{register.value[0]}:COND?")
        value = register.get_type(self)(self.device.read_int())
        self._info("condition register %s value: %s", register.name, value)
        return value

    def status_preset(self):
        """Reset the status enable registers to their preset values.

        Also restores the default error queue lists (see `status_queue_enable`).
        """
        self._info("status preset")
        self.device.write(b":STAT:PRES")

    def status_queue_next(self) -> tuple[int, str]:
        """Return the next (code, message) from the error/status queue."""
        self._info("status queue next?")
        self.device.write(b":STAT:QUE?")
        return self._parse_error(self.device.readline())

    def status_queue_clear(self):
        """Clear all messages from the error queue (:STAT:QUE:CLE, same as
        `system_clear`).
        """
        self._info("status queue clear")
        self.device.write(b":STAT:QUE:CLE")

    @staticmethod
    def _parse_numlist(response: str) -> list[int | str]:
        """Parse a list like "(-440:-222,-110)" into ["-440:-222", -110]."""
        items = [x.strip() for x in response.strip().strip("()").split(",")]
        return [x if ":" in x else int(x) for x in items if x]

    def status_queue_enable(
        self, errors: Optional[list[int | str]] = None
    ) -> list[int | str]:
        """Set or query the list of message codes enabled for the error queue.

        Ranges of codes are strings like "-440:-222". Setting replaces the whole list,
        codes that aren't in it are no longer reported. Queries the current value if
        `errors` is None, otherwise sets it. Returns the queried value or the value
        passed in.
        """
        if errors is None:
            self.device.write(b":STAT:QUE:ENAB?")
            errors = self._parse_numlist(self.device.readline())
        else:
            self.device.write(f':STAT:QUE:ENAB ({",".join(str(x) for x in errors)})')
        self._info("status queue enabled errors: %s", errors)
        return errors

    def status_queue_disable(
        self, errors: Optional[list[int | str]] = None
    ) -> list[int | str]:
        """Set or query the list of message codes disabled for the error queue.

        Ranges of codes are strings like "-440:-222". Queries the current value if
        `errors` is None, otherwise sets it. Returns the queried value or the value
        passed in.
        """
        if errors is None:
            self.device.write(b":STAT:QUE:DIS?")
            errors = self._parse_numlist(self.device.readline())
        else:
            self.device.write(f':STAT:QUE:DIS ({",".join(str(x) for x in errors)})')
        self._info("status queue disabled errors: %s", errors)
        return errors

    # SYSTem subsystem
    def system_beep(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the beeper.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":SYST:BEEP:STAT?")
            state = self.device.read_bool()
        else:
            self.device.write(f":SYST:BEEP:STAT {int(state)}")
        self._info("beep %s", state)
        return state

    def system_preset(self):
        """Return the instrument to the front panel defaults (:SYST:PRES).

        The meter measures continuously (`continuous` on, trigger count infinite) with
        the filter on (Moving, 10). `reset` gives one-shot mode instead.
        """
        self._info("preset")
        self.device.write(":SYST:PRES")

    def reset(self):
        """Reset the instrument to the *RST defaults.

        One-shot mode: `continuous` off, trigger count 1, filter off. Use
        `system_preset` for the front panel defaults (continuous measuring).
        """
        super().reset()

    def system_keyclick(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the front panel key click.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":SYST:KCL?")
            state = self.device.read_bool()
        else:
            self.device.write(f":SYST:KCL {int(state)}")
        self._info("keyclick %s", state)
        return state

    class PowerOnDefault(Enum):
        Reset = "RST"
        Presets = "PRES"
        Save = "SAV0"

    def system_power_on_defaults(
        self, default: Optional[PowerOnDefault] = None
    ) -> PowerOnDefault:
        """Set or query the power-on setup.

        Reset: the *RST defaults (see `reset`), Presets: the `system_preset` defaults,
        Save: the setup stored with *SAV 0 (front panel SAVE, or `scpi_write("*SAV
        0")`).

        Queries the current value if `default` is None, otherwise sets it. Returns the
        queried value or the value passed in. `default` is a
        `Keithley2000.PowerOnDefault` member.
        """
        if default is None:
            self.device.write(b":SYST:POS?")
            default = self.PowerOnDefault(self.device.readline())
        else:
            self.device.write(f":SYST:POS {default.value}")
        self._info("power on defaults: %s", default.name)
        return default

    def system_front_switch(self) -> bool:
        """Return True if the front inputs are selected, False for the rear inputs."""
        self.device.write(b":SYST:FRSW?")
        val = self.device.read_bool()
        self._info("front panel switch: %s", val)
        return val

    def system_version(self) -> str:
        """Return the SCPI version string of the instrument."""
        self.device.write(b":SYST:VERS?")
        ver = self.device.readline()
        self._info("version: %s", ver)
        return ver

    def system_autozero(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query autozero.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":SYST:AZER:STAT?")
            state = self.device.read_bool()
        else:
            self.device.write(f":SYST:AZER:STAT {int(state)}")
        self._info("autozero %s", state)
        return state

    def system_clear(self):
        """Clear all messages from the error queue (:SYST:CLE, same as
        `status_queue_clear`).
        """
        self._info("system clear")
        self.device.write(b":SYST:CLE")

    def system_key(self, key: int | str):
        """Simulate pressing a front panel key given by key code or name.

        Names: SHIFT, DCV, ACV, DCI, ACI, R2/Ω2, R4/Ω4, FREQ, RANGE_UP, AUTO,
        RANGE_DOWN, ENTER, RIGHT, TEMP,
        LOCAL, EX_TRIG, TRIG, STORE, RECALL, FILTER, REL, LEFT, OPEN, CLOSE, STEP, SCAN,
        DIGITS, RATE, EXIT.
        """
        self._info("key %s", key)

        if isinstance(key, str):
            keys = {
                "SHIFT": 1,
                "DCV": 2,
                "ACV": 3,
                "DCI": 4,
                "ACI": 5,
                "R2": 6,
                "Ω2": 6,
                "R4": 7,
                "Ω4": 7,
                "FREQ": 8,
                "RANGE_UP": 11,
                "AUTO": 12,
                "RANGE_DOWN": 13,
                "ENTER": 14,
                "RIGHT": 15,
                "TEMP": 16,
                "LOCAL": 17,
                "EX_TRIG": 18,
                "TRIG": 19,
                "STORE": 20,
                "RECALL": 21,
                "FILTER": 22,
                "REL": 23,
                "LEFT": 24,
                "OPEN": 26,
                "CLOSE": 27,
                "STEP": 28,
                "SCAN": 29,
                "DIGITS": 30,
                "RATE": 31,
                "EXIT": 32,
            }
            if key not in keys:
                raise ValueError(f"invalid key {key!r}, valid: {', '.join(keys)}")
            key = keys[key]

        self.device.write(f":SYST:KEY {int(key)}")

    def system_local(self):
        """Put the instrument in local (front panel) mode."""
        self._info("system local")
        self.device.write(b":SYST:LOC")

    def system_remote(self):
        """Put the instrument in remote mode."""
        self._info("system remote")
        self.device.write(b":SYST:REM")

    def system_lock(self):
        """Put the instrument in remote mode with the front panel keys locked out."""
        self._info("system lock keys")
        self.device.write(b":SYST:RWL")

    def system_line_frequency(self) -> float:
        """Return the power line frequency in Hz."""
        self.device.write(b":SYST:LFR?")
        freq = self.device.read_float()
        self._info("Line Frequency %s", freq)
        return freq

    # TRACE subsystem
    def trace_clear(self):
        """Clear the reading buffer."""
        self._info("trace clear")
        self.device.write(b":TRAC:CLE")

    def trace_free(self) -> list[int]:
        """Return the buffer memory status as a list [bytes available, bytes used]."""
        self._info("trace free?")
        self.device.write(b":TRAC:FREE?")
        return [int(x) for x in self.device.readline().split(",")]

    def trace_points(self, points: Optional[int] = None) -> int:
        """Set or query the reading buffer size (2-1024 readings).

        Queries the current value if `points` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if points is None:
            self.device.write(b":TRAC:POIN?")
            points = self.device.read_int()
        else:
            if not 2 <= points <= 1024:
                raise ValueError(f"2 <= points <= 1024 (got {points})")
            self.device.write(f":TRAC:POIN {points}")
        self._info("trace points %d", points)
        return points

    class Feed(Enum):
        Sense = "SENS"
        Calculate = "CALC"
        NONE = "NONE"

    def trace_feed(self, feed: Optional[Feed] = None) -> Feed:
        """Set or query the source of readings stored in the buffer.

        Sense stores the raw readings, Calculate the CALC1 (mx+b or percent) results,
        NONE nothing.

        Queries the current value if `feed` is None, otherwise sets it. Returns the
        queried value or the value passed in. `feed` is a `Keithley2000.Feed` member
        (Sense, Calculate, NONE).
        """
        if feed is None:
            self.device.write(b":TRAC:FEED?")
            # the instrument answers with the numbered forms SENS1 and CALC1
            feed = self.Feed(self.device.readline().rstrip("0123456789"))
        else:
            self.device.write(f":TRAC:FEED {feed.value}")
        self._info("trace feed %s", feed.name)
        return feed

    class FeedControl(Enum):
        Never = "NEV"
        Next = "NEXT"

    def trace_feed_control(self, ctrl: Optional[FeedControl] = None) -> FeedControl:
        """Set or query buffer storage control (never or next).

        Queries the current value if `ctrl` is None, otherwise sets it. Returns the
        queried value or the value passed in. `ctrl` is a `Keithley2000.FeedControl`
        member; Next fills the buffer once.
        """
        if ctrl is None:
            self.device.write(b":TRAC:FEED:CONT?")
            ctrl = self.FeedControl(self.device.readline())
        else:
            self.device.write(f":TRAC:FEED:CONT {ctrl.value}")
        self._info("trace feed control %s", ctrl.name)
        return ctrl

    def trace_data(self, raw: bool = False) -> list[float] | str:
        """Read all readings from the buffer (`trace_points` readings).

        Returns a list of floats, or the raw string if `raw` is True or parsing fails.
        """
        self._info("trace data?")
        self.device.write(b":TRAC:DATA?")
        data = self.device.readline()
        if raw:
            return data
        try:
            return [float(x) for x in data.split(",")]
        except ValueError:
            return data

    # TRIGger subsystem
    def immediate(self):
        """Initiate one trigger cycle, taking the instrument out of idle (:INIT).

        Returns at once without a reading: get it with `fetch` (waits for it) or `data`.
        Fails with -213 "Init ignored" while `continuous` is on or a measurement is
        already armed. With trigger source Bus the meter then waits for `trigger`. For
        measurements longer than the timeout call `operation_complete(timeout)` before
        `fetch`.
        """
        self._info("trigger init")
        self.device.write(b":INIT")

    def continuous(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query continuous initiation of the trigger model.

        On (front panel and `system_preset` default): the meter measures all the time,
        `fetch` and `data` return the latest reading, `read` and `immediate` fail with
        -213 "Init ignored". Off: the meter is idle until `read` or `immediate`. Can
        only be switched on while `sample_count` is 1 (otherwise -221 Settings
        conflict).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":INIT:CONT?")
            state = self.device.read_bool()
        else:
            self.device.write(f":INIT:CONT {int(state)}")
        self._info("trigger continuous %s", state)
        return state

    def abort(self):
        """Abort the current operation and reset the trigger model to idle.

        With `continuous` on the meter leaves idle again at once and keeps measuring.
        """
        self._info("trigger abort")
        self.device.write(b":ABOR")

    def trigger_count(self, count: Optional[int] = None) -> int:
        """Set or query the trigger count (1-9999, or 0 for infinite).

        Infinite is the `system_preset` state: `read` or `immediate` then keep measuring
        until `abort`, use 1 for single measurements.

        Queries the current value if `count` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if count is None:
            self.device.write(b":TRIG:COUN?")
            # infinite is answered as +9.9e37
            value = self.device.read_float()
            count = 0 if value >= INF else int(value)
        else:
            if count == 0:
                self.device.write(b":TRIG:COUN INF")
            else:
                if not 1 <= count <= 9999:
                    raise ValueError(f"1 <= count <= 9999 (got {count})")
                self.device.write(f":TRIG:COUN {count}")
        self._info("trigger count %d", count)
        return count

    def trigger_delay(self, delay: Optional[float] = None) -> float:
        """Set or query the trigger delay in s (0-999999.999).

        Queries the current value if `delay` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if delay is None:
            self.device.write(b":TRIG:DEL?")
            delay = self.device.read_float()
        else:
            if not 0 <= delay <= 999999.999:
                raise ValueError(f"0 <= delay <= 999999.999 (got {delay})")
            self.device.write(f":TRIG:DEL {delay}")
        self._info("trigger delay %g", delay)
        return delay

    class TriggerSource(Enum):
        Immediate = "IMM"
        Timer = "TIM"
        Manual = "MAN"
        Bus = "BUS"
        External = "EXT"

    def trigger_source(self, source: Optional[TriggerSource] = None) -> TriggerSource:
        """Set or query the trigger (control) source.

        Immediate: start at once. Timer: every `trigger_timer` interval. Manual: when
        the TRIG key is pressed. Bus: when `trigger` (*TRG) is sent. External: on a
        trigger pulse at the trigger link input.

        Queries the current value if `source` is None, otherwise sets it. Returns the
        queried value or the value passed in. `source` is a `Keithley2000.TriggerSource`
        member.
        """
        if source is None:
            self.device.write(b":TRIG:SOUR?")
            source = self.TriggerSource(self.device.readline())
        else:
            self.device.write(f":TRIG:SOUR {source.value}")
        self._info("trigger source %s", source.name)
        return source

    def trigger_timer(self, interval: Optional[float] = None) -> float:
        """Set or query the timer trigger interval in s (0.001-999999.999).

        Queries the current value if `interval` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if interval is None:
            self.device.write(b":TRIG:TIM?")
            interval = self.device.read_float()
        else:
            if not 0.001 <= interval <= 999999.999:
                raise ValueError(f"0.001 <= interval <= 999999.999 (got {interval})")
            self.device.write(f":TRIG:TIM {interval:.3f}")
        self._info("trigger timer: %g", interval)
        return interval

    def trigger_signal(self):
        """Bypass the trigger control source once (software trigger)."""
        self._info("signal")
        self.device.write(b":TRIG:SIGN")

    def sample_count(self, samples: Optional[int] = None) -> int:
        """Set or query the number of readings per trigger (1-1024, default 1).

        Values above 1 need `continuous(False)`, otherwise -221 Settings conflict.
        `read` and `fetch` then return a list, and the readings are also stored in the
        buffer.

        Queries the current value if `samples` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if samples is None:
            self.device.write(b":SAMP:COUN?")
            samples = self.device.read_int()
        else:
            if not 1 <= samples <= 1024:
                raise ValueError(f"1 <= samples <= 1024 (got {samples})")
            self.device.write(f":SAMP:COUN {samples}")
        self._info("sample count %d", samples)
        return samples

    # UNIT subsystem
    class TemperatureUnit(Enum):
        Celsius = "C"
        Fahrenheit = "F"
        Kelvin = "K"

    def temperature_unit(
        self, unit: Optional[TemperatureUnit] = None
    ) -> TemperatureUnit:
        """Set or query the temperature unit (°C, °F or K).

        Queries the current value if `unit` is None, otherwise sets it. Returns the
        queried value or the value passed in. `unit` is a `Keithley2000.TemperatureUnit`
        member. It can't be changed while the buffer is storing readings (settings
        conflict), see `trace_feed_control`.
        """
        if unit is None:
            self.device.write(b":UNIT:TEMP?")
            unit = self.TemperatureUnit(self.device.readline())
        else:
            self.device.write(f":UNIT:TEMP {unit.value}")
        self._info("temperature unit: %s", unit.name)
        return unit

    class VoltageType(Enum):
        AC = "AC"
        DC = "DC"

    class VoltageUnit(Enum):
        V = "V"
        dB = "DB"
        dBm = "DBM"

    def voltage_unit(
        self, voltage_type: VoltageType, unit: Optional[VoltageUnit] = None
    ) -> VoltageUnit:
        """Set or query the reading unit (V, dB or dBm) for AC or DC voltage.

        Queries the current value if `unit` is None, otherwise sets it. Returns the
        queried value or the value passed in. `voltage_type` is a
        `Keithley2000.VoltageType`, `unit` a `Keithley2000.VoltageUnit` member.
        """
        if unit is None:
            self.device.write(f":UNIT:VOLT:{voltage_type.value}?")
            unit = self.VoltageUnit(self.device.readline())
        else:
            self.device.write(f":UNIT:VOLT:{voltage_type.value} {unit.value}")
        self._info("voltage %s unit: %s", voltage_type.name, unit.name)
        return unit

    def dB_reference(
        self, voltage_type: VoltageType, reference: Optional[float] = None
    ) -> float:
        """Set or query the dB reference voltage in V (1e-7-1000) for AC or DC voltage.

        Only used while `voltage_unit(voltage_type)` is dB. DC and AC are separate
        settings.

        Queries the current value if `reference` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if reference is None:
            self.device.write(f":UNIT:VOLT:{voltage_type.value}:DB:REF?")
            reference = self.device.read_float()
        else:
            if not 1e-7 <= reference <= 1000:
                raise ValueError(f"1e-7 <= reference <= 1000 (got {reference})")
            self.device.write(f":UNIT:VOLT:{voltage_type.value}:DB:REF {reference}")
        self._info("voltage %s dB reference: %g", voltage_type.name, reference)
        return reference

    def dBm_impedance(
        self, voltage_type: VoltageType, impedance: Optional[float] = None
    ) -> float:
        """Set or query the dBm reference impedance in Ohm (1-9999, default 75) for AC
        or DC voltage.

        Whole Ohm only, the meter rounds. Only used while `voltage_unit(voltage_type)`
        is dBm. DC and AC are separate settings.

        Queries the current value if `impedance` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if impedance is None:
            self.device.write(f":UNIT:VOLT:{voltage_type.value}:DBM:IMP?")
            impedance = self.device.read_float()
        else:
            if not 1 <= impedance <= 9999:
                raise ValueError(f"1 <= impedance <= 9999 (got {impedance})")
            self.device.write(f":UNIT:VOLT:{voltage_type.value}:DBM:IMP {impedance}")
        self._info("Voltage %s dBm impedance: %g", voltage_type.name, impedance)
        return impedance

    def continuous_reading(self) -> Iterator[float]:
        """Return an iterator; each `next()` on it returns a new `fetch()` reading."""
        # unlike a generator this can continue after an error, e.g. a timeout
        return iter(self.fetch, object())
