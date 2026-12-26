#!/usr/bin/env python
import re
import time
from dataclasses import dataclass
from enum import Enum, IntFlag
from typing import Optional

from SCPI import SCPI
from SCPI.device import Device


def _parse_number(value: str) -> float:
    """Convert a reply like "0.100V" or "41.9994V" to a float, ignoring the unit."""
    match = re.match(r"\s*([-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)", value)
    if match is None:
        raise ValueError(f"not a number: {value!r}")
    return float(match.group(1))


class DP800(SCPI):
    """Rigol DP800 series programmable DC power supply.

    Generic driver: channels 1-3 are accepted and values are not range checked.
    Use a model subclass (e.g. `DP832`) to get channel and limit validation.

    Set/query methods query the setting if its value argument is None, otherwise
    set it, and return the queried or passed value.
    `channel=None` uses the currently selected channel; passing a channel also
    selects it on the instrument (see `select`).
    """

    BAUDRATE = 9600  # default baudrate
    DEFAULT_PORT = 5555
    # s to wait after a setting command before sending the next command, a query
    # sent too early is often dropped by the instrument
    SETTLE = 0.1

    @dataclass(frozen=True)
    class Limits:
        """Rated output (`rating`) and settable maxima of a channel or range.

        A negative `voltage` marks a negative output channel.
        """

        rating: str
        voltage: float
        current: float
        ovp: float
        ocp: float

    # channel number -> Limits, empty means unknown model (no validation)
    CHANNELS: dict[int, "DP800.Limits"] = {}

    def __init__(self, device: Device | str, baudrate=BAUDRATE, **kwargs):
        kwargs.setdefault("port", self.DEFAULT_PORT)
        super().__init__(device, baudrate=baudrate, **kwargs)
        self._last_set = 0.0

    # helper methods
    def _write(self, command: str | bytes):
        """Write `command`, keeping `SETTLE` distance to the last setting command."""
        wait = self._last_set + self.SETTLE - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.device.write(command)
        if (b"?" if isinstance(command, bytes) else "?") not in command:
            self._last_set = time.monotonic()

    def _channels(self) -> list[int]:
        return sorted(self.CHANNELS) if self.CHANNELS else [1, 2, 3]

    def _assert_channel(self, channel: int):
        if channel not in self._channels():
            raise ValueError(
                f"channel must be one of {self._channels()} (got {channel})"
            )

    def _ch(self, channel: Optional[int], prefix: str = " ", suffix: str = "") -> str:
        """Return the `CH<n>` argument for `channel`, or "" if it is None."""
        if channel is None:
            return ""
        self._assert_channel(channel)
        return f"{prefix}CH{channel}{suffix}"

    def _source(self, channel: Optional[int]) -> str:
        if channel is None:
            return ""
        self._assert_channel(channel)
        return f":SOUR{channel}"

    def _assert_limit(self, channel: Optional[int], kind: str, value: float):
        """Check `value` against the `kind` limit (voltage, current, ovp, ocp).

        If `channel` is None the envelope of all channels is used.
        """
        if not self.CHANNELS:
            return
        if channel is None:
            limits = [getattr(lim, kind) for lim in self.CHANNELS.values()]
        else:
            self._assert_channel(channel)
            limits = [getattr(self.CHANNELS[channel], kind)]
        lo, hi = min(0, *limits), max(0, *limits)
        if not lo <= value <= hi:
            raise ValueError(f"{lo} <= {kind} <= {hi} (got {value})")

    @staticmethod
    def _assert_range(name: str, value, lo, hi):
        if not lo <= value <= hi:
            raise ValueError(f"{lo} <= {name} <= {hi} (got {value})")

    def _read_yes_no(self) -> bool:
        return self.device.readline() == "YES"

    def _read_on_off_none(self) -> Optional[bool]:
        """Read ON/OFF; returns None for NONE (function not supported by channel)."""
        value = self.device.readline()
        if value == "NONE":
            return None
        return value == "ON"

    def _read_float_unit(self) -> float:
        return _parse_number(self.device.readline())

    @staticmethod
    def _line(line: Optional[int], prefix: str = " ", suffix: str = "") -> str:
        """Return the `D<n>` digital I/O line argument, or "" if it is None."""
        if line is None:
            return ""
        if line not in (0, 1, 2, 3):
            raise ValueError(f"0 <= line <= 3 (got {line})")
        return f"{prefix}D{line}{suffix}"

    # IEEE-488.2 common commands
    def test(self) -> bool:
        """Run the self test (*TST?). Returns True if all boards and the fan passed."""
        self._info("self test")
        self._write(b"*TST?")
        result = self.device.readline()
        self._info("self test: %s", result)
        return all(part.endswith("PASS") for part in result.split(","))

    def options(self) -> list[str]:
        """Return the names of the installed options (*OPT?)."""
        self._write(b"*OPT?")
        options = [opt for opt in self.device.readline().split(",") if opt != "0"]
        self._info("options: %s", options)
        return options

    def save(self, location: int):
        """Save the instrument state to internal memory `location` (1-10) (*SAV)."""
        self._assert_range("location", location, 1, 10)
        self._info("save state %d", location)
        self._write(f"*SAV {location}")

    def recall(self, location: int):
        """Recall the instrument state from internal memory `location` (1-10) (*RCL).

        The location must hold a saved state (see `save`). This changes the voltage and
        current settings and possibly the output states, check `output` afterwards.
        """
        self._assert_range("location", location, 1, 10)
        self._info("recall state %d", location)
        self._write(f"*RCL {location}")

    # :ANALyzer Commands
    def analyze(self):
        """Run the analysis on the currently opened record file.

        Only while a record file is open (see `analyze_memory`, `analyze_mmemory` and
        `analyze_file`). Read the result with `analyze_result`.
        """
        self._info("execute analysis")
        self._write(b":ANAL:ANAL")

    def analyze_current_time(self, time: Optional[int] = None) -> int:
        """Set or query the current time (record point) of the analyzer in s.

        Only while a record file is open (see `analyze_memory`, `analyze_mmemory` and
        `analyze_file`). Within the start and end time of the record.

        Queries the current value if `time` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if time is None:
            self._write(b":ANAL:CURRT?")
            time = self.device.read_int()
        else:
            self._write(f":ANAL:CURRT {time}")
        self._info("analysis current time: %d", time)
        return time

    def analyze_start_time(self, time: Optional[int] = None) -> int:
        """Set or query the start time of the analyzer in s.

        Only while a record file is open (see `analyze_memory`, `analyze_mmemory` and
        `analyze_file`). Within the start and end time of the record.

        Queries the current value if `time` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if time is None:
            self._write(b":ANAL:STARTT?")
            time = self.device.read_int()
        else:
            self._write(f":ANAL:STARTT {time}")
        self._info("analysis start time: %d", time)
        return time

    def analyze_end_time(self, time: Optional[int] = None) -> int:
        """Set or query the end time of the analyzer in s.

        Only while a record file is open (see `analyze_memory`, `analyze_mmemory` and
        `analyze_file`). Within the start and end time of the record.

        Queries the current value if `time` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if time is None:
            self._write(b":ANAL:ENDT?")
            time = self.device.read_int()
        else:
            self._write(f":ANAL:ENDT {time}")
        self._info("analysis end time: %d", time)
        return time

    def analyze_file(self) -> Optional[str]:
        """Return the path of the currently opened record file, or None."""
        self._write(b":ANAL:FILE?")
        f = self.device.read_string()
        self._info("analysis file: %s", f)
        return None if f == "NULL" else f

    def analyze_memory(self, location: int):
        """Open the record file in internal memory `location` (1-10) for analysis."""
        self._assert_range("location", location, 1, 10)
        self._info("analysis open internal file %d", location)
        self._write(f":ANAL:MEM {location}")

    def analyze_mmemory(self, path: str):
        """Open the record file `path` on the external memory (D:) for analysis.

        Needs a USB memory with that file. The DP832A gives no error for a missing file
        or memory: `analyze_file` then returns `path`, but the analyzer still uses the
        data of the record opened before.
        """
        self._info("analysis open external file %s", path)
        self._write(f":ANAL:MMEM {path}")

    class AnalyzeObject(Enum):
        Voltage = "V"
        Current = "C"
        Power = "P"

    def analyze_object(self, obj: Optional[AnalyzeObject] = None) -> AnalyzeObject:
        """Set or query the analysis object (voltage, current or power).

        Only while a record file is open (see `analyze_memory`, `analyze_mmemory` and
        `analyze_file`).

        Queries the current value if `obj` is None, otherwise sets it. Returns the
        queried value or the value passed in. `obj` is a `DP800.AnalyzeObject` member.
        """
        if obj is None:
            self._write(b":ANAL:OBJ?")
            obj = self.AnalyzeObject(self.device.readline())
        else:
            self._write(f":ANAL:OBJ {obj.value}")
        self._info("analysis object: %s", obj.name)
        return obj

    @staticmethod
    def _parse_labeled(data: str) -> dict[str, float]:
        """Parse "Name:1.0V,Other:2.0A" into {"name": 1.0, "other": 2.0}."""
        result = {}
        for item in data.split(","):
            key, value = item.split(":", 1)
            result[key.strip().lower()] = _parse_number(value)
        return result

    def analyze_result(self) -> dict[str, float]:
        """Return the analysis results of `analyze` as a dict.

        The keys are the names the instrument sends, in lower case. The manual lists
        group, median, mode, average, variance, range, min, max and mean; the DP832A
        (firmware 00.01.19) only sends group, median and mean. Values in V, A or W
        depending on `analyze_object`, group is the number of records analyzed.
        """
        self._write(b":ANAL:RES?")
        values = self._parse_labeled(self.device.readline())
        self._info("analysis result: %s", values)
        return values

    def analyze_value(self, time: int) -> dict[str, float]:
        """Return the recorded voltage, current and power at `time` (s) as a dict.

        Only while a record file is open (see `analyze_memory`, `analyze_mmemory` and
        `analyze_file`). Without an open record file the instrument doesn't answer and
        the call times out. Raises ValueError for a time outside the record.
        """
        self._write(f":ANAL:VAL? {time}")
        answer = self.device.readline()
        if answer == "NULL":
            raise ValueError(f"no recorded value at {time} s (outside the record)")
        raw = self._parse_labeled(answer)
        values = {
            "voltage": raw["volt"],
            "current": raw["curr"],
            "power": raw["power"],
        }
        self._info("analysis value at %d: %s", time, values)
        return values

    # :APPLy Command
    @dataclass(frozen=True)
    class Channel:
        """Voltage/current settings of a channel as reported by :APPLy?."""

        number: Optional[int]
        voltage: float
        current: Optional[float] = None
        rating: Optional[str] = None

        @classmethod
        def from_APPL(cls, appl: str):
            """Parse "CH1:30V/3A,26.000,0.100" or "26.000,0.100"."""
            parts = appl.split(",")
            if len(parts) == 3:
                name, voltage, current = parts
                number, rating = name.split(":", 1)
                return cls(int(number[2:]), float(voltage), float(current), rating)
            voltage, current = parts
            return cls(None, float(voltage), float(current))

    def apply(
        self,
        channel: Optional[int] = None,
        voltage: Optional[float] = None,
        current: Optional[float] = None,
    ) -> Channel:
        """Set or query voltage (V) and current (A) of `channel` in one command.

        Queries the settings if `voltage` and `current` are None, otherwise sets them;
        `current` can only be set together with `voltage`. If `channel` is None the
        currently selected channel is used. Returns number, voltage, current and rating;
        number and rating are None without `channel`, and rating is None when setting.
        """
        if voltage is None and current is None:
            self._write(f":APPL?{self._ch(channel)}")
            settings = self.Channel.from_APPL(self.device.readline())
        elif voltage is None:
            raise ValueError("current can only be applied together with a voltage")
        else:
            self._assert_limit(channel, "voltage", voltage)
            args = f"{voltage}"
            if current is not None:
                self._assert_limit(channel, "current", current)
                args += f",{current}"
            self._write(f":APPL {self._ch(channel, '', ',')}{args}")
            settings = self.Channel(channel, voltage, current)
        self._info("apply %s", settings)
        return settings

    # :DELAY Commands
    # TODO: :DELAY:CYCLEs
    # TODO: :DELAY:ENDState
    # TODO: :DELAY:GROUPs
    # TODO: :DELAY:PARAmeter
    # TODO: :DELAY[:STATe]
    # TODO: :DELAY:STATe:GEN
    # TODO: :DELAY:STOP
    # TODO: :DELAY:TIME:GEN

    # :DISPlay Commands
    class DisplayMode(Enum):
        Normal = "NORMAL"
        Wave = "WAVE"
        Dial = "DIAL"
        Classic = "CLASSIC"

    def display_mode(self, mode: Optional[DisplayMode] = None) -> DisplayMode:
        """Set or query the display mode.

        Queries the current value if `mode` is None, otherwise sets it. Returns the
        queried value or the value passed in. `mode` is a `DP800.DisplayMode` member.
        """
        if mode is None:
            self._write(b":DISP:MODE?")
            mode = self.DisplayMode(self.device.readline())
        else:
            self._write(f":DISP:MODE {mode.value[:4]}")
        self._info("display mode %s", mode.name)
        return mode

    def display(self, state: Optional[bool] = None) -> bool:
        """Turn the display on/off or query its state.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(b":DISP?")
            state = self.device.read_bool()
        else:
            self._write(f":DISP {self._bool_state(state)}")
        self._info("display %s", state)
        return state

    def display_clear(self):
        """Clear the user text on the display."""
        self._info("clear user text area")
        self._write(b":DISP:TEXT:CLE")

    def display_text(
        self,
        text: Optional[str] = None,
        x: Optional[int] = None,
        y: Optional[int] = None,
    ) -> str:
        """Show `text` on the display or query the displayed text.

        Queries the current value if `text` is None, otherwise sets it. Returns the
        queried value or the value passed in. `x` (0-319) and `y` (0-239) give the
        optional start position in pixels.
        """
        if text is None:
            self._write(b":DISP:TEXT?")
            text = self.device.read_string()
        else:
            pos = ""
            if x is not None and y is not None:
                self._assert_range("x", x, 0, 319)
                self._assert_range("y", y, 0, 239)
                pos = f",{x},{y}"
            self._write(f':DISP:TEXT "{text}"{pos}')
        self._info("display text: %s", text)
        return text

    # :INITiate Command
    def immediate(self):
        """Initialize the trigger system (:INIT).

        With `trigger_source` Immediate the selected channel and the channels of
        `couple` take their `voltage_triggered`/`current_triggered` values at once, with
        Bus after `trigger()` and `trigger_delay`. Only channels whose output is on
        change.
        """
        self._info("trigger init")
        self._write(b":INIT")

    # :INSTrument Commands
    def couple(self, channels: Optional[list[int]] = None) -> list[int]:
        """Set or query the channels coupled for triggering.

        On a trigger the selected channel and the coupled channels take their triggered
        values (only while their output is on). At least two channels; an empty list
        removes the coupling.

        Queries the current value if `channels` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if channels is None:
            self._write(b":INST:COUP?")
            reply = self.device.readline()
            if reply == "ALL":
                channels = self._channels()
            elif reply == "NONE":
                channels = []
            else:
                channels = [int(c) for c in re.findall(r"CH(\d)", reply)]
        else:
            for channel in channels:
                self._assert_channel(channel)
            if not channels:
                arg = "NONE"
            elif sorted(channels) == self._channels():
                arg = "ALL"
            else:
                arg = ",".join(f"CH{c}" for c in channels)
            self._write(f":INST:COUP {arg}")
        self._info("coupled channels %s", channels)
        return channels

    def select(self, channel: Optional[int] = None) -> int:
        """Select or query the current channel.

        Commands called without `channel` use the selected channel. Commands called with
        a `channel` also select it on the instrument, so a later call without `channel`
        uses that channel.

        Queries the current value if `channel` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if channel is None:
            self._write(b":INST:NSEL?")
            channel = self.device.read_int()
        else:
            self._assert_channel(channel)
            self._write(f":INST:NSEL {channel}")
        self._info("select channel %s", channel)
        return channel

    def channel_info(self) -> tuple[Optional[int], str]:
        """Return the current channel and its rating, e.g. (1, "30V/3A")."""
        self._write(b":INST?")
        reply = self.device.readline()
        self._info("channel info %s", reply)
        match = re.match(r"CH(\d):(.*)", reply)
        if match is None:
            return None, reply
        return int(match.group(1)), match.group(2)

    # :LIC Command
    def license_set(self, key: str):
        """Install an option with the license `key`."""
        self._write(f":LIC:SET {key}")
        self._info("applied license key %s", key)

    # :MEASure Commands
    def measure_voltage(self, channel: Optional[int] = None) -> float:
        """Measure the output voltage in V of `channel` (default: current channel)."""
        self._write(f":MEAS:VOLT?{self._ch(channel)}")
        value = self.device.read_float()
        self._info("measure voltage: %g", value)
        return value

    def measure_current(self, channel: Optional[int] = None) -> float:
        """Measure the output current in A of `channel` (default: current channel)."""
        self._write(f":MEAS:CURR?{self._ch(channel)}")
        value = self.device.read_float()
        self._info("measure current: %g", value)
        return value

    def measure_power(self, channel: Optional[int] = None) -> float:
        """Measure the output power in W of `channel` (default: current channel)."""
        self._write(f":MEAS:POWE?{self._ch(channel)}")
        value = self.device.read_float()
        self._info("measure power: %g", value)
        return value

    def measure_all(self, channel: Optional[int] = None) -> dict[str, float]:
        """Measure voltage (V), current (A) and power (W) of `channel` as a dict."""
        self._write(f":MEAS:ALL?{self._ch(channel)}")
        value = self.device.readline()
        self._info("measure all: %s", value)

        u, i, p = value.split(",")
        return {
            "voltage": float(u),
            "current": float(i),
            "power": float(p),
        }

    # :MEMory Commands
    # TODO: :MEMory[:STATe]:DELete
    # TODO: :MEMory[:STATe]:LOAD
    # TODO: :MEMory[:STATe]:LOCK
    # TODO: :MEMory[:STATe]:STORe
    # TODO: :MEMory[:STATe]:VALid?

    # :MMEMory Commands
    # TODO: :MMEMory:CATalog?
    # TODO: :MMEMory:CDIRectory
    # TODO: :MMEMory:DELete
    # TODO: :MMEMory:DISK?
    # TODO: :MMEMory:LOAD
    # TODO: :MMEMory:MDIRectory
    # TODO: :MMEMory:STORe

    # :MONItor Commands
    # TODO: :MONItor:CURRent:CONDition
    # TODO: :MONItor:CURRent[:VALue]
    # TODO: :MONItor:POWER:CONDition
    # TODO: :MONItor:POWER[:VALue]
    # TODO: :MONItor[:STATe]
    # TODO: :MONItor:STOPway
    # TODO: :MONItor:VOLTage:CONDition
    # TODO: :MONItor:VOLTage[:VALue]

    # :OUTPut Commands
    def output(
        self, channel: Optional[int] = None, state: Optional[bool] = None
    ) -> bool:
        """Turn the output of `channel` on/off or query its state (changes the
        instrument output).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in. If `channel` is None the currently
        selected channel is used.
        """
        if state is None:
            self._write(f":OUTP?{self._ch(channel)}")
            state = self.device.read_bool()
        else:
            self._write(f":OUTP {self._ch(channel, '', ',')}{self._bool_state(state)}")
        self._info("output channel %s: %s", channel, state)
        return state

    def set_outputs(
        self,
        ch1: Optional[bool] = None,
        ch2: Optional[bool] = None,
        ch3: Optional[bool] = None,
    ):
        """Turn several outputs on/off (changes the instrument output).

        Channels given as None are left unchanged.
        """
        for channel, state in ((1, ch1), (2, ch2), (3, ch3)):
            if state is not None:
                self.output(channel, state)

    class OutputMode(Enum):
        ConstantVoltage = "CV"
        ConstantCurrent = "CC"
        Unregulated = "UR"

    def output_mode(self, channel: Optional[int] = None) -> OutputMode:
        """Return the output mode (CV, CC or unregulated) of `channel`.

        Returns a `DP800.OutputMode` member.
        """
        self._write(f":OUTP:MODE?{self._ch(channel)}")
        mode = self.OutputMode(self.device.readline())
        self._info("output mode channel %s: %s", channel, mode.name)
        return mode

    class Protection(Enum):
        Voltage = "OVP"
        Current = "OCP"

    def protection(
        self,
        protection: Protection,
        channel: Optional[int] = None,
        state: Optional[bool] = None,
    ) -> bool:
        """Enable/disable or query over-voltage or over-current protection of
        `channel`.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in. `protection` is a `DP800.Protection`
        member.
        """
        if state is None:
            self._write(f":OUTP:{protection.value}?{self._ch(channel)}")
            state = self.device.read_bool()
        else:
            self._write(
                f":OUTP:{protection.value} "
                f"{self._ch(channel, '', ',')}{self._bool_state(state)}"
            )
        self._info("%s channel %s: %s", protection.value, channel, state)
        return state

    def protection_value(
        self,
        protection: Protection,
        channel: Optional[int] = None,
        value: Optional[float] = None,
    ) -> float:
        """Set or query the over-voltage (V) or over-current (A) protection level of
        `channel`.

        0 up to the channel maximum (DP832: OVP 33 V on CH1/CH2 and 5.5 V on CH3, OCP
        3.3 A); the driver rejects larger values. Enable the protection with
        `protection`. If `channel` is None the currently selected channel is used;
        passing a channel also selects it on the instrument (see `select`).

        Queries the current value if `value` is None, otherwise sets it. Returns the
        queried value or the value passed in. `protection` is a `DP800.Protection`
        member.
        """
        if value is None:
            self._write(f":OUTP:{protection.value}:VAL?{self._ch(channel)}")
            value = self.device.read_float()
        else:
            self._assert_limit(channel, protection.value.lower(), value)
            self._write(
                f":OUTP:{protection.value}:VAL {self._ch(channel, '', ',')}{value}"
            )
        self._info("%s value channel %s: %g", protection.value, channel, value)
        return value

    def protection_tripped(
        self, protection: Protection, channel: Optional[int] = None
    ) -> bool:
        """Return True if over-voltage or over-current protection tripped on
        `channel`."""
        self._write(f":OUTP:{protection.value}:QUES?{self._ch(channel)}")
        tripped = self._read_yes_no()
        self._info("%s tripped channel %s: %s", protection.value, channel, tripped)
        return tripped

    def protection_clear(self, protection: Protection, channel: Optional[int] = None):
        """Clear a tripped over-voltage or over-current protection of `channel`."""
        self._info("%s clear channel %s", protection.value, channel)
        self._write(f":OUTP:{protection.value}:CLEAR{self._ch(channel)}")

    class Range(Enum):
        P8V = "P8V"
        P20V = "P20V"
        P40V = "P40V"
        Low = "LOW"
        High = "HIGH"

    # single channel models: Range -> Limits
    RANGES: dict["DP800.Range", "DP800.Limits"] = {}

    def output_range(self, range: Optional[Range] = None) -> Range | str:
        """Select or query the output range of a single channel model.

        Queries the current value if `range` is None, otherwise sets it. Returns the
        queried value or the value passed in. `range` is a `DP800.Range` member; a query
        returns the matching member, or the rating string (e.g. "20V/10A") if the model
        doesn't know it.
        """
        # multi channel models don't answer the query
        if "output_range" in self.UNSUPPORTED:
            raise ValueError(f"output range not supported by {type(self).__name__}")
        if range is None:
            self._write(b":OUTP:RANG?")
            rating = self.device.readline()
            range = next(
                (r for r, lim in self.RANGES.items() if lim.rating == rating), rating
            )
        else:
            self._write(f":OUTP:RANG {range.value}")
        self._info("output range %s", range)
        return range

    def output_sense(
        self, channel: Optional[int] = None, state: Optional[bool] = None
    ) -> Optional[bool]:
        """Enable/disable or query remote sense of `channel`.

        Only CH2 of the DP821/DP822 and the DP811/DP813 have remote sense; other
        channels answer the query with None and reject setting it (-220). Queries the
        current value if `state` is None, otherwise sets it. Returns the queried value
        or the value passed in.
        """
        if "output_sense" in self.UNSUPPORTED:
            raise ValueError(f"remote sense not supported by {type(self).__name__}")
        if state is None:
            self._write(f":OUTP:SENS?{self._ch(channel)}")
            state = self._read_on_off_none()
        else:
            self._write(
                f":OUTP:SENS {self._ch(channel, '', ',')}{self._bool_state(state)}"
            )
        self._info("output sense channel %s: %s", channel, state)
        return state

    def output_track(
        self, channel: Optional[int] = None, state: Optional[bool] = None
    ) -> Optional[bool]:
        """Enable/disable or query the track function of `channel`.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in; a query returns None if the channel has no
        track function.
        """
        if state is None:
            self._write(f":OUTP:TRAC?{self._ch(channel)}")
            state = self._read_on_off_none()
        else:
            self._write(
                f":OUTP:TRAC {self._ch(channel, '', ',')}{self._bool_state(state)}"
            )
        self._info("output track channel %s: %s", channel, state)
        return state

    # TODO: :OUTPut:TIMEr
    # TODO: :OUTPut:TIMEr:STATe

    # :PRESet Commands
    def preset_apply(self):
        """Apply the preset selected with `preset_key` (changes the instrument
        output)."""
        self._info("preset apply")
        self._write(b":PRES")

    class PresetKey(Enum):
        Default = "DEFAULT"
        User1 = "USER1"
        User2 = "USER2"
        User3 = "USER3"
        User4 = "USER4"

    def preset_key(self, key: Optional[PresetKey] = None) -> PresetKey:
        """Select or query the preset used by `preset_apply`.

        Queries the current value if `key` is None, otherwise sets it. Returns the
        queried value or the value passed in. `key` is a `DP800.PresetKey` member.
        """
        if key is None:
            self._write(b":PRES:KEY?")
            key = self.PresetKey(self.device.readline())
        else:
            self._write(f":PRES:KEY {key.value}")
        self._info("preset key %s", key.name)
        return key

    def _preset_user(self, user: int) -> str:
        self._assert_range("user", user, 1, 4)
        return f":PRES:USER{user}:SET"

    def preset_user_voltage(self, user: int, voltage: Optional[float] = None) -> float:
        """Set or query the voltage of the selected channel in user preset `user` (1-4).

        Setting it also switches `preset_key` to this user preset. The channel is the
        one selected with `select`.

        Queries the current value if `voltage` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        cmd = self._preset_user(user)
        if voltage is None:
            self._write(f"{cmd}:VOLT?")
            voltage = self.device.read_float()
        else:
            self._assert_limit(None, "voltage", voltage)
            self._write(f"{cmd}:VOLT {voltage}")
        self._info("preset user %d voltage %g", user, voltage)
        return voltage

    def preset_user_current(self, user: int, current: Optional[float] = None) -> float:
        """Set or query the current of the selected channel in user preset `user` (1-4).

        Setting it also switches `preset_key` to this user preset. The channel is the
        one selected with `select`.

        Queries the current value if `current` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        cmd = self._preset_user(user)
        if current is None:
            self._write(f"{cmd}:CURR?")
            current = self.device.read_float()
        else:
            self._assert_limit(None, "current", current)
            self._write(f"{cmd}:CURR {current}")
        self._info("preset user %d current %g", user, current)
        return current

    def preset_user_protection(
        self,
        protection: Protection,
        user: int,
        state: Optional[bool] = None,
        value: Optional[float] = None,
    ) -> tuple[bool, Optional[float]]:
        """Set or query OVP/OCP of the selected channel in user preset `user` (1-4).

        Setting it also switches `preset_key` to this user preset. Queries the current
        value if `state` is None, otherwise sets it (with the optional protection level
        `value`). Returns the tuple (state, value). `protection` is a `DP800.Protection`
        member.
        """
        cmd = f"{self._preset_user(user)}:{protection.value}"
        if state is None:
            self._write(f"{cmd}?")
            _state, _value = self.device.readline().split(",")
            state, value = _state == "ON", float(_value)
        else:
            arg = self._bool_state(state)
            if value is not None:
                self._assert_limit(None, protection.value.lower(), value)
                arg += f",{value}"
            self._write(f"{cmd} {arg}")
        self._info("preset user %d %s: %s, %s", user, protection.value, state, value)
        return state, value

    def preset_user_otp(self, user: int, state: Optional[bool] = None) -> bool:
        """Enable/disable or query over-temperature protection in user preset `user`
        (1-4).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        cmd = self._preset_user(user)
        if state is None:
            self._write(f"{cmd}:OTP?")
            state = self.device.read_bool()
        else:
            self._write(f"{cmd}:OTP {self._bool_state(state)}")
        self._info("preset user %d OTP %s", user, state)
        return state

    def preset_user_track(
        self, user: int, state: Optional[bool] = None
    ) -> Optional[bool]:
        """Enable/disable or query track of the current channel in user preset
        `user` (1-4).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in; a query returns None if the channel has no
        track function.
        """
        cmd = self._preset_user(user)
        if state is None:
            self._write(f"{cmd}:TRAC?")
            state = self._read_on_off_none()
        else:
            self._write(f"{cmd}:TRAC {self._bool_state(state)}")
        self._info("preset user %d track %s", user, state)
        return state

    def preset_user_default(self, user: int):
        """Restore user preset `user` (1-4) to its default values."""
        cmd = self._preset_user(user)
        self._info("preset user %d default", user)
        self._write(f"{cmd}:DEF")

    def preset_user_save(self, user: int):
        """Confirm (store) the settings of user preset `user` (1-4)."""
        cmd = self._preset_user(user)
        self._info("preset user %d save", user)
        self._write(f"{cmd}:SURE")

    # :RECAll Commands
    # TODO: :RECAll:LOCal
    # TODO: :RECAll:EXTErnal

    # :RECorder Commands
    # TODO: :RECorder:DESTination?
    # TODO: :RECorder:MEMory
    # TODO: :RECorder:MMEMory
    # TODO: :RECorder:PERIod
    # TODO: :RECorder[:STATe]

    # :SOURce Commands
    def voltage(
        self, channel: Optional[int] = None, voltage: Optional[float] = None
    ) -> float:
        """Set or query the output voltage in V of `channel`.

        0 up to the channel maximum, slightly above its rating (DP832: CH1/CH2 32 V, CH3
        5.3 V); the driver rejects larger values. If `channel` is None the currently
        selected channel is used; passing a channel also selects it on the instrument
        (see `select`).

        Queries the current value if `voltage` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if voltage is None:
            self._write(f"{self._source(channel)}:VOLT?")
            voltage = self.device.read_float()
        else:
            self._assert_limit(channel, "voltage", voltage)
            self._write(f"{self._source(channel)}:VOLT {voltage}")
        self._info("voltage channel %s: %g", channel, voltage)
        return voltage

    def current(
        self, channel: Optional[int] = None, current: Optional[float] = None
    ) -> float:
        """Set or query the output current in A of `channel`.

        0 up to the channel maximum, slightly above its rating (DP832: CH1/CH2 3.2 A,
        CH3 3.2 A); the driver rejects larger values. If `channel` is None the currently
        selected channel is used; passing a channel also selects it on the instrument
        (see `select`).

        Queries the current value if `current` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if current is None:
            self._write(f"{self._source(channel)}:CURR?")
            current = self.device.read_float()
        else:
            self._assert_limit(channel, "current", current)
            self._write(f"{self._source(channel)}:CURR {current}")
        self._info("current channel %s: %g", channel, current)
        return current

    def voltage_step(
        self, channel: Optional[int] = None, step: Optional[float] = None
    ) -> float:
        """Set or query the voltage step in V of `channel` (used by UP/DOWN).

        Queries the current value if `step` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if step is None:
            self._write(f"{self._source(channel)}:VOLT:STEP?")
            step = self._read_float_unit()
        else:
            self._assert_limit(channel, "voltage", step)
            self._write(f"{self._source(channel)}:VOLT:STEP {step}")
        self._info("voltage step channel %s: %g", channel, step)
        return step

    def current_step(
        self, channel: Optional[int] = None, step: Optional[float] = None
    ) -> float:
        """Set or query the current step in A of `channel` (used by UP/DOWN).

        Queries the current value if `step` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if step is None:
            self._write(f"{self._source(channel)}:CURR:STEP?")
            step = self._read_float_unit()
        else:
            self._assert_limit(channel, "current", step)
            self._write(f"{self._source(channel)}:CURR:STEP {step}")
        self._info("current step channel %s: %g", channel, step)
        return step

    def voltage_triggered(
        self, channel: Optional[int] = None, voltage: Optional[float] = None
    ) -> float:
        """Set or query the voltage in V `channel` changes to on a trigger.

        With `trigger_source` Immediate, `immediate()` applies the triggered values at
        once; with Bus, `immediate()` arms the trigger and `trigger()` applies them
        after `trigger_delay`. Only the selected channel and the channels of `couple`
        change, and only while their output is on; with the output off nothing changes.
        Same range as `voltage`.

        Queries the current value if `voltage` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if voltage is None:
            self._write(f"{self._source(channel)}:VOLT:TRIG?")
            voltage = self._read_float_unit()
        else:
            self._assert_limit(channel, "voltage", voltage)
            self._write(f"{self._source(channel)}:VOLT:TRIG {voltage}")
        self._info("triggered voltage channel %s: %g", channel, voltage)
        return voltage

    def current_triggered(
        self, channel: Optional[int] = None, current: Optional[float] = None
    ) -> float:
        """Set or query the current in A `channel` changes to on a trigger.

        With `trigger_source` Immediate, `immediate()` applies the triggered values at
        once; with Bus, `immediate()` arms the trigger and `trigger()` applies them
        after `trigger_delay`. Only the selected channel and the channels of `couple`
        change, and only while their output is on; with the output off nothing changes.
        Same range as `current`.

        Queries the current value if `current` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if current is None:
            self._write(f"{self._source(channel)}:CURR:TRIG?")
            current = self._read_float_unit()
        else:
            self._assert_limit(channel, "current", current)
            self._write(f"{self._source(channel)}:CURR:TRIG {current}")
        self._info("triggered current channel %s: %g", channel, current)
        return current

    # :STATus Commands
    class QuestionableRegister(IntFlag):
        Voltage = 1  # single channel models only
        Current = 2  # single channel models only
        Temperature = 16
        OVP = 512  # single channel models only
        OCP = 1024  # single channel models only
        Fan = 2048
        Instrument = 8192  # multi channel models only

    class InstrumentRegister(IntFlag):
        Channel1 = 2
        Channel2 = 4
        Channel3 = 8

    class ChannelRegister(IntFlag):
        Voltage = 1  # CC mode, voltage unregulated
        Current = 2  # CV mode, current unregulated
        OVP = 4
        OCP = 8

    def status_questionable_event(self) -> QuestionableRegister:
        """Read (and clear) the questionable event register."""
        self._write(b":STAT:QUES?")
        value = self.QuestionableRegister(self.device.read_int())
        self._info("questionable event register: %s", value)
        return value

    # :STATus:QUEStionable:CONDition? is documented but not answered by the
    # DP832A firmware 00.01.19 (error -113)

    def status_questionable_enable(
        self, mask: Optional[QuestionableRegister] = None
    ) -> QuestionableRegister:
        """Set or query the questionable enable register mask.

        Voltage, Current, OVP and OCP only exist on the single channel models,
        Instrument only on the multi-channel models.

        Queries the current value if `mask` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mask is None:
            self._write(b":STAT:QUES:ENAB?")
            mask = self.QuestionableRegister(self.device.read_int())
        else:
            self._write(f":STAT:QUES:ENAB {int(mask)}")
        self._info("questionable enable register: %s", mask)
        return mask

    def status_instrument_event(self) -> InstrumentRegister:
        """Read (and clear) the channel questionable event register."""
        self._write(b":STAT:QUES:INST?")
        value = self.InstrumentRegister(self.device.read_int())
        self._info("instrument event register: %s", value)
        return value

    def status_instrument_enable(
        self, mask: Optional[InstrumentRegister] = None
    ) -> InstrumentRegister:
        """Set or query the channel questionable enable register mask.

        Queries the current value if `mask` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mask is None:
            self._write(b":STAT:QUES:INST:ENAB?")
            mask = self.InstrumentRegister(self.device.read_int())
        else:
            self._write(f":STAT:QUES:INST:ENAB {int(mask)}")
        self._info("instrument enable register: %s", mask)
        return mask

    def _isum(self, channel: int):
        self._assert_channel(channel)
        return f":STAT:QUES:INST:ISUM{channel}"

    def status_channel_event(self, channel: int) -> ChannelRegister:
        """Read (and clear) the questionable SUMMARY event register of `channel`."""
        self._write(f"{self._isum(channel)}?")
        value = self.ChannelRegister(self.device.read_int())
        self._info("channel %d event register: %s", channel, value)
        return value

    def status_channel_condition(self, channel: int) -> ChannelRegister:
        """Return the questionable SUMMARY condition register of `channel`.

        Voltage set means CC mode, Current set means CV mode, neither means the output
        is off.
        """
        self._write(f"{self._isum(channel)}:COND?")
        value = self.ChannelRegister(self.device.read_int())
        self._info("channel %d condition register: %s", channel, value)
        return value

    def status_channel_enable(
        self, channel: int, mask: Optional[ChannelRegister] = None
    ) -> ChannelRegister:
        """Set or query the questionable SUMMARY enable register mask of `channel`.

        Queries the current value if `mask` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mask is None:
            self._write(f"{self._isum(channel)}:ENAB?")
            mask = self.ChannelRegister(self.device.read_int())
        else:
            self._write(f"{self._isum(channel)}:ENAB {int(mask)}")
        self._info("channel %d enable register: %s", channel, mask)
        return mask

    # :STORe Commands
    # TODO: :STORe:LOCal
    # TODO: :STORe:EXTErnal

    # :SYSTem Commands
    def system_beep(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the beeper.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(b":SYST:BEEP?")
            state = self.device.read_bool()
        else:
            self._write(f":SYST:BEEP {self._bool_state(state)}")
        self._info("beep %s", state)
        return state

    def system_beeper(self):
        """Sound the beeper once."""
        self._info("beep")
        self._write(b":SYST:BEEP:IMM")

    def system_brightness(self, brightness: Optional[int] = None) -> int:
        """Set or query the display brightness in percent (1-100).

        Queries the current value if `brightness` is None, otherwise sets it. Returns
        the queried value or the value passed in.
        """
        if brightness is None:
            self._write(b":SYST:BRIG?")
            brightness = self.device.read_int()
        else:
            self._assert_range("brightness", brightness, 1, 100)
            self._write(f":SYST:BRIG {brightness}")
        self._info("brightness %d", brightness)
        return brightness

    # TODO: :SYSTem:COMMunicate:GPIB/LAN/RS232 commands
    # TODO: :SYSTem:CONTrast

    KEYS = (
        "DISPLAY STORAGE UTILITY HELP TIMER ADVANCE PRESET CH1 CH2 CH3 RANGE1 RANGE2 "
        "M1 M2 M3 M4 M5 NUM0 NUM1 NUM2 NUM3 NUM4 NUM5 NUM6 NUM7 NUM8 NUM9 DOT "
        "LEFT RIGHT UP DOWN OUTPUT1 OUTPUT2 OUTPUT3 OUTPUTALL KNOB OK BACK DIAL ALL"
    ).split()

    def system_key_lock(self, key: str, state: Optional[bool] = None) -> bool:
        """Lock/unlock or query a single front panel `key`.

        `key` is one of DISPLAY, STORAGE, UTILITY, HELP, TIMER, ADVANCE, PRESET, CH1,
        CH2, CH3, M1-M5, NUM0-NUM9, DOT, LEFT, RIGHT, UP, DOWN, OUTPUT1, OUTPUT2,
        OUTPUT3, OUTPUTALL, KNOB, OK, BACK, DIAL or ALL (all keys and the knob, except
        the power switch); RANGE1 and RANGE2 only exist on the single channel models.
        Querying ALL returns True if every key is locked.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        key = key.upper()
        # the instrument doesn't answer queries for unknown keys
        if key not in self.KEYS:
            raise ValueError(f"invalid key {key!r}, valid: {', '.join(self.KEYS)}")
        if state is None:
            self._write(f":SYST:KLOC? {key}")
            # "ALL" is answered with a comma separated list, one value per key
            values = self.device.readline().split(",")
            state = all(v.strip() in ("1", "ON") for v in values)
        else:
            self._write(f":SYST:KLOC {key},{self._bool_state(state)}")
        self._info("key lock %s: %s", key, state)
        return state

    def system_key_lock_state(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the locking of the keys set with
        `system_key_lock`.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(b":SYST:KLOC:STAT?")
            state = self.device.read_bool()
        else:
            self._write(f":SYST:KLOC:STAT {self._bool_state(state)}")
        self._info("key lock state %s", state)
        return state

    # TODO: :SYSTem:LANGuage:TYPE

    def system_local(self):
        """Put the instrument in local (front panel) mode."""
        self._info("system local")
        self._write(b":SYST:LOC")

    def system_lock(self, state: Optional[bool] = None) -> bool:
        """Lock/unlock or query the front panel keys (except the power key).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(b":SYST:LOCK?")
            state = self.device.read_bool()
        else:
            self._write(f":SYST:LOCK {self._bool_state(state)}")
        self._info("system lock front panel %s", state)
        return state

    def system_onoff_sync(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query on/off sync with an attached instrument.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(b":SYST:ONOFFS?")
            state = self.device.read_bool()
        else:
            self._write(f":SYST:ONOFFS {self._bool_state(state)}")
        self._info("on/off sync %s", state)
        return state

    def system_otp(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query over-temperature protection.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(b":SYST:OTP?")
            state = self.device.read_bool()
        else:
            self._write(f":SYST:OTP {self._bool_state(state)}")
        self._info("over-temperature protection %s", state)
        return state

    class PowerOn(Enum):
        Default = "DEFAULT"
        Last = "LAST"

    def system_power_on(self, power_on: Optional[PowerOn] = None) -> PowerOn:
        """Set or query the settings used at power on (default or last).

        Queries the current value if `power_on` is None, otherwise sets it. Returns the
        queried value or the value passed in. `power_on` is a `DP800.PowerOn` member.
        """
        if power_on is None:
            self._write(b":SYST:POWE?")
            power_on = self.PowerOn(self.device.readline())
        else:
            self._write(f":SYST:POWE {power_on.value}")
        self._info("power on %s", power_on.name)
        return power_on

    def system_remote(self):
        """Put the instrument in remote mode."""
        self._info("system remote")
        self._write(b":SYST:REM")

    # TODO: :SYSTem:RGBBrightness

    def system_remote_lock(self, state: bool = True):
        """Put the instrument in remote mode with the front panel locked (incl. the
        local key) or release it."""
        self._info("system remote lock %s", state)
        self._write(f":SYST:RWL {self._bool_state(state)}")

    def system_screen_saver(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the screen saver.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(b":SYST:SAV?")
            state = self.device.read_bool()
        else:
            self._write(f":SYST:SAV {self._bool_state(state)}")
        self._info("screen saver %s", state)
        return state

    def system_self_test_board(self) -> tuple[bool, bool]:
        """Return the self test results (top board, bottom board), True if passed."""
        self._write(b":SYST:SELF:TEST:BOARD?")
        top, bottom = (r == "PASS" for r in self.device.readline().split(","))
        self._info("self test board: top %s, bottom %s", top, bottom)
        return top, bottom

    def system_self_test_fan(self) -> bool:
        """Return True if the fan self test passed."""
        self._write(b":SYST:SELF:TEST:FAN?")
        fan = self.device.readline() == "PASS"
        self._info("self test fan: %s", fan)
        return fan

    def system_temperature(self) -> float:
        """Return the internal temperature in °C."""
        self._write(b":SYST:SELF:TEST:TEMP?")
        temp = self.device.read_float()
        self._info("temperature %g°C", temp)
        return temp

    class TrackMode(Enum):
        Synchronous = "SYNC"
        Independent = "INDE"

    def system_track_mode(self, mode: Optional[TrackMode] = None) -> TrackMode:
        """Set or query the track mode (synchronous or independent).

        Queries the current value if `mode` is None, otherwise sets it. Returns the
        queried value or the value passed in. `mode` is a `DP800.TrackMode` member.
        """
        if mode is None:
            self._write(b":SYST:TRACKM?")
            mode = self.TrackMode(self.device.readline())
        else:
            self._write(f":SYST:TRACKM {mode.value}")
        self._info("track mode %s", mode.name)
        return mode

    def system_version(self) -> str:
        """Return the SCPI version string of the instrument."""
        self._write(b":SYST:VERS?")
        ver = self.device.readline()
        self._info("version: %s", ver)
        return ver

    # :TIMEr Commands
    # TODO: :TIMEr:CYCLEs
    # TODO: :TIMEr:ENDState
    # TODO: :TIMEr:GROUPs
    # TODO: :TIMEr:PARAmeter
    # TODO: :TIMEr[:STATe]
    # TODO: :TIMEr:TEMPlet:*

    # :TRIGger Commands
    class TriggerSource(Enum):
        Bus = "BUS"
        Immediate = "IMM"

    def trigger_source(self, source: Optional[TriggerSource] = None) -> TriggerSource:
        """Set or query the trigger source (bus/software or immediate).

        Immediate: `immediate()` applies the triggered values at once. Bus:
        `immediate()` arms the trigger, `trigger()` (*TRG) applies them after
        `trigger_delay`. See `voltage_triggered`.

        Queries the current value if `source` is None, otherwise sets it. Returns the
        queried value or the value passed in. `source` is a `DP800.TriggerSource`
        member.
        """
        if source is None:
            self._write(b":TRIG:SOUR?")
            source = self.TriggerSource(self.device.readline())
        else:
            self._write(f":TRIG:SOUR {source.value}")
        self._info("trigger source %s", source.name)
        return source

    def trigger_delay(self, delay: Optional[int] = None) -> int:
        """Set or query the trigger delay in s (0-3600, whole seconds).

        Only used with `trigger_source` Bus, the same for all coupled channels.

        Queries the current value if `delay` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if delay is None:
            self._write(b":TRIG:DEL?")
            delay = self.device.read_int()
        else:
            self._assert_range("delay", delay, 0, 3600)
            self._write(f":TRIG:DEL {delay}")
        self._info("trigger delay %d", delay)
        return delay

    def trigger_in_immediate(self):
        """Initialize the trigger system (same as `immediate`).

        Only channels whose output is on take their triggered values.
        """
        self._info("trigger in immediate")
        self._write(b":TRIG:IN:IMME")

    def trigger_in_enable(
        self, line: Optional[int] = None, state: Optional[bool] = None
    ) -> bool:
        """Enable/disable or query the trigger input on digital line `line` (0-3).

        If `line` is None the data line currently selected on the instrument (front
        panel) is used; this applies to all trigger_in and trigger_out commands.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(f":TRIG:IN?{self._line(line)}")
            state = self.device.readline().split(",")[-1] == "ON"
        else:
            self._write(
                f":TRIG:IN {self._line(line, '', ',')}{self._bool_state(state)}"
            )
        self._info("trigger in D%s: %s", line, state)
        return state

    class TriggerInType(Enum):
        Rising = "RISE"
        Falling = "FALL"
        High = "HIGH"
        Low = "LOW"

    def trigger_in_type(
        self, line: Optional[int] = None, t: Optional[TriggerInType] = None
    ) -> TriggerInType:
        """Set or query the trigger input type (edge or level) of line `line` (0-3).

        Queries the current value if `t` is None, otherwise sets it. Returns the queried
        value or the value passed in. `t` is a `DP800.TriggerInType` member.
        """
        if t is None:
            self._write(f":TRIG:IN:TYPE?{self._line(line)}")
            t = self.TriggerInType(self.device.readline())
        else:
            self._write(f":TRIG:IN:TYPE {self._line(line, '', ',')}{t.value}")
        self._info("trigger in D%s type: %s", line, t.name)
        return t

    class Sensitivity(Enum):
        Low = "LOW"
        Medium = "MID"
        High = "HIGH"

    def trigger_in_sensitivity(
        self, line: Optional[int] = None, sensitivity: Optional[Sensitivity] = None
    ) -> Sensitivity:
        """Set or query the trigger input sensitivity of line `line` (0-3).

        Queries the current value if `sensitivity` is None, otherwise sets it. Returns
        the queried value or the value passed in. `sensitivity` is a `DP800.Sensitivity`
        member.
        """
        if sensitivity is None:
            self._write(f":TRIG:IN:SENS?{self._line(line)}")
            sensitivity = self.Sensitivity(self.device.readline())
        else:
            self._write(f":TRIG:IN:SENS {self._line(line, '', ',')}{sensitivity.value}")
        self._info("trigger in D%s sensitivity: %s", line, sensitivity.name)
        return sensitivity

    class TriggerResponse(Enum):
        On = "ON"
        Off = "OFF"
        Toggle = "ALTER"

    def trigger_in_response(
        self, line: Optional[int] = None, response: Optional[TriggerResponse] = None
    ) -> TriggerResponse:
        """Set or query how the outputs respond to a trigger input on line `line`.

        Queries the current value if `response` is None, otherwise sets it. Returns the
        queried value or the value passed in. `response` is a `DP800.TriggerResponse`
        member (turn on, off or toggle the outputs of `trigger_in_source`).
        """
        if response is None:
            self._write(f":TRIG:IN:RESP?{self._line(line)}")
            response = self.TriggerResponse(self.device.readline())
        else:
            self._write(f":TRIG:IN:RESP {self._line(line, '', ',')}{response.value}")
        self._info("trigger in D%s response: %s", line, response.name)
        return response

    def trigger_in_source(
        self, line: Optional[int] = None, channels: Optional[list[int]] = None
    ) -> list[int]:
        """Set or query the channels controlled by the trigger input on line `line`.

        Queries the current value if `channels` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if channels is None:
            self._write(f":TRIG:IN:SOUR?{self._line(line)}")
            channels = [int(c) for c in re.findall(r"CH(\d)", self.device.readline())]
        else:
            if not channels:
                raise ValueError("at least one channel is required")
            for channel in channels:
                self._assert_channel(channel)
            arg = ",".join(f"CH{c}" for c in channels)
            self._write(f":TRIG:IN:SOUR {self._line(line, '', ',')}{arg}")
        self._info("trigger in D%s source: %s", line, channels)
        return channels

    def trigger_out_enable(
        self, line: Optional[int] = None, state: Optional[bool] = None
    ) -> bool:
        """Enable/disable or query the trigger output on digital line `line` (0-3).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self._write(f":TRIG:OUT?{self._line(line)}")
            state = self.device.readline().split(",")[-1] == "ON"
        else:
            self._write(
                f":TRIG:OUT {self._line(line, '', ',')}{self._bool_state(state)}"
            )
        self._info("trigger out D%s: %s", line, state)
        return state

    class TriggerOutCondition(Enum):
        OutputOff = "OUTOFF"
        OutputOn = "OUTON"
        VoltageAbove = ">V"
        VoltageBelow = "<V"
        VoltageEqual = "=V"
        CurrentAbove = ">C"
        CurrentBelow = "<C"
        CurrentEqual = "=C"
        PowerAbove = ">P"
        PowerBelow = "<P"
        PowerEqual = "=P"
        Auto = "AUTO"

    def trigger_out_condition(
        self,
        line: Optional[int] = None,
        condition: Optional[TriggerOutCondition] = None,
        value: Optional[float] = None,
    ) -> tuple[TriggerOutCondition, Optional[float]]:
        """Set or query the condition that fires the trigger output on line `line`.

        Queries the current value if `condition` is None, otherwise sets it. Returns
        the tuple (condition, value).
        `condition` is a `DP800.TriggerOutCondition` member; the voltage, current and
        power conditions take a threshold `value` (V, A or W), the others don't.
        """
        if condition is None:
            self._write(f":TRIG:OUT:COND?{self._line(line)}")
            reply = self.device.readline().split(",")
            condition = self.TriggerOutCondition(reply[0])
            value = float(reply[1]) if len(reply) > 1 else None
        else:
            arg = condition.value
            if condition.value[1:] in ("V", "C", "P"):
                if value is None:
                    raise ValueError(f"{condition.name} requires a value")
                arg += f",{value}"
            else:
                value = None
            self._write(f":TRIG:OUT:COND {self._line(line, '', ',')}{arg}")
        self._info("trigger out D%s condition: %s %s", line, condition.name, value)
        return condition, value

    def trigger_out_source(
        self, line: Optional[int] = None, channel: Optional[int] = None
    ) -> int:
        """Set or query the channel monitored by the trigger output on line `line`.

        Queries the current value if `channel` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if channel is None:
            self._write(f":TRIG:OUT:SOUR?{self._line(line)}")
            channel = int(self.device.readline()[2:])
        else:
            self._write(
                f":TRIG:OUT:SOUR {self._line(line, '', ',')}{self._ch(channel, '')}"
            )
        self._info("trigger out D%s source: CH%d", line, channel)
        return channel

    class Polarity(Enum):
        Positive = "POSITIVE"
        Negative = "NEGATIVE"

    def trigger_out_polarity(
        self, line: Optional[int] = None, polarity: Optional[Polarity] = None
    ) -> Polarity:
        """Set or query the trigger output polarity of line `line` (0-3).

        Queries the current value if `polarity` is None, otherwise sets it. Returns the
        queried value or the value passed in. `polarity` is a `DP800.Polarity` member.
        """
        if polarity is None:
            self._write(f":TRIG:OUT:POLA?{self._line(line)}")
            polarity = self.Polarity(self.device.readline())
        else:
            self._write(
                f":TRIG:OUT:POLA {self._line(line, '', ',')}{polarity.value[:4]}"
            )
        self._info("trigger out D%s polarity: %s", line, polarity.name)
        return polarity

    class Signal(Enum):
        Level = "LEVEL"
        Square = "SQUARE"

    def trigger_out_signal(
        self, line: Optional[int] = None, signal: Optional[Signal] = None
    ) -> Signal:
        """Set or query the trigger output signal (level or square) of line `line`.

        Queries the current value if `signal` is None, otherwise sets it. Returns the
        queried value or the value passed in. `signal` is a `DP800.Signal` member.
        """
        if signal is None:
            self._write(f":TRIG:OUT:SIGN?{self._line(line)}")
            signal = self.Signal(self.device.readline())
        else:
            self._write(f":TRIG:OUT:SIGN {self._line(line, '', ',')}{signal.value}")
        self._info("trigger out D%s signal: %s", line, signal.name)
        return signal

    def trigger_out_period(
        self, line: Optional[int] = None, period: Optional[float] = None
    ) -> float:
        """Set or query the square wave period in s (0.0001-2.5) of line `line`.

        Queries the current value if `period` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if period is None:
            self._write(f":TRIG:OUT:PERI?{self._line(line)}")
            period = self.device.read_float()
        else:
            self._assert_range("period", period, 0.0001, 2.5)
            self._write(f":TRIG:OUT:PERI {self._line(line, '', ',')}{period}")
        self._info("trigger out D%s period: %g", line, period)
        return period

    def trigger_out_duty(
        self, line: Optional[int] = None, duty: Optional[int] = None
    ) -> int:
        """Set or query the square wave duty cycle in percent (10-90) of line `line`.

        Queries the current value if `duty` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if duty is None:
            self._write(f":TRIG:OUT:DUTY?{self._line(line)}")
            duty = self.device.read_int()
        else:
            self._assert_range("duty", duty, 10, 90)
            self._write(f":TRIG:OUT:DUTY {self._line(line, '', ',')}{duty}")
        self._info("trigger out D%s duty: %d%%", line, duty)
        return duty


L = DP800.Limits
R = DP800.Range


class _MultiChannel(DP800):
    """Commands and values of the models with two or three channels."""

    UNSUPPORTED = frozenset({"output_range"})
    # the range keys only exist on the single channel models
    KEYS = [key for key in DP800.KEYS if key not in ("RANGE1", "RANGE2")]

    class QuestionableRegister(IntFlag):
        Temperature = 16
        Fan = 2048
        Instrument = 8192

    def status_questionable_event(self) -> QuestionableRegister:
        """Read (and clear) the questionable event register.

        Temperature, Fan, or Instrument (a channel event, see
        `status_instrument_event`).
        """
        return super().status_questionable_event()

    def status_questionable_enable(
        self, mask: Optional[QuestionableRegister] = None
    ) -> QuestionableRegister:
        """Set or query the questionable enable register mask.

        Temperature, Fan and Instrument (any channel event enabled with
        `status_instrument_enable`). Queries the current value if `mask` is None,
        otherwise sets it. Returns the queried value or the value passed in.
        """
        return super().status_questionable_enable(mask)


class DP832(_MultiChannel):
    UNSUPPORTED = _MultiChannel.UNSUPPORTED | {"output_sense"}
    CHANNELS = {
        1: L("30V/3A", 32, 3.2, 33, 3.3),
        2: L("30V/3A", 32, 3.2, 33, 3.3),
        3: L("5V/3A", 5.3, 3.2, 5.5, 3.3),
    }


class DP832A(DP832):
    pass


class DP831(_MultiChannel):
    UNSUPPORTED = _MultiChannel.UNSUPPORTED | {"output_sense"}
    CHANNELS = {
        1: L("8V/5A", 8.4, 5.3, 8.8, 5.5),
        2: L("30V/2A", 32, 2.1, 33, 2.2),
        3: L("-30V/2A", -32, 2.1, -33, 2.2),
    }


class DP831A(DP831):
    pass


class DP822(_MultiChannel):
    CHANNELS = {
        1: L("20V/5A", 21, 5.3, 22, 5.5),
        2: L("5V/16A", 5.3, 16.4, 5.5, 16.8),
    }


class DP822A(DP822):
    pass


class DP821(_MultiChannel):
    CHANNELS = {
        1: L("60V/1A", 63, 1.05, 66, 1.1),
        2: L("8V/10A", 8.4, 10.5, 8.8, 11),
    }


class DP821A(DP821):
    pass


class DP813(DP800):
    """Single channel model; limits cover both ranges, select one with
    `output_range`."""

    RANGES = {
        R.P8V: L("8V/20A", 8.4, 21, 8.8, 22),
        R.P20V: L("20V/10A", 21, 10.5, 22, 11),
    }
    CHANNELS = {1: L("20V/20A", 21, 21, 22, 22)}


class DP813A(DP813):
    pass


class DP811(DP800):
    """Single channel model; limits cover both ranges, select one with
    `output_range`."""

    RANGES = {
        R.P20V: L("20V/10A", 21, 10.5, 22, 11),
        R.P40V: L("40V/5A", 42, 5.3, 44, 5.5),
    }
    CHANNELS = {1: L("40V/10A", 42, 10.5, 44, 11)}


class DP811A(DP811):
    pass


del L, R
