#!/usr/bin/env python
from dataclasses import dataclass, field, make_dataclass
from enum import Enum
from typing import Optional
import time

from SCPI import SCPI
from SCPI.device import SerialDevice
from SCPI.waveform import Waveform

INF = float("9.9E+37")


class HP54600(SCPI):
    """HP/Agilent 54600 series oscilloscope.

    Set/query methods query the setting if its value argument is None, otherwise
    set it, and return the queried or passed value.
    Methods noted as clamping accept out-of-range values: the scope clamps them
    without an error, query again to see the value in use.
    """

    BAUDRATE = 9600  # default baudrate
    CHANNELS = 2
    # display sources besides the channels
    DISPLAY_SOURCES = ("PMEM1", "PMEM2")
    # full-scale time base range in s, the scope clamps other values silently
    TIMEBASE_RANGE = (20e-9, 50)
    TRIGGER_SOURCES = ("CHAN1", "CHAN2", "EXT", "LINE")
    # only the models with TV trigger have :VAUToscale, the 54600B answers -113;
    # :DISPlay:DATA? of the 54600B returns an empty block, :DISPlay:SOURce is a stub
    UNSUPPORTED = frozenset({"vautoscale", "display_data"})

    def __init__(self, device: SerialDevice | str, baudrate=BAUDRATE, **kwargs):
        super().__init__(device, baudrate=baudrate, **kwargs)

    def learn(self):
        """Return the instrument setup (*LRN?) as a binary block.

        The returned bytes can be used to restore the setup later.
        """
        self._info("learn")
        self.device.write(b"*LRN?")
        return self.device.read_binary_block()

    def options(self):
        """Query the installed interface module (*OPT?) and return the response string.

        "<n>,<revision>": n is 0 for the Basic Interface, 1 for the Test Automation and
        2 for the Measurement/Storage module, plus 50 with option 005; the revision is
        the software revision of the module, e.g. "2,A.01.33".
        """
        self._info("options")
        self.device.write(b"*OPT?")
        return self.device.readline()

    def recall(self, reg: int):
        """Recall an instrument setup from internal register `reg` (1-16)."""
        if not 1 <= reg <= 16:
            raise ValueError(f"register {reg} invalid")

        self._info("recall from register %s", reg)
        self.device.write(f"*RCL {reg}")

    def save(self, reg: int):
        """Save the current instrument setup to internal register `reg` (1-16)."""
        if not 1 <= reg <= 16:
            raise ValueError(f"register {reg} invalid")

        self._info("save to register %s", reg)
        self.device.write(f"*SAV {reg}")

    def service_request_enable(
        self, mask: Optional[SCPI.ServiceRequestRegister] = None
    ) -> SCPI.ServiceRequestRegister:
        """Set or query the Service Request Enable register mask (*SRE).

        Only MessageAvailable and EventSummaryBit can be enabled, the other bits are
        not used by these scopes and are ignored (read back to check). Queries the
        current mask if `mask` is None, otherwise sets it. Returns the queried value or
        the value passed in.
        """
        return super().service_request_enable(mask)

    def service_request_register(self) -> SCPI.ServiceRequestRegister:
        """Query the Status Byte register (*STB?) as flags, without clearing it.

        Only MessageAvailable, EventSummaryBit and RequestService are used by these
        scopes; errors don't set ErrorAvailable.
        """
        return super().service_request_register()

    # Root commands
    def astore(self):
        """Start acquisition in Autostore mode (:AST)."""
        self._info("astore")
        self.device.write(b":AST")

    def autoscale(self):
        """Autoscale the scope to the input signals (:AUT).

        Adjusts vertical, timebase and trigger settings automatically.
        """
        self._info("autoscale")
        self.device.write(b":AUT")

    def blank(self, disp: str):
        """Turn off (blank) the display of a source, e.g. "CHAN1" or "PMEM1"."""
        valid = [f"CHAN{c}" for c in range(1, self.CHANNELS + 1)]
        valid.extend(self.DISPLAY_SOURCES)
        disp = disp.upper()
        if disp not in valid:
            raise ValueError(f"invalid display source {disp!r}, valid: {valid}")
        self._info("blank %s", disp)
        self.device.write(f":BLAN {disp}")

    def digitize(self, channels: list[int]):
        """Acquire waveforms on the given channels (list of channel numbers, e.g. [1,
        2]).

        Use before reading waveform data; the scope stops after the acquisition
        completes. Further commands are only executed after it. In trigger mode
        Normal, Single or TV the acquisition waits for a trigger event and can't be
        aborted over RS-232 (the scope has to be power cycled), so the scope is first
        set running and checked for a trigger event during twice the time range plus
        0.2 s; without one a ValueError is raised and nothing is acquired. AutoLevel
        and Auto need no check.
        """
        for channel in channels:
            self._assert_channel(channel)
        self._assert_trigger()
        self._info("digitize %s", channels)
        self.device.write(f':DIG {",".join(f"CHAN{c}" for c in channels)}')

    def _assert_trigger(self):
        mode = self.trigger_mode()
        if mode in (self.TriggerMode.AutoLevel, self.TriggerMode.Auto):
            return
        self.run()
        self.ter()  # clear the trigger event register
        time.sleep(0.2 + 2 * self.timebase_range())
        if not self.ter():
            raise ValueError(
                f"no trigger event in trigger mode {mode.name}: digitize would wait "
                "for one and block the scope until it is power cycled; check "
                "trigger_source, trigger_level and the signal, or use "
                "trigger_mode(AutoLevel)"
            )

    def dither(self, state: Optional[bool] = None):
        """Set or query the dither state (bool).

        The 54600B (firmware A.01.33) switches dither on again while it acquires: OFF
        only holds while the scope is stopped (`stop`), the next `run` turns it on.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(":DITH?")
            state = self.device.read_bool()
        else:
            self.device.write(f":DITH {self._bool_state(state)}")
        self._info("dither %s", state)
        return state

    def erase(self, pmem: Optional[int] = None):
        """Erase pixel memory `pmem` (1 or 2), or the whole display if `pmem` is None.

        Returns `pmem`.
        """
        if pmem is None:
            self.device.write(b":ERAS")
        else:
            if not 1 <= pmem <= 2:
                raise ValueError(f"pixel memory does not exist: {pmem}")
            self.device.write(f":ERAS PMEM{pmem}")
        self._info("Erase pixel memory %s", pmem or "")
        return pmem

    def menu(self, menu: Optional[int] = None):
        """Set or query the displayed front-panel menu page (0-16).

        Queries the current value if `menu` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if menu is None:
            self.device.write(b":MENU?")
            menu = self.device.read_int()
        else:
            if not 0 <= menu <= 16:
                raise ValueError(f"menu does not exist: {menu}")
            self.device.write(f":MENU {menu}")
        self._info("menu page: %d", menu)
        return menu

    def merge(self, val: int):
        """Store (merge) the current display contents into pixel memory `val` (1 or 2).

        Takes about 7 s.
        """
        if not 1 <= val <= 2:
            raise ValueError(f"pixel memory does not exist: {val}")
        self.device.write(f":MERG PMEM{val}")
        self._info("store pixel memory %d", val)

    def print(self, highres: bool = False):
        """Print the screen and return the printer output as PCL bytes.

        Use `highres=True` for a high-resolution printout. May take several minutes.
        """
        self._info("printscreen (may take several minutes!)")
        self.device.write(f':PRIN?{"HIR" if highres else ""}')

        time.sleep(1)

        data = self.device.read_raw(223048 if highres else 19767)

        # discard final newline
        self.device.readline()

        return data

    # gpcl6 -dSAFER -dBATCH -dNOPAUSE -dNOOUTERSAVE -sDEVICE=pngmonod -r720 -sOutputFile=%.png %.pcl
    def print_to_file(self, filename, highres: bool = False, chunksize: int = 4096):
        """Print the screen and write the PCL printer data to `filename`.

        Use `highres=True` for a high-resolution printout. May take several minutes.
        """
        self._info("printscreen to file (may take several minutes!)")
        self.device.write(f':PRIN?{" HIR" if highres else ""}')

        time.sleep(1)

        length = 223048 if highres else 19767
        with open(filename, mode="wb") as f:
            while length > 0:
                length -= f.write(self.device.read_raw(min(length, chunksize)))

        # discard final newline
        self.device.readline()

        self._info("wrote %s", filename)

    def run(self):
        """Start continuous acquisition (:RUN)."""
        self._info("run")
        self.device.write(b":RUN")

    def status(self, channel: int) -> bool:
        """Return True if `channel` is turned on (:STATus?)."""
        self._assert_channel(channel)
        self.device.write(f":STAT? CHAN{channel}")
        state = self.device.read_bool()
        self._info("channel %d status: %s", channel, state)
        return state

    def stop(self):
        """Stop acquisition (:STOP)."""
        self._info("stop")
        self.device.write(b":STOP")

    def ter(self):
        """Query and clear the Trigger Event Register (:TER?).

        Returns True if a trigger has occurred since the last query.
        """
        self._info("ter")
        self.device.write(b":TER?")
        return self.device.read_bool()

    def vautoscale(self):
        """Autoscale for TV (video) triggering (:VAUT).

        Only on the models with TV trigger (54602, 54610, 54615, 54616).
        """
        if "vautoscale" in self.UNSUPPORTED:
            raise ValueError(f"TV autoscale not supported by {type(self).__name__}")
        self._info("TV trigger autoscale")
        self.device.write(b":VAUT")

    def view(self, channel: Optional[int] = None, pmem: Optional[int] = None):
        """Turn on display of a channel or a pixel memory (1 or 2).

        Specify exactly one of `channel` or `pmem`; `channel` takes precedence.
        """
        if channel is not None:
            self._assert_channel(channel)
            self.device.write(f":VIEW CHAN{channel}")
            self._info("displaying channel %d", channel)
        elif pmem is not None:
            if not 1 <= pmem <= 2:
                raise ValueError(f"pixel memory does not exist: {pmem}")
            self.device.write(f":VIEW PMEM{pmem}")
            self._info("displaying pixel memory %d", pmem)
        else:
            raise TypeError("specify channel or pmem")

    # ACQuire commands
    def acquire_complete(self, crit: Optional[int] = None):
        """Set or query the acquisition completion criterion in percent (0-100).

        Queries the current value if `crit` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if crit is None:
            self.device.write(b":ACQ:COMP?")
            crit = self.device.read_int()
        else:
            if not 0 <= crit <= 100:
                raise ValueError(f"0 <= crit <= 100 (got {crit})")
            self.device.write(f":ACQ:COMP {crit}")
        self._info("acquire criteria: %d", crit)
        return crit

    def acquire_count(self, count: Optional[int] = None):
        """Set or query the number of averages in Average acquire mode (8, 64 or 256).

        Queries the current value if `count` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if count is None:
            self.device.write(b":ACQ:COUN?")
            count = self.device.read_int()
        else:
            if count not in (8, 64, 256):
                raise ValueError(f"count must be one of [8, 64, 256] (got {count})")
            self.device.write(f":ACQ:COUN {count}")
        self._info("acquire count: %d", count)
        return count

    def acquire_points(self):
        """Query the number of data points in the current acquisition record."""
        self._info("acquire points?")
        self.device.write(b":ACQ:POIN?")
        return self.device.read_int()

    def acquire_setup(self):
        """Query the acquisition settings (type, count, points, complete) as a raw
        string."""
        self._info("acquire setup?")
        self.device.write(b":ACQ:SET?")
        return self.device.readline()
        # ACQuire:TYPE{NORM | AVER | PEAK}; COUNt<count_argument>; POINts<points_argument>; COMPlete<complete_argument><NL>

    class AcquireType(Enum):
        Normal = "NORM"
        Peak = "PEAK"
        Average = "AVER"

    def acquire_type(self, t: Optional[AcquireType] = None):
        """Set or query the acquisition mode (`AcquireType`: Normal, Peak, Average).

        Queries the current value if `t` is None, otherwise sets it. Returns the queried
        value or the value passed in.
        """
        if t is None:
            self.device.write(b":ACQ:TYPE?")
            t = self.AcquireType(self.device.readline())
        else:
            self.device.write(f":ACQ:TYPE {t.value}")
        self._info("acquire type: %s", t.name)
        return t

    # MEASure commands
    @dataclass(frozen=True)
    class Measurements:
        frequency: float
        period: float
        nwidth: float
        pwidth: float
        risetime: float
        falltime: float
        Vpp: float
        dutycycle: float
        Vrms: float
        Vmax: float
        Vmin: float
        Vtop: float
        Vbase: float
        Vavg: float
        Vamp: float
        Vovershoot: float
        Vpreshoot: float

    def measure_all(self) -> Measurements:
        """Run all automatic measurements on the measurement source.

        Returns a `Measurements` dataclass (frequency in Hz, times in s, voltages in V).
        """
        self.device.write(b":MEAS:ALL?")
        return self.Measurements(
            *[float(i) for i in self.device.readline().split(",")]
        )

    class Slope(Enum):
        Positive = "+"
        Negative = "-"

    DelayParameter = make_dataclass(
        "DelayParameter",
        [
            ("edge", int, field(default=1)),
            ("slope", Slope, field(default=Slope.Positive)),
        ],
        namespace={
            "__str__": lambda self: f"{self.edge if self.slope.value == '+' else -self.edge}"
        },
    )

    def measurement_delay_parameters(
        self, edges: Optional[list[DelayParameter]] = None
    ) -> list[DelayParameter]:
        """Set or query the edges used for the delay measurement.

        Takes a list of two `DelayParameter`, for channel 1 and channel 2: the edge
        number (1-5) and its `Slope`. Queries the current value if `edges` is None,
        otherwise sets it. Returns the queried value or the value passed in.
        """
        if edges is None:
            self.device.write(b":MEAS:DEF? DEL")
            # signed edge numbers, negative for a falling edge
            edges = []
            for value in self.device.readline().split(","):
                edge = int(float(value))
                slope = self.Slope.Negative if edge < 0 else self.Slope.Positive
                edges.append(self.DelayParameter(abs(edge), slope))
        else:
            if len(edges) != 2:
                raise ValueError(f"two edges are needed (got {len(edges)})")
            for e in edges:
                if not 1 <= e.edge <= 5:
                    raise ValueError(f"1 <= edge <= 5 (got {e.edge})")
            self.device.write(f":MEAS:DEF DEL,{edges[0]},{edges[1]}")
        self._info("measurement delay parameters: %s,%s", *edges)
        return edges

    class Thresholds(Enum):
        T1090 = "T1090"
        T2080 = "T2080"
        Voltage = "VOLTage"

    def measurement_thresholds(self, thresholds: Optional[Thresholds] = None):
        """Set or query the measurement threshold mode (`Thresholds`: T1090, T2080,
        Voltage).

        Queries the current value if `thresholds` is None, otherwise sets it. Returns
        the queried value or the value passed in.
        """
        if thresholds is None:
            self.device.write(b":MEAS:THR?")
            thresholds = self.Thresholds(self.device.readline())
        else:
            self.device.write(f":MEAS:THR {thresholds.value}")
        self._info("measurement thresholds: %s", thresholds.name)
        return thresholds

    def measurement_voltage_thresholds(
        self, lower: Optional[float] = None, upper: Optional[float] = None
    ):
        """Set or query the lower and upper measurement voltage thresholds in V.

        Each of `lower`/`upper` is queried if None, otherwise set. Returns (lower,
        upper).
        """
        if lower is None:
            self.device.write(b":MEAS:LOW?")
            lower = self.device.read_float()
        else:
            self.device.write(f":MEAS:LOW {lower}")

        if upper is None:
            self.device.write(b":MEAS:UPP?")
            upper = self.device.read_float()
        else:
            self.device.write(f":MEAS:UPP {upper}")

        self._info("measurement voltage thresholds: %g, %g", lower, upper)
        return lower, upper

    class Marker(Enum):
        TimeStart = "TSTA"
        TimeStop = "TSTO"
        PhaseStart = "PSTA"
        PhaseStop = "PSTO"
        VoltageStart = "VSTA"
        VoltageStop = "VSTO"
        VoltagePercentageStart = "VPSTA"
        VoltagePercentageStop = "VPSTO"

    def measurement_marker(self, marker: Marker, position: Optional[float] = None):
        """Set or query the position of a measurement marker (`Marker` enum).

        Time markers in s, voltage markers in V. Values out of range are clamped by the
        scope without an error, query again to see the value in use. Queries the current
        value if `position` is None, otherwise sets it. Returns the queried value or the
        value passed in.
        """
        if position is None:
            self.device.write(f":MEAS:{marker.value}?")
            position = self.device.read_float()
        else:
            _position = position
            if marker in (self.Marker.TimeStart, self.Marker.TimeStop):
                # TODO: needs M/U/N/P prefixes?
                _position = f"{position}S"
            self.device.write(f":MEAS:{marker.value} {_position}")
        self._info("marker %s at position: %g", marker.name, position)
        return position

    def measure_voltage_at(self, t: float):
        """Measure and return the voltage (V) at time `t` (s) relative to the
        trigger."""
        self._info("measure voltage at: %gs", t)
        self.device.write(f":MEAS:VTIM? {t}")
        return self.device.read_float()

    def measure_voltage_transition(
        self, voltage: float, slope: Slope, occurrence: int = 1
    ):
        """Return the time (s) at which the waveform crosses `voltage` (V).

        Uses the given `Slope` direction and the `occurrence`-th such crossing.
        """
        self.device.write(f":MEAS:TVOL? {voltage},{slope.value}{occurrence}")
        val = self.device.read_float()
        self._info(
            "voltage transition %d %s at %gV: %g", occurrence, slope.name, voltage, val
        )
        return val

    def measurement_scratch(self):
        """Clear all measurement results from the display (:MEAS:SCR)."""
        self._info("measurements scratch")
        self.device.write(b":MEAS:SCR")

    def measurement_set100(self):
        """Set the voltage percentage markers to 0% and 100% of the current waveform."""
        self._info("measurements set 100%")
        self.device.write(b":MEAS:SET100")

    def measurement_set360(self):
        """Set the phase markers to 0° and 360° of the current waveform period."""
        self._info("measurements set 360°")
        self.device.write(b":MEAS:SET360")

    def measurement_show(self, state: Optional[bool] = None):
        """Set or query whether measurement markers are shown on the display.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":MEAS:SHOW?")
            state = self.device.read_bool()
        else:
            self.device.write(f":MEAS:SHOW {self._bool_state(state)}")
        self._info("measurement show: %s", state)
        return state

    def measurement_source(self, channel: Optional[int] = None):
        """Set or query the channel used as the measurement source.

        Queries the current value if `channel` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if channel is None:
            self.device.write(b":MEAS:SOUR?")
            channel = int(self.device.readline().strip()[4:])
        else:
            self._assert_channel(channel)
            self.device.write(f":MEAS:SOUR CHAN{channel}")
        self._info("measurement source: %d", channel)
        return channel

    class Measurement(Enum):
        Delay = "DEL"  # Settings conflict
        DutyCycle = "DUTY"
        FallTime = "FALL"
        Frequency = "FREQ"
        NegativeWidth = "NWID"
        Overshoot = "OVER"
        Period = "PER"
        Phase = "PHAS"  # Settings conflict
        PositiveWidth = "PWID"
        Preshoot = "PRES"
        RiseTime = "RIS"
        TimeDelta = "TDEL"
        VAmplitude = "VAMP"
        VAverage = "VAV"
        VBase = "VBAS"
        VDelta = "VDEL"
        VMax = "VMAX"
        VMin = "VMIN"
        VTop = "VTOP"
        Vpp = "VPP"
        Vrms = "VRMS"

    def measurement_enable(self, measurement: Measurement):
        """Start the given `Measurement` and show it on the display without returning a
        result."""
        self._info(f"enable {measurement.name} measurement")
        self.device.write(f":MEAS:{measurement.value}")

    def measure(self, measurement: Measurement):
        """Perform the given `Measurement` on the measurement source and return the
        result.

        Result as float in the measurement's unit (V, s, Hz, % ...).
        """
        self._info(f"measure {measurement.name}")
        self.device.write(f":MEAS:{measurement.value}?")
        return self.device.read_float()

    # SYSTem commands
    def system_display(self, text: str):
        """Show `text` as a message on the scope display (:SYST:DSP)."""
        self._info("display %s", text)
        self.device.write(f':SYST:DSP "{text}"')

    # CHANnel commands
    @classmethod
    def _assert_channel(cls, channel: int, max_channel=None):
        if not 1 <= channel <= (max_channel or cls.CHANNELS):
            raise ValueError(f"channel {channel} invalid for selected function")

    def channel_BWlimit(self, channel: int, state: Optional[bool] = None):
        """Set or query the bandwidth limit filter of channel 1 or 2.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        # The bandwidth limit filter can be used on channels 1 and 2.
        self._assert_channel(channel, 2)

        if state is None:
            self.device.write(f":CHAN{channel}:BWL?")
            state = self.device.read_bool()
        else:
            self.device.write(f":CHAN{channel}:BWL {self._bool_state(state)}")
        self._info("channel %d bandwidth limit: %s", channel, state)
        return state

    class ChannelCoupling(Enum):
        AC = "AC"
        DC = "DC"
        GND = "GND"

    def channel_coupling(
        self, channel: int, coupling: Optional[ChannelCoupling] = None
    ):
        """Set or query the input coupling of a channel (`ChannelCoupling`: AC, DC,
        GND).

        Queries the current value if `coupling` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_channel(channel)

        if coupling is None:
            self.device.write(f":CHAN{channel}:COUP?")
            coupling = self.ChannelCoupling(self.device.readline())
        else:
            self.device.write(f":CHAN{channel}:COUP {coupling.value}")
        self._info("channel %d coupling: %s", channel, coupling.name)
        return coupling

    def channel_invert(self, channel: int, state: Optional[bool] = None):
        """Set or query signal inversion of channel 1 or 2.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        # You can set the inversion for channels 1 and 2.
        self._assert_channel(channel, 2)

        if state is None:
            self.device.write(f":CHAN{channel}:INV?")
            state = self.device.read_bool()
        else:
            self.device.write(f":CHAN{channel}:INV {self._bool_state(state)}")
        self._info("channel %d invert: %s", channel, state)
        return state

    class MathMode(Enum):
        Off = "OFF"
        Plus = "PLUS"
        Subtract = "SUBT"

    def channel_math(self, math: Optional[MathMode] = None):
        """Set or query the channel math function (`MathMode`: Off, Plus, Subtract).

        Queries the current value if `math` is None, otherwise sets it. Returns the
        queried value or the value passed in. Some firmware (e.g. 54600B A.01.33) only
        answers the query and rejects setting it with "Undefined header"; use the front
        panel there.
        """
        if math is None:
            self.device.write(b":CHAN:MATH?")
            math = self.MathMode(self.device.readline())
        else:
            self.device.write(f":CHAN:MATH {math.value}")
        self._info("channel math: %s", math.name)
        return math

    def channel_offset(self, channel: int, offset: Optional[float] = None):
        """Set or query the vertical offset of a channel in V.

        Values out of range are clamped by the scope without an error, query again to
        see the value in use.

        Queries the current value if `offset` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_channel(channel)

        if offset is None:
            self.device.write(f":CHAN{channel}:OFFS?")
            offset = self.device.read_float()
        else:
            self.device.write(f":CHAN{channel}:OFFS {offset}")
        self._info("channel %d offset: %g", channel, offset)
        return offset

    class ProbeAttenuation(Enum):
        X1 = "X1"
        X10 = "X10"
        X100 = "X100"

    def channel_probe(
        self, channel: int, attenuation: Optional[ProbeAttenuation] = None
    ):
        """Set or query the probe attenuation of a channel (`ProbeAttenuation`).

        Queries the current value if `attenuation` is None, otherwise sets it. Returns
        the queried value or the value passed in.
        """
        self._assert_channel(channel)

        if attenuation is None:
            self.device.write(f":CHAN{channel}:PROB?")
            attenuation = self.ProbeAttenuation(self.device.readline())
        else:
            self.device.write(f":CHAN{channel}:PROB {attenuation.value}")
        self._info("channel %d attenuation: %s", channel, attenuation.name)
        return attenuation

    def channel_range(self, channel: int, r: Optional[float] = None):
        """Set or query the full-scale vertical range of a channel in V (8 times the
        V/div).

        Values out of range are clamped by the scope without an error, query again to
        see the value in use.

        Queries the current value if `r` is None, otherwise sets it. Returns the queried
        value or the value passed in.
        """
        self._assert_channel(channel)

        if r is None:
            self.device.write(f":CHAN{channel}:RANG?")
            r = self.device.read_float()
        else:
            self.device.write(f":CHAN{channel}:RANG {r}")
        self._info("channel %d range: %g", channel, r)
        return r

    def channel_setup(self, channel: int):
        """Query all settings of a channel as a raw string."""
        self._assert_channel(channel)

        self._info("channel setup?")
        self.device.write(f":CHAN{channel}:SET?")
        return self.device.readline()

    def channel_vernier(self, channel: int, state: Optional[bool] = None):
        """Set or query the vernier (fine vertical adjustment) of channel 1 or 2.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        # You may select VERNier for channels 1 and 2.
        self._assert_channel(channel, 2)

        if state is None:
            self.device.write(f":CHAN{channel}:VERN?")
            state = self.device.read_bool()
        else:
            self.device.write(f":CHAN{channel}:VERN {self._bool_state(state)}")
        self._info("channel %d vernier: %s", channel, state)
        return state

    # TIMebase commands
    def timebase_delay(self, delay: Optional[float] = None):
        """Set or query the timebase delay (trigger to reference point) in s.

        Values out of range are clamped by the scope without an error, query again to
        see the value in use.

        Queries the current value if `delay` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if delay is None:
            self.device.write(b":TIM:DEL?")
            delay = self.device.read_float()
        else:
            self.device.write(f":TIM:DEL {delay}")
        self._info("timebase delay: %g", delay)
        return delay

    class TimebaseMode(Enum):
        Normal = "NORM"
        Delayed = "DEL"
        XY = "XY"
        Rolling = "ROLL"

    def timebase_mode(self, mode: Optional[TimebaseMode] = None):
        """Set or query the timebase mode (`TimebaseMode`: Normal, Delayed, XY,
        Rolling).

        Queries the current value if `mode` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mode is None:
            self.device.write(b":TIM:MODE?")
            mode = self.TimebaseMode(self.device.readline())
        else:
            self.device.write(f":TIM:MODE {mode.value}")
        self._info("timebase mode: %s", mode.name)
        return mode

    def timebase_range(self, r: Optional[float] = None):
        """Set or query the full-scale horizontal time range in s.

        10 times the time per division: 20e-9 to 50 (54610: from 10e-9); values outside
        are rejected, the scope would clamp them without an error. The scope selects
        the nearest available time base, query again to see it. Queries the current
        value if `r` is None, otherwise sets it. Returns the queried value or the value
        passed in.
        """
        if r is None:
            self.device.write(b":TIM:RANG?")
            r = self.device.read_float()
        else:
            lo, hi = self.TIMEBASE_RANGE
            if not lo <= r <= hi:
                raise ValueError(f"{lo} <= r <= {hi} (got {r})")
            self.device.write(f":TIM:RANG {r}")
        self._info("timebase range: %g", r)
        return r

    class TimebaseReference(Enum):
        Left = "LEFT"
        Center = "CENT"
        Right = "RIGH"

    def timebase_reference(self, ref: Optional[TimebaseReference] = None):
        """Set or query the timebase reference position (`TimebaseReference`: Left,
        Center, Right).

        Queries the current value if `ref` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if ref is None:
            self.device.write(b":TIM:REF?")
            ref = self.TimebaseReference(self.device.readline())
        else:
            self.device.write(f":TIM:REF {ref.value}")
        self._info("timebase reference: %s", ref.name)
        return ref

    def timebase_setup(self):
        """Query all timebase settings as a raw string."""
        self._info("timebase setup?")
        self.device.write(b":TIM:SET?")
        # 'TIMEBASE:MODE NORM;RANGE +1.52000000E-003;DELAY +0.00000000E+000;REF CENT;VERN OFF'
        return self.device.readline()

    def timebase_vernier(self, state: Optional[bool] = None):
        """Set or query the timebase vernier (fine horizontal adjustment).

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":TIM:VERN?")
            state = self.device.read_bool()
        else:
            self.device.write(f":TIM:VERN {self._bool_state(state)}")
        self._info("timebase vernier: %s", state)
        return state

    # TRIGger commands
    class TriggerMode(Enum):
        AutoLevel = "AUTL"
        Auto = "AUTO"
        Normal = "NORM"
        Single = "SING"
        TV = "TV"

    def trigger_mode(self, mode: Optional[TriggerMode] = None) -> TriggerMode:
        """Set or query the trigger mode (`TriggerMode`).

        AutoLevel and Auto trigger by themselves when no trigger event comes. Normal,
        Single and TV wait for a trigger event.

        Queries the current value if `mode` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mode is None:
            self.device.write(b":TRIG:MODE?")
            mode = self.TriggerMode(self.device.readline())
        else:
            self.device.write(f":TRIG:MODE {mode.value}")
        self._info("trigger mode: %s", mode.name)
        return mode

    def trigger_source(self, source: Optional[str] = None) -> str:
        """Set or query the trigger source.

        "CHAN1", "CHAN2", "EXT" or "LINE"; on the 54601/02 "CHAN1" to "CHAN4" or
        "LINE". Queries the current value if `source` is None, otherwise sets it.
        Returns the queried value or the value passed in.
        """
        if source is None:
            self.device.write(b":TRIG:SOUR?")
            source = self.device.readline()
        else:
            source = source.upper()
            if source not in self.TRIGGER_SOURCES:
                raise ValueError(
                    f"invalid trigger source {source!r}, valid: {self.TRIGGER_SOURCES}"
                )
            self.device.write(f":TRIG:SOUR {source}")
        self._info("trigger source: %s", source)
        return source

    def trigger_level(self, level: Optional[float] = None) -> float:
        """Set or query the trigger level in V.

        Values out of range are clamped by the scope without an error, query again to
        see the value in use. Queries the current value if `level` is None, otherwise
        sets it. Returns the queried value or the value passed in.
        """
        if level is None:
            self.device.write(b":TRIG:LEV?")
            level = self.device.read_float()
        else:
            self.device.write(f":TRIG:LEV {level}")
        self._info("trigger level: %g", level)
        return level

    def trigger_slope(self, slope: Optional[Slope] = None) -> Slope:
        """Set or query the trigger slope (`Slope`: Positive or Negative edge).

        Queries the current value if `slope` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if slope is None:
            self.device.write(b":TRIG:SLOP?")
            slope = {"POS": self.Slope.Positive, "NEG": self.Slope.Negative}[
                self.device.readline()
            ]
        else:
            self.device.write(f":TRIG:SLOP {slope.name[:3].upper()}")
        self._info("trigger slope: %s", slope.name)
        return slope

    # TRACe commands
    @classmethod
    def _assert_trace(cls, trace: int):
        if not 1 <= trace <= 100:
            raise ValueError(f"trace {trace} does not exist")

    def trace_clear(self, trace: int):
        """Clear trace memory `trace` (1-100)."""
        self._assert_trace(trace)

        self._info("trace clear %s", trace)
        self.device.write(f":TRAC:CLEAR {trace}")

    def trace_data(self, trace: int, data: Optional[bytes] = None):
        """Read or write the binary data of trace memory `trace` (1-100).

        The data are in the instrument's own format (e.g. 592 bytes, ending with a 16
        character label); write back only data read before. Queries if `data` is None,
        otherwise writes it. Returns the data bytes.
        """
        self._assert_trace(trace)

        if data is None:
            self.device.write(f":TRAC:DATA? {trace}")
            data = self.device.read_binary_block()
            self._debug("received %d bytes of data", len(data))
        else:
            self.device.write(f":TRAC:DATA {trace},", end=None)
            self.device.write_binary_block(data)
        self._info("trace data %s", trace)
        return data

    def trace_mode(self, trace: int, state: Optional[bool] = None):
        """Set or query whether trace memory `trace` (1-100) is displayed.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_trace(trace)

        if state is None:
            self.device.write(f":TRAC:MODE? {trace}")
            state = self.device.read_bool()
        else:
            self.device.write(f":TRAC:MODE {trace},{self._bool_state(state)}")
        self._info("trace mode %s: %s", trace, state)
        return state

    def trace_save(self, trace: int):
        """Save the current waveform to trace memory `trace` (1-100), non-volatile.

        Takes about 7 s.
        """
        self._assert_trace(trace)

        self._info("trace save %s", trace)
        self.device.write(f":TRAC:SAVE {trace}")

    # DISPlay commands
    def display_connect(self, state: Optional[bool] = None):
        """Set or query whether displayed sample points are connected with lines.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if state is None:
            self.device.write(b":DISP:CONN?")
            state = self.device.read_bool()
        else:
            self.device.write(f":DISP:CONN {self._bool_state(state)}")
        self._info("display connect: %s", state)
        return state

    def display_data(self, data: Optional[bytes] = None):
        """Read or write the display bitmap (16256 bytes).

        Not on the 54600/01/02: the 54600B (firmware A.01.33) returns an empty block,
        running or stopped, also with a filled and shown pixel memory. Queries if `data`
        is None, otherwise writes it. Returns the data bytes.
        """
        if "display_data" in self.UNSUPPORTED:
            raise ValueError(f"display data not supported by {type(self).__name__}")
        if data is None:
            self.device.write(b":DISP:DATA?")
            data = self.device.read_binary_block()
            self._debug("received %d bytes of display data", len(data))
        else:
            if len(data) != 16256:
                raise ValueError("display data must be 16256 bytes")
            self._debug("writing %d bytes of display data", len(data))
            self.device.write(b":DISP:DATA ", end=None)
            self.device.write_binary_block(data)
        self._info("display data")
        return data

    def display_row(self, row: Optional[int] = None):
        """Set or query the text row (1-20) used for subsequent `display_line` calls.

        Queries the current value if `row` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if row is None:
            self.device.write(b":DISP:ROW?")
            row = self.device.read_int()
        else:
            if not 1 <= row <= 20:
                raise ValueError(f"1 <= row <=  20 (got {row})")
            self.device.write(f":DISP:ROW {row}")
        self._info("display row: %s", row)
        return row

    def display_column(self, col: Optional[int] = None):
        """Set or query the text column (0-63) used for subsequent `display_line` calls.

        Queries the current value if `col` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if col is None:
            self.device.write(b":DISP:COL?")
            col = self.device.read_int()
        else:
            if not 0 <= col <= 63:
                raise ValueError(f"0 <= col <=  63 (got {col})")
            self.device.write(f":DISP:COL {col}")
        self._info("display column: %s", col)
        return col

    def display_clear(self):
        """Clear the user text area of the display."""
        self._info("clear user text area")
        self.device.write(b":DISP:TEXT BLAN")

    def display_line(self, text: str):
        """Write one line of `text` to the display at the current row/column."""
        self.device.write(f':DISP:LINE "{text}"')
        self._info("display text: %s", text)

    def display_lines(self, text: str):
        """Write multi-line `text` to the display, one `display_line` call per line."""
        for line in text.splitlines():
            self.display_line(line)

    class GridType(Enum):
        On = "ON"
        Off = "OFF"
        Simple = "SIMP"
        TV = "TV"

    def display_grid(self, grid: Optional[GridType] = None):
        """Set or query the display graticule (`GridType`: On, Off, Simple, TV).

        Queries the current value if `grid` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if grid is None:
            self.device.write(b":DISP:GRID?")
            grid = self.GridType(self.device.readline())
        else:
            self.device.write(f":DISP:GRID {grid.value}")
        self._info("display grid type: %s", grid.name)
        return grid

    def display_inverse(self, inverse: Optional[bool] = None):
        """Set or query whether subsequently written display text is shown inverse.

        Queries the current value if `inverse` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if inverse is None:
            self.device.write(b":DISP:INV?")
            inverse = self.device.read_bool()
        else:
            self.device.write(f":DISP:INV {self._bool_state(inverse)}")
        self._info("display inverse: %s", inverse)
        return inverse

    def display_pixel(self, xy: tuple[int, int], intensity: Optional[int] = None):
        """Set or query the intensity of the display pixel at `xy` (x, y).

        Queries the current value if `intensity` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if intensity is None:
            self.device.write(f":DISP:PIX? {xy[0]},{xy[1]}")
            intensity = self.device.read_int()
        else:
            self.device.write(f":DISP:PIX {xy[0]},{xy[1]},{intensity}")
        self._info("display pixel intensity: %s,%s: %s", xy[0], xy[1], intensity)
        return intensity

    # WAVeform commands
    class ByteOrder(Enum):
        LSBfirst = "LSBF"
        MSBfirst = "MSBF"

    def waveform_byteorder(self, order: Optional[ByteOrder] = None):
        """Set or query the byte order of WORD waveform data (`ByteOrder`: LSBfirst,
        MSBfirst).

        Queries the current value if `order` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if order is None:
            self.device.write(b":WAV:BYT?")
            order = self.ByteOrder(self.device.readline())
        else:
            self.device.write(f":WAV:BYT {order.value}")
        self._info("waveform byteorder: %s", order.name)
        return order

    def waveform_data(self, data: Optional[bytes] = None):
        """Return the raw samples of the current waveform source as bytes (or write
        `data`).

        Encoding follows `waveform_format`; scale with `waveform_preamble`:
        voltage = (raw - yreference) * yincrement + yorigin,
        time = (index - xreference) * xincrement + xorigin.
        Some firmware (e.g. 54600B A.01.33) only answers the query and rejects writing
        with "Undefined header"; `trace_data` can store a waveform there.
        """
        if data is None:
            self.device.write(b":WAV:DATA?")
            data = self.device.read_binary_block()
        else:
            self.device.write(b":WAV:DATA ", end=None)
            self.device.write_binary_block(data)
        self._info("waveform data %d bytes", len(data))
        return data

    class WaveformFormat(Enum):
        Ascii = "ASC"
        Word = "WORD"
        Byte = "BYTE"

    def waveform_format(self, form: Optional[WaveformFormat] = None):
        """Set or query the waveform data format (`WaveformFormat`: Ascii, Word, Byte).

        Queries the current value if `form` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if form is None:
            self.device.write(b":WAV:FORM?")
            form = self.WaveformFormat(self.device.readline())
        else:
            self.device.write(f":WAV:FORM {form.value}")
        self._info("waveform format: %s", form.name)
        return form

    def waveform_points(self, points: Optional[int] = None):
        """Set or query the number of points returned by `waveform_data`.

        Queries the current value if `points` is None, otherwise sets it. Returns the
        queried value or the value passed in. The channel selected with
        `waveform_source` must be turned on, the instrument doesn't answer the query
        otherwise.
        """
        if points is None:
            self.device.write(b":WAV:POIN?")
            points = self.device.read_int()
        else:
            self.device.write(f":WAV:POIN {points}")
        self._info("waveform points: %d", points)
        return points

    @dataclass(frozen=True)
    class WaveformPreamble:
        format: "HP54600.WaveformFormat"
        type: "HP54600.AcquireType"
        points: int
        xincrement: float
        xorigin: float
        xreference: int
        yincrement: float
        yorigin: float
        yreference: int

    def waveform_preamble(self) -> WaveformPreamble:
        """Query the scaling info of the current waveform source as a
        `WaveformPreamble`.

        voltage = (raw - yreference) * yincrement + yorigin;
        time = (index - xreference) * xincrement + xorigin (V, s).
        """
        self.device.write(b":WAV:PRE?")

        F = self.WaveformFormat
        T = self.AcquireType

        line = self.device.readline()
        data = line.split(",")

        try:
            return self.WaveformPreamble(
                {0: F.Ascii, 1: F.Byte, 2: F.Word}[int(data[0])],
                {0: T.Average, 1: T.Normal, 2: T.Peak}[int(data[1])],
                int(data[2]),
                float(data[4]),
                float(data[5]),
                int(data[6]),
                float(data[7]),
                float(data[8]),
                int(data[9]),
            )
        except (KeyError, ValueError, IndexError) as e:
            raise ValueError(f"invalid waveform preamble response: {line!r}") from e

    def waveform_source(self, source: Optional[int] = None, function: bool = False):
        """Set or query the channel (or function if `function=True`) used as waveform
        source.

        Queries the current value if `source` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if source is None:
            self.device.write(f':WAV:SOUR{":FUNC" if function else ""}?')
            source = int(self.device.readline().strip()[4:])
        else:
            self.device.write(f':WAV:SOUR{":FUNC " if function else " CHAN"}{source}')
        self._info("waveform source: %d", source)
        return source

    def waveform_type(self):
        """Query the acquisition type of the current waveform data (`AcquireType`)."""
        self.device.write(b":WAV:TYPE?")
        t = self.AcquireType(self.device.readline())
        self._info("waveform type: %s", t.name)
        return t

    def waveform_xincrement(self) -> float:
        """Query the time between consecutive waveform samples in s.

        Query only, also part of `waveform_preamble`.
        """
        self.device.write(b":WAV:XINC?")
        val = self.device.read_float()
        self._info("waveform X increment: %g", val)
        return val

    def waveform_xorigin(self) -> float:
        """Query the time of the first waveform sample (relative to trigger) in s.

        Query only, also part of `waveform_preamble`.
        """
        self.device.write(b":WAV:XOR?")
        val = self.device.read_float()
        self._info("waveform X origin: %g", val)
        return val

    def waveform_xreference(self) -> int:
        """Query the sample index the X origin refers to (normally 0).

        Query only, also part of `waveform_preamble`.
        """
        self.device.write(b":WAV:XREF?")
        val = self.device.read_int()
        self._info("waveform X reference: %d", val)
        return val

    def waveform_yincrement(self) -> float:
        """Query the voltage per raw waveform data unit in V.

        Query only, also part of `waveform_preamble`.
        """
        self.device.write(b":WAV:YINC?")
        val = self.device.read_float()
        self._info("waveform Y increment: %g", val)
        return val

    def waveform_yorigin(self) -> float:
        """Query the voltage at the Y reference raw value in V.

        Query only, also part of `waveform_preamble`.
        """
        self.device.write(b":WAV:YOR?")
        val = self.device.read_float()
        self._info("waveform Y origin: %g", val)
        return val

    def waveform_yreference(self) -> int:
        """Query the raw data value corresponding to the Y origin voltage.

        Query only, also part of `waveform_preamble`.
        """
        self.device.write(b":WAV:YREF?")
        val = self.device.read_int()
        self._info("waveform Y reference: %d", val)
        return val

    def read_waveform(
        self, channel: int, points: Optional[int] = None, digitize: bool = True
    ) -> Waveform:
        """Capture the waveform of `channel` and return it scaled to V and s.

        With `digitize` a new acquisition is made and the scope is set running
        again afterwards; without it the data currently shown (e.g. a stopped
        single shot) is read. `points` sets the number of samples (e.g. 100, 200,
        250, 400, 500, 800, 1000, 2000, 4000), default is the current setting; it
        stays set afterwards (`waveform_points`). 4000 needs vectors turned off
        (`display_connect`). The channel must be turned on. With `digitize` in trigger
        mode Normal, Single or TV a trigger event is needed, see `digitize`.
        """
        if not self.status(channel):
            raise ValueError(f"channel {channel} is off, turn it on with view()")
        self.waveform_source(channel)
        self.waveform_format(self.WaveformFormat.Byte)
        if points is not None:
            self.waveform_points(points)
            actual = self.waveform_points()
            if actual != points:
                hint = (
                    " (4000 points need vectors off: display_connect(False))"
                    if points == 4000
                    else ""
                )
                raise ValueError(
                    f"{points} points not accepted by the scope, still {actual}{hint}"
                )
        try:
            if digitize:
                self.digitize([channel])
            pre = self.waveform_preamble()
            raw = self.waveform_data()
        finally:
            if digitize:
                self.run()

        values = [(b - pre.yreference) * pre.yincrement + pre.yorigin for b in raw]
        x_origin = pre.xorigin - pre.xreference * pre.xincrement
        self._info("read waveform channel %d: %d points", channel, len(values))
        return Waveform(
            f"CHAN{channel}", pre.xincrement, x_origin, values, y_increment=pre.yincrement
        )


class HP54601(HP54600):
    CHANNELS = 4
    TRIGGER_SOURCES = ("CHAN1", "CHAN2", "CHAN3", "CHAN4", "LINE")

    class ChannelRange(Enum):
        Low = "LOW"
        High = "HIGH"

    def channel_range(self, channel: int, r: Optional[float | ChannelRange] = None):
        """Set or query the vertical range of a channel (1-4).

        Channels 1-2: full-scale range in V. Channels 3-4: `ChannelRange` (Low, High).
        Queries the current value if `r` is None, otherwise sets it. Returns the queried
        value or the value passed in.
        """
        self._assert_channel(channel)

        if channel <= 2:
            if r is None:
                self.device.write(f":CHAN{channel}:RANG?")
                r = self.device.read_float()
            else:
                self.device.write(f":CHAN{channel}:RANG {r}")
            self._info("channel %d range: %g", channel, r)
        else:
            if r is None:
                self.device.write(f":CHAN{channel}:RANG?")
                r = self.ChannelRange(self.device.readline())
            else:
                self.device.write(f":CHAN{channel}:RANG {r.value}")
            self._info("channel %d range: %s", channel, r.name)
        return r


class HP54602(HP54601):
    UNSUPPORTED = frozenset({"display_data"})


class HP54610(HP54600):
    DISPLAY_SOURCES = ("PMEM1", "PMEM2", "EXT")
    TIMEBASE_RANGE = (10e-9, 50)
    UNSUPPORTED = frozenset()

    class Impedance(Enum):
        Fifty = "FIFT"
        High = "ONEM"

    def channel_input(self, channel: int, impedance: Optional[Impedance] = None):
        """Set or query the input impedance of a channel (`Impedance`: Fifty = 50 Ohm,
        High = 1 MOhm).

        Queries the current value if `impedance` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_channel(channel)

        if impedance is None:
            self.device.write(f":CHAN{channel}:INP?")
            impedance = self.Impedance(self.device.readline())
        else:
            self.device.write(f":CHAN{channel}:INP {impedance.value}")
        self._info("channel %d input impedance: %s", channel, impedance.name)
        return impedance

    class PMode(Enum):
        Manual = "MAN"
        Auto = "AUT"

    # For the 54610, 54615 and 54616 oscilloscopes
    def probe_mode(self, channel: int, mode: Optional[PMode] = None):
        """Set or query the probe attenuation mode of a channel (`PMode`: Manual, Auto).

        Queries the current value if `mode` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_channel(channel)

        if mode is None:
            self.device.write(f":CHAN{channel}:PROB?")
            mode = self.PMode(self.device.readline())
        else:
            self.device.write(f":CHAN{channel}:PROB {mode.value}")
        self._info("channel %d probe mode: %s", channel, mode.name)
        return mode

    # For the 54610, 54615 and 54616
    class ProbeAttenuation(Enum):
        X1 = "X1"
        X10 = "X10"
        X20 = "X20"
        X100 = "X100"

    # For the 54610, 54615 and 54616 oscilloscopes
    def channel_protect(self, channel: int, state: Optional[bool] = None):
        """Set or query the 50 Ohm input overload protection of a channel.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_channel(channel)

        if state is None:
            self.device.write(f":CHAN{channel}:PROT?")
            state = self.device.readline()
        else:
            self.device.write(f":CHAN{channel}:PROT {self._bool_state(state)}")
        self._info("channel %d protection: %s", channel, state)
        return state

    # For the 54610, 54615 and 54616 oscilloscopes
    def channel_skew(self, channel: int, skew: Optional[float] = None):
        """Set or query the channel 2 skew (delay relative to channel 1) in s.

        Only channel 2 is allowed. Queries the current value if `skew` is None,
        otherwise sets it. Returns the queried value or the value passed in.
        """
        if channel != 2:
            raise ValueError("channel skew only applicable to channel 2")

        if skew is None:
            self.device.write(b":CHAN2:SKEW?")
            skew = self.device.read_float()
        else:
            self.device.write(f":CHAN2:SKEW {skew}")
        self._info("channel skew: %g", skew)
        return skew


class HP54616C(HP54610):
    DISPLAY_SOURCES = ("PMEM1", "PMEM2")

    class Palette(Enum):
        Default = 0
        Alternate1 = 1
        Alternate2 = 2
        Alternate3 = 3
        Inverse1 = 4
        Inverse2 = 5
        Monochrome = 6

    # This command is only valid for 54616C
    def display_palette(self, palette: Optional[Palette] = None):
        """Set or query the color palette of the display (`Palette` enum).

        Queries the current value if `palette` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if palette is None:
            self.device.write(b":DISP:PAL?")
            palette = self.Palette(self.device.readline())
        else:
            self.device.write(f":DISP:PAL {palette.value}")
        self._info("display palette: %s", palette.name)
        return palette
