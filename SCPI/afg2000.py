#!/usr/bin/env python
import struct
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from SCPI import SCPI
from SCPI.device import SerialDevice


class AFG2005(SCPI):
    """GW Instek AFG-2000 series function generator.

    Set/query methods query the setting if its value argument is None, otherwise
    set it, and return the queried or passed value.
    """

    BAUDRATE = 4_000_000  # USB device use max speed
    MAX_FREQUENCY = 5 * 10e5
    UNSUPPORTED = frozenset(
        {
            "test",
            "event_status_enable",
            "event_status_register",
            "service_request_enable",
            "service_request_register",
            "operation_complete",
            "wait",
            "trigger",
        }
    )

    def __init__(self, device: SerialDevice | str, baudrate=BAUDRATE, **kwargs):
        super().__init__(device, baudrate=baudrate, **kwargs)
        # the AFG-2112 (V1.13) sends an empty line after the SOUR:APPL? answer
        self.device.skip_empty_lines = True

    # The firmware does not implement the self test and the IEEE-488.2 status
    # registers, it doesn't answer the queries
    def test(self):
        """Not supported by this instrument (*TST?)."""
        raise ValueError(f"self test not supported by {type(self).__name__}")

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

    # *OPC? is never answered, *WAI and *TRG are accepted without any effect
    def operation_complete(self, timeout: float = 10.0) -> bool:
        """Not supported by this instrument (*OPC?)."""
        raise ValueError(f"*OPC? not supported by {type(self).__name__}")

    def wait(self):
        """Not supported by this instrument (*WAI)."""
        raise ValueError(f"*WAI not supported by {type(self).__name__}")

    def trigger(self):
        """Not supported by this instrument (*TRG)."""
        raise ValueError(f"*TRG not supported by {type(self).__name__}")

    # Apply Commands
    class Function(Enum):
        Sine = "SIN"
        Square = "SQU"
        Ramp = "RAMP"
        Noise = "NOIS"
        User = "USER"

        @classmethod
        def _missing_(cls, value):
            # firmware V1.13 answers ARB instead of the documented USER
            if value == "ARB":
                return cls.User
            return None

    @classmethod
    def _assert_frequency(cls, frequency):
        if not 0.1 <= frequency <= cls.MAX_FREQUENCY:
            raise ValueError(
                f"0.1 <= frequency <= {cls.MAX_FREQUENCY} (got {frequency})"
            )

    @classmethod
    def _assert_amplitude(cls, amplitude):
        if not 0.001 <= amplitude <= 20.0:
            raise ValueError(f"0.001 <= amplitude <= 20.0 (got {amplitude})")

    @classmethod
    def _assert_offset(cls, offset):
        if not -10 <= offset <= 10:
            raise ValueError(f"-10 <= offset <= 10 (got {offset})")

    @dataclass(frozen=True)
    class Settings:
        function: "AFG2005.Function"
        frequency: Optional[float] = None
        amplitude: Optional[float] = None
        offset: Optional[float] = None

        def apply(self):
            """Return the APPLy command argument string, e.g. "SIN 1000,1.0,0.0" (unset
            params left empty)."""
            params = (self.frequency, self.amplitude, self.offset)
            return f"{self.function.value} " + ",".join(
                "" if p is None else str(p) for p in params
            )

        @classmethod
        def from_APPL(cls, appl):
            """Parse a `SOUR:APPL?` response into Settings.

            Example input: "SIN +6.50000000E+01,+1.000E+01,+0.00E+00" (function,
            frequency, amplitude, offset).
            """
            function, parameters = appl.split(" ")
            frequency, amplitude, offset = parameters.split(",")

            return cls(
                AFG2005.Function(function),
                float(frequency),
                float(amplitude),
                float(offset),
            )

    def apply(
        self,
        function: Optional[Function] = None,
        frequency: Optional[float] = None,
        amplitude: Optional[float] = None,
        offset: Optional[float] = None,
    ) -> Settings:
        """Set or query function, frequency, amplitude and offset in one APPLy command.

        Queries the current settings if all arguments are None. Otherwise `function` is
        needed; frequency (Hz, rounded to 0.1 Hz), amplitude (Vpp) and offset (V) left
        None keep their current value. Returns the Settings (function, frequency,
        amplitude, offset): the queried ones, or the values sent. With a high impedance
        `load` the query returns amplitude and offset as values into 50 Ohm (half of
        what was set), see `amplitude`. Applying settings also switches the output ON;
        use `function`, `frequency`, `amplitude` and `offset` to change settings
        without enabling the output.
        """
        if function is None:
            if (frequency, amplitude, offset) != (None, None, None):
                raise ValueError("function is needed to apply settings")
            self.device.write(b"SOUR:APPL?")
            settings = self.Settings.from_APPL(self.device.read_string())
        else:
            if frequency is not None:
                self._assert_frequency(frequency)
                frequency = round(frequency, 1)  # finer values are rejected with -222
            if amplitude is not None:
                self._assert_amplitude(amplitude)
            if offset is not None:
                self._assert_offset(offset)
            settings = self.Settings(function, frequency, amplitude, offset)
            self.device.write(f"SOUR:APPL:{settings.apply()}")
        self._info("configured as %s", settings)
        return settings

    def function(self, function: Optional[Function] = None) -> Function:
        """Set or query the output waveform function.

        Sine, Square, Ramp, Noise or User (the arbitrary waveform written with `data`).

        Queries the current value if `function` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if function is None:
            self.device.write(b"SOUR:FUNC?")
            function = self.Function(self.device.readline())
        else:
            self.device.write(f"SOUR:FUNC {function.value}")
        self._info("configured as %s", function.name)
        return function

    def frequency(self, frequency: Optional[float] = None) -> float:
        """Set or query the output frequency in Hz.

        0.1 Hz to the model maximum: 5 MHz (AFG-2005/2105), 12 MHz (AFG-2012/2112) or 25
        MHz (AFG-2025/2125); the manual limits Ramp to 1 MHz. The value is rounded to
        the 0.1 Hz resolution of the instrument.

        Queries the current value if `frequency` is None, otherwise sets it. Returns the
        queried value or the rounded value sent.
        """
        if frequency is None:
            self.device.write(b"SOUR:FREQ?")
            frequency = self.device.read_float()
        else:
            self._assert_frequency(frequency)
            frequency = round(frequency, 1)  # finer values are rejected with -222
            self.device.write(f"SOUR:FREQ {frequency}")
        self._info("frequency %g", frequency)
        return frequency

    def amplitude(self, amplitude: Optional[float] = None) -> float:
        """Set or query the output amplitude (0.001 to 20.0, in the unit selected by
        `unit`).

        With a high impedance `load` the amplitude is set as open circuit value, but the
        instrument answers the query with the value into 50 Ohm (half). Queries the
        current value if `amplitude` is None, otherwise sets it. Returns the queried
        value or the value passed in.
        """
        if amplitude is None:
            self.device.write(b"SOUR:AMPL?")
            amplitude = self.device.read_float()
        else:
            self._assert_amplitude(amplitude)
            self.device.write(f"SOUR:AMPL {amplitude}")
        self._info("amplitude %g", amplitude)
        return amplitude

    def offset(self, offset: Optional[float] = None) -> float:
        """Set or query the DC offset in V (-10 to 10).

        With a high impedance `load` it is set as open circuit value, but the instrument
        answers the query with the value into 50 Ohm (half).

        Queries the current value if `offset` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if offset is None:
            self.device.write(b"SOUR:DCO?")
            offset = self.device.read_float()
        else:
            self._assert_offset(offset)
            self.device.write(f"SOUR:DCO {offset}")
        self._info("offset %g", offset)
        return offset

    def duty(self, duty: Optional[float] = None) -> float:
        """Set or query the square wave duty cycle in % (1.0 to 99.0).

        Queries the current value if `duty` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if duty is None:
            self.device.write(b"SOUR:SQU:DCYC?")
            duty = self.device.read_float()
        else:
            if not 1.0 <= duty <= 99.0:
                raise ValueError(f"1.0 <= duty <= 99.0 (got {duty})")
            self.device.write(f"SOUR:SQU:DCYC {duty}")
        self._info("duty cycle %g", duty)
        return duty

    def symmetry(self, symmetry: Optional[float] = None) -> float:
        """Set or query the ramp wave symmetry in % (0.0 to 100.0).

        Queries the current value if `symmetry` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if symmetry is None:
            self.device.write(b"SOUR:RAMP:SYMM?")
            symmetry = self.device.read_float()
        else:
            if not 0.0 <= symmetry <= 100.0:
                raise ValueError(f"0.0 <= symmetry <= 100.0 (got {symmetry})")
            self.device.write(f"SOUR:RAMP:SYMM {symmetry}")
        self._info("symmetry cycle %g", symmetry)
        return symmetry

    def output(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the signal output (turns the instrument output
        on/off).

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

    def load(self, state: Optional[bool] = None) -> bool:
        """Set or query the output load: True = 50 Ohm (DEF), False = high impedance
        (INF).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b"OUTP:LOAD?")
            state = self.device.readline() == "DEF"
        else:
            self.device.write(f'OUTP:LOAD {"DEF" if state else "INF"}')
        self._info("output load 50Ohms %s", state)
        return state

    class Unit(Enum):
        Vpp = "VPP"
        Vrms = "VRMS"
        dBm = "DBM"

    def unit(self, unit: Optional[Unit] = None) -> Unit:
        """Set or query the amplitude unit (AFG2005.Unit: Vpp, Vrms, dBm).

        Queries the current value if `unit` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if unit is None:
            self.device.write(b"SOUR:VOLT:UNIT?")
            unit = self.Unit(self.device.readline())
        else:
            self.device.write(f"SOUR:VOLT:UNIT {unit.value}")
        self._info("voltage unit %s", unit.name)
        return unit

    @staticmethod
    def _assert_list_values(data: list[int]):
        if max(data) > 511 or min(data) < -511:
            raise ValueError("Data values out of range")

    @classmethod
    def list_to_bytes(cls, data: list[int]) -> bytes:
        """Convert a list of ints (-511 to 511) to little-endian signed 16-bit bytes
        for `data` (the byte order the instrument reads the binary block in)."""
        cls._assert_list_values(data)
        return struct.pack(f"<{len(data)}h", *data)

    @staticmethod
    def _read_points(path: str) -> list[int]:
        """Read waveform points from a file: text with ints separated by
        whitespace, commas or newlines ("#" starts a comment), or a binary file
        of little-endian signed 16-bit values, used when the file is not valid
        text."""
        with open(path, "rb") as f:
            raw = f.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            if len(raw) % 2:
                raise ValueError(
                    f"{path}: {len(raw)} bytes are not a whole number of "
                    "16-bit values"
                ) from None
            return list(struct.unpack(f"<{len(raw) // 2}h", raw))
        points = []
        for number, line in enumerate(text.splitlines(), 1):
            for token in line.partition("#")[0].replace(",", " ").split():
                try:
                    points.append(int(token))
                except ValueError:
                    raise ValueError(
                        f"{path}:{number}: not a point: {token!r}"
                    ) from None
        if not points:
            raise ValueError(f"{path}: no points")
        return points

    def data(self, data: bytes | list[int] | None = None, file: Optional[str] = None):
        """Write arbitrary waveform points to volatile ARB memory.

        Accepts up to 4096 points with values from -511 to 511, from `data` as
        a list of ints or pre-encoded bytes (see `list_to_bytes`), or from
        `file`, the path of a file with the points: text with ints separated by
        whitespace, commas or newlines ("#" starts a comment), or the little-endian
        signed 16-bit bytes of the points (used when the file is not valid
        text). Exactly one of `data` and `file` is required.
        """
        if (data is None) == (file is None):
            raise ValueError("exactly one of data and file is required")

        if file is not None:
            points = self._read_points(file)
            if len(points) > 4096:
                raise ValueError("Too many points")
            block = self.list_to_bytes(points)  # checks the value range
            self.device.write("DATA:DAC VOLATILE,0,", end=None)
            self.device.write_binary_block(block)
            self._info(
                "wrote %s points of data from %s to ARB waveform memory",
                len(points),
                file,
            )
            return

        if isinstance(data, bytes):
            if len(data) % 2:
                raise ValueError(
                    f"{len(data)} bytes are not a whole number of 16-bit values"
                )
            length = len(data) // 2
            if length > 4096:
                raise ValueError("Too many points")
            self.device.write("DATA:DAC VOLATILE,0,", end=None)
            self.device.write_binary_block(data)
        else:
            if len(data) > 4096:
                raise ValueError("Too many points")
            self._assert_list_values(data)
            self.device.write(f'DATA:DAC VOLATILE,0,{",".join(str(x) for x in data)}')
            length = len(data)
        self._info("wrote %s points of data to ARB waveform memory", length)

    def save(self, loc: int):
        """Save to memory location `loc`: 0-9 instrument state, 10-19 arbitrary waveform
        data."""
        if 0 <= loc <= 9:
            self._info("save instrument state to location %d", loc)
        elif 10 <= loc <= 19:
            self._info("save arbitrary waveform data to location %d", loc)
        else:
            raise ValueError("Invalid save location")
        self.device.write(f"*SAV {loc}")

    def recall(self, loc: int):
        """Recall from memory location `loc`: 0-9 instrument state, 10-19 arbitrary
        waveform data."""
        if 0 <= loc <= 9:
            self._info("recall instrument state from location %d", loc)
        elif 10 <= loc <= 19:
            self._info("recall arbitrary waveform data from location %d", loc)
        else:
            raise ValueError("Invalid save location")
        self.device.write(f"*RCL {loc}")


class AFG2105(AFG2005):
    MAX_FREQUENCY = 5 * 10e5

    class Modulation(Enum):
        AM = "AM"
        FM = "FM"
        FSK = "FSK"
        Sweep = "SWE"

    def modulation_state(self, mod: Modulation, state: Optional[bool] = None) -> bool:
        """Enable/disable or query modulation `mod` (AFG2105.Modulation); changes the
        output signal.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(f"SOUR:{mod.value}:STAT?")
            state = self.device.read_bool()
        else:
            self.device.write(f"SOUR:{mod.value}:STAT {self._bool_state(state)}")
        self._info("%s modulation %s", mod.name, state)
        return state

    class ModulationSource(Enum):
        Internal = "INT"
        External = "EXT"

    def modulation_source(
        self, mod: Modulation, source: Optional[ModulationSource] = None
    ) -> ModulationSource:
        """Set or query the source (AFG2105.ModulationSource) for modulation `mod`.

        Queries the current value if `source` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if source is None:
            self.device.write(f"SOUR:{mod.value}:SOUR?")
            source = self.ModulationSource(self.device.readline())
        else:
            self.device.write(f"SOUR:{mod.value}:SOUR {source.value}")
        self._info("%s modulation source %s", mod.name, source.name)
        return source

    def _assert_mod_function(self, mod):
        if mod not in (self.Modulation.AM, self.Modulation.FM):
            raise ValueError(f"Modulation function not applicable to {mod.name}")

    def modulation_function(
        self, mod: Modulation, fun: Optional[AFG2005.Function] = None
    ) -> AFG2005.Function:
        """Set or query the internal modulating waveform for AM/FM (Sine, Square or
        Ramp).

        Queries the current value if `fun` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_mod_function(mod)

        if fun is None:
            self.device.write(f"SOUR:{mod.value}:INT:FUNC?")
            fun = self.Function(self.device.readline())
        else:
            F = self.Function
            if fun not in (F.Sine, F.Square, F.Ramp):
                raise ValueError(f"Modulation function not applicable {fun.name}")
            self.device.write(f"SOUR:{mod.value}:INT:FUNC {fun.value}")
        self._info("%s modulation function: %s", mod.name, fun.name)
        return fun

    def modulation_frequency(
        self, mod: Modulation, freq: Optional[float] = None
    ) -> float:
        """Set or query the internal modulating frequency in Hz for AM/FM.

        0.002 to 20000 (default 100 Hz for AM, 10 Hz for FM).

        Queries the current value if `freq` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_mod_function(mod)

        if freq is None:
            self.device.write(f"SOUR:{mod.value}:INT:FREQ?")
            freq = self.device.read_float()
        else:
            if not 0.002 <= freq <= 20e3:
                raise ValueError(f"0.002 <= freq <= 20000 (got {freq})")
            self.device.write(f"SOUR:{mod.value}:INT:FREQ {freq}")
        self._info("%s modulation frequency: %g", mod.name, freq)
        return freq

    def modulation_depth(self, mod: Modulation, depth: Optional[float] = None) -> float:
        """Set or query the AM modulation depth in % (0 to 120); `mod` must be AM.

        Queries the current value if `depth` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mod is not self.Modulation.AM:
            raise ValueError("Modulation depth only applicable to AM")

        if depth is None:
            self.device.write(b"SOUR:AM:DEPT?")
            depth = self.device.read_float()
        else:
            if not 0 <= depth <= 120:
                raise ValueError(f"0 <= depth <= 120 (got {depth})")
            self.device.write(f"SOUR:AM:DEPT {depth}")
        self._info("AM modulation depth: %g", depth)
        return depth

    def modulation_deviation(
        self, mod: Modulation, dev: Optional[float] = None
    ) -> float:
        """Set or query the FM peak frequency deviation in Hz; `mod` must be FM.

        The deviation must not exceed the carrier frequency, and carrier + deviation
        must not exceed the maximum frequency + 1 kHz; otherwise the instrument reduces
        it to the maximum allowed and reports an out of range error. Default 100 Hz.

        Queries the current value if `dev` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mod is not self.Modulation.FM:
            raise ValueError("Modulation deviation only applicable to FM")

        if dev is None:
            self.device.write(b"SOUR:FM:DEV?")
            dev = self.device.read_float()
        else:
            self.device.write(f"SOUR:FM:DEV {dev}")
        self._info("FM modulation deviation: %g", dev)
        return dev

    def modulation_hop_frequency(
        self, mod: Modulation, freq: Optional[float] = None
    ) -> float:
        """Set or query the FSK hop frequency in Hz; `mod` must be FSK.

        Queries the current value if `freq` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mod is not self.Modulation.FSK:
            raise ValueError("Modulation hop frequency only applicable to FSK")

        if freq is None:
            self.device.write(b"SOUR:FSK:FREQ?")
            freq = self.device.read_float()
        else:
            self.device.write(f"SOUR:FSK:FREQ {freq}")
        self._info("FSK modulation hop frequency: %g", freq)
        return freq

    def modulation_rate(self, mod: Modulation, rate: Optional[float] = None) -> float:
        """Set or query the FSK (internal) rate or sweep rate in Hz; `mod` must be FSK
        or Sweep.

        Queries the current value if `rate` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mod not in (self.Modulation.FSK, self.Modulation.Sweep):
            raise ValueError(f"Modulation rate not applicable to {mod.name}")

        f = "FSK:INT" if mod is self.Modulation.FSK else "SWE"

        if rate is None:
            self.device.write(f"SOUR:{f}:RATE?")
            rate = self.device.read_float()
        else:
            self.device.write(f"SOUR:{f}:RATE {rate}")

        self._info("%s modulation rate: %g", mod.name, rate)
        return rate

    def modulation_startstop_frequency(
        self, mod: Modulation, freq: Optional[tuple[float, float]] = None
    ) -> tuple[float, float]:
        """Set or query the sweep start/stop frequencies in Hz as a (start, stop) tuple;
        `mod` must be Sweep.

        0.1 Hz to the model maximum (see `frequency`); a stop frequency below the start
        frequency sweeps down. Defaults 100 Hz and 1 kHz.

        Queries the current value if `freq` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mod is not self.Modulation.Sweep:
            raise ValueError("Modulation start/stop frequency only applicable to Sweep")

        if freq is None:
            self.device.write(b"SOUR:FREQ:STAR?")
            start = self.device.read_float()
            self.device.write(b"SOUR:FREQ:STOP?")
            stop = self.device.read_float()
            freq = (start, stop)
        else:
            for f in freq:
                self._assert_frequency(f)
            self.device.write(f"SOUR:FREQ:STAR {freq[0]}")
            self.device.write(f"SOUR:FREQ:STOP {freq[1]}")
        self._info("Sweep modulation start/stop frequency: %g/%g", *freq)
        return freq

    class ModulationSpacing(Enum):
        Linear = "LIN"
        Logarithmic = "LOG"

    def modulation_spacing(
        self, mod: Modulation, spac: Optional[ModulationSpacing] = None
    ) -> ModulationSpacing:
        """Set or query the sweep spacing (AFG2105.ModulationSpacing); `mod` must be
        Sweep.

        Queries the current value if `spac` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mod is not self.Modulation.Sweep:
            raise ValueError("Modulation spacing only applicable to Sweep")

        if spac is None:
            self.device.write(b"SOUR:SWE:SPAC?")
            spac = self.ModulationSpacing(self.device.readline())
        else:
            self.device.write(f"SOUR:SWE:SPAC {spac.value}")
        self._info("Sweep modulation spacing: %s", spac.name)
        return spac

    def counter(self, state: Optional[bool] = None) -> bool:
        """Enable/disable or query the frequency counter mode.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b"COUN:STAT?")
            state = bool(int(self.device.readline()))
        else:
            self.device.write(f"COUN:STAT {self._bool_state(state)}")
        self._info("counter mode %s", state)
        return state

    def gate(self, t: Optional[float] = None) -> float:
        """Set or query the frequency counter gate time in s: 0.01, 0.1, 1 or 10.

        The query answers 0 while `counter` is off.

        Queries the current value if `t` is None, otherwise sets it. Returns the queried
        value or the value passed in.
        """
        if t is None:
            self.device.write(b"COUN:GAT?")
            t = float(self.device.readline())
        else:
            if t not in (0.01, 0.1, 1, 10):
                raise ValueError(f"t must be one of [0.01, 0.1, 1, 10] (got {t})")
            self.device.write(f"COUN:GAT {t}")
        self._info("gate time %ss", t)
        return t

    def counter_value(self) -> float:
        """Query and return the frequency counter reading in Hz."""
        self.device.write(b"COUN:VAL?")
        val = self.device.read_float()
        self._info("counter value %sHz", val)
        return val


class AFG2012(AFG2005):
    MAX_FREQUENCY = 12 * 10e5


class AFG2112(AFG2105):
    MAX_FREQUENCY = 12 * 10e5


class AFG2025(AFG2005):
    MAX_FREQUENCY = 25 * 10e5


class AFG2125(AFG2105):
    MAX_FREQUENCY = 25 * 10e5
