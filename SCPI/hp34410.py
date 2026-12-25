#!/usr/bin/env python
import re
import struct
from enum import Enum, IntFlag
from typing import Optional

from SCPI.device import Device
from SCPI.hp344xx import HP344xx

_F = HP344xx.Function


class HP34410A(HP344xx):
    """Agilent 34410A 6½ digit multimeter over USB (usbtmc) or LAN (port 5025)."""

    DEFAULT_PORT = 5025

    FUNCTIONS = frozenset(set(_F) - {_F.VoltageRatio})
    RANGE_FUNCTIONS = frozenset(
        {_F.Voltage, _F.VoltageAC, _F.Current, _F.CurrentAC, _F.Resistance,
         _F.FResistance, _F.Frequency, _F.Period, _F.Capacitance}
    )  # fmt: skip
    RESOLUTION_FUNCTIONS = frozenset(
        {_F.Voltage, _F.Current, _F.Resistance, _F.FResistance}
    )
    NPLC_FUNCTIONS = frozenset(
        {_F.Voltage, _F.Current, _F.Resistance, _F.FResistance, _F.Temperature}
    )
    NPLC_VALUES = (0.006, 0.02, 0.06, 0.2, 1, 2, 10, 100)
    FREQUENCY_APERTURES = (0.001, 0.01, 0.1, 1)
    # functions with a continuously variable aperture instead of NPLC
    APERTURE_FUNCTIONS = NPLC_FUNCTIONS
    NULL_FUNCTIONS = frozenset(set(_F) - {_F.VoltageRatio, _F.Continuity, _F.Diode})
    PEAK_FUNCTIONS = frozenset({_F.Voltage, _F.VoltageAC, _F.Current, _F.CurrentAC})
    STATES = range(5)

    def __init__(self, device: Device | str, **kwargs):
        kwargs.setdefault("port", self.DEFAULT_PORT)
        super().__init__(device, **kwargs)

    def abort(self):
        """Abort a measurement in progress and return to idle (ABORt)."""
        self._info("abort")
        self.device.write("ABOR")

    def system_preset(self):
        """Preset the meter (SYSTem:PRESet), like *RST but optimized for front panel
        use."""
        self._info("system preset")
        self.device.write("SYST:PRES")

    def learn(self) -> str:
        """Return the complete instrument setup as a string of SCPI commands (*LRN?)."""
        setup = self._query("*LRN?")
        self._info("learn: %s", setup)
        return setup

    # Measurement configuration
    def _assert_aperture(self, function: HP344xx.Function, seconds: float):
        if function in self.APERTURE_FUNCTIONS:
            self._assert_range("seconds", seconds, 100e-6, 1)
        else:
            super()._assert_aperture(function, seconds)

    def aperture_enabled(self, function: HP344xx.Function) -> bool:
        """Return True if `function` uses the aperture instead of NPLC
        (APERture:ENABled?).

        Setting an aperture enables it, setting NPLC or a resolution disables it.
        """
        self._assert_function(function, self.APERTURE_FUNCTIONS)
        enabled = self._query_bool(f"{function.value}:APER:ENAB?")
        self._info("%s aperture enabled: %s", function.name, enabled)
        return enabled

    def null(self, function: HP344xx.Function, state: Optional[bool] = None) -> bool:
        """Enable, disable or query the null of `function` (NULL:STATe).

        The value subtracted from each reading is set with `null_value()` (0 after a
        reset), it is not measured automatically. `configure()` and `measure()` switch
        the null off. This per-function null is recommended over `Math.Null`; both add
        up. Not for VoltageRatio, Continuity and Diode.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, self.NULL_FUNCTIONS)
        if state is None:
            state = self._query_bool(f"{function.value}:NULL?")
        else:
            self.device.write(f"{function.value}:NULL {self._bool_state(state)}")
        self._info("%s null: %s", function.name, state)
        return state

    def null_value(
        self, function: HP344xx.Function, value: Optional[float] = None
    ) -> float:
        """Set or query the null value of `function` (NULL:VALue).

        In the unit of the function, up to +/-120 % of the highest range (+/-1200 V).
        The value is only used while `null(function, True)` is on; setting it doesn't
        switch the null on.

        Queries the current value if `value` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, self.NULL_FUNCTIONS)
        if value is None:
            value = self._query_float(f"{function.value}:NULL:VAL?")
        else:
            self.device.write(f"{function.value}:NULL:VAL {value}")
        self._info("%s null value: %g", function.name, value)
        return value

    def offset_compensation(
        self, function: HP344xx.Function, state: Optional[bool] = None
    ) -> bool:
        """Enable, disable or query offset compensation of a resistance function
        (OCOMpensated).

        Removes thermal EMFs from the 100 Ohm to 100 kOhm ranges. Resistance and
        FResistance share one setting.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, (_F.Resistance, _F.FResistance))
        if state is None:
            state = self._query_bool(f"{function.value}:OCOM?")
        else:
            self.device.write(f"{function.value}:OCOM {self._bool_state(state)}")
        self._info("%s offset compensation: %s", function.name, state)
        return state

    def ac_bandwidth(
        self, function: HP344xx.Function, bandwidth: Optional[float] = None
    ) -> float:
        """Set or query the ac filter of `function` by the lowest expected frequency in
        Hz (BANDwidth).

        `bandwidth` is 3 (slow), 20 (medium) or 200 (fast). `function` is VoltageAC or
        CurrentAC, each has its own setting (`detector_bandwidth` sets both).

        Queries the current value if `bandwidth` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, (_F.VoltageAC, _F.CurrentAC))
        if bandwidth is None:
            bandwidth = self._query_float(f"{function.value}:BAND?")
        else:
            self._assert_choice("bandwidth", bandwidth, (3, 20, 200))
            self.device.write(f"{function.value}:BAND {bandwidth}")
        self._info("%s ac filter: %g Hz", function.name, bandwidth)
        return bandwidth

    def frequency_low_cutoff(
        self, function: HP344xx.Function, hertz: Optional[float] = None
    ) -> float:
        """Set or query the lowest expected frequency of a frequency or period
        measurement in Hz (RANGe:LOWer).

        `hertz` is 3, 20 or 200; it sets the measurement timeout. Frequency and Period
        share one setting.

        Queries the current value if `hertz` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, (_F.Frequency, _F.Period))
        if hertz is None:
            hertz = self._query_float(f"{function.value}:RANG:LOW?")
        else:
            self._assert_choice("hertz", hertz, (3, 20, 200))
            self.device.write(f"{function.value}:RANG:LOW {hertz}")
        self._info("%s low frequency cutoff: %g Hz", function.name, hertz)
        return hertz

    def peak_detection(
        self, function: HP344xx.Function, state: Optional[bool] = None
    ) -> bool:
        """Enable, disable or query peak detection of a voltage or current function
        (PEAK:STATe).

        Setting it requires `function` to be the active function. Switched off by a
        function change, `configure()` and `reset()`. Read the peaks with `fetch_peak()`
        after a measurement.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_function(function, self.PEAK_FUNCTIONS)
        if state is None:
            state = self._query_bool(f"{function.value}:PEAK:STAT?")
        else:
            self.device.write(f"{function.value}:PEAK:STAT {self._bool_state(state)}")
        self._info("%s peak detection: %s", function.name, state)
        return state

    def _nothing_to_fetch(self) -> bool:
        # DATA:POIN? is answered immediately, 0 can also mean still measuring
        R = self.OperationRegister
        busy = self.operation_condition() & (R.Measuring | R.WaitingForTrigger)
        return not busy and super()._nothing_to_fetch()

    def fetch_peak(self, function: HP344xx.Function) -> dict[str, float]:
        """Return the peak values of the last measurement with peak detection
        (FETCh:...:PEAK).

        `function` is Voltage, VoltageAC, Current or CurrentAC; it must be the active
        function and `peak_detection(function)` must be on, otherwise ValueError is
        raised (the meter would not answer, -230 Data stale). Dc functions return
        minimum, maximum and peak_to_peak, ac functions only peak_to_peak, in V or A;
        9.91e37 before the first reading with peak detection.
        """
        self._assert_function(function, self.PEAK_FUNCTIONS)
        if self.function() is not function or not self.peak_detection(function):
            raise ValueError(
                f"no peak values for {function.name}: select it with function() "
                "and enable peak_detection() before the measurement"
            )
        command = f"FETC:{function.value}"
        peaks = {}
        if function in (_F.Voltage, _F.Current):
            peaks["minimum"] = self._query_float(f"{command}:PEAK:MIN?")
            peaks["maximum"] = self._query_float(f"{command}:PEAK:MAX?")
        peaks["peak_to_peak"] = self._query_float(f"{command}:PTP?")
        self._info("%s peaks: %s", function.name, peaks)
        return peaks

    # Temperature
    class Transducer(Enum):
        FRTD = "FRTD"  # 4-wire RTD
        RTD = "RTD"  # 2-wire RTD
        FThermistor = "FTH"  # 4-wire thermistor
        Thermistor = "THER"  # 2-wire thermistor

    def _parse_configuration(
        self, function: HP344xx.Function, params: list[str]
    ) -> HP344xx.Configuration:
        if function is not _F.Temperature:
            return super()._parse_configuration(function, params)
        # "FRTD,85,+1.00000000E+00,+3.00000000E-07", the range is not used
        transducer, type, _, resolution = params
        return self.Configuration(
            function,
            resolution=float(resolution),
            transducer=self.Transducer(transducer),
            transducer_type=int(type),
        )

    def _transducer_args(self, transducer: Transducer, type: Optional[int]) -> str:
        if transducer is self.Transducer.FThermistor:
            raise ValueError(
                "configure a 4-wire thermistor with temperature_transducer"
            )
        if type is not None:
            self._check_transducer_type(transducer, type)
        return f" {transducer.value},{'DEF' if type is None else type}"

    def _check_transducer_type(self, transducer: Transducer, type: int):
        if transducer in (self.Transducer.RTD, self.Transducer.FRTD):
            self._assert_choice("type", type, (85,))
        else:
            self._assert_choice("type", type, (2252, 5000, 10000))

    def configure_temperature(
        self, transducer: Transducer, type: Optional[int] = None
    ) -> HP344xx.Configuration:
        """Configure a temperature measurement (CONFigure:TEMPerature).

        `transducer` is `Transducer.FRTD`, `RTD` or `Thermistor`; FThermistor is not
        accepted here, configure Thermistor and select FThermistor with
        `temperature_transducer()`. `type` is 85 for RTDs (alpha 0.00385) or 2252, 5000
        or 10000 (Ohm at 25 °C) for thermistors (None selects the default). Returns the
        resulting configuration.
        """
        args = self._transducer_args(transducer, type)
        self._info("configure temperature%s", args)
        self.device.write(f"CONF:TEMP{args}")
        return self.configure()

    def measure_temperature(
        self, transducer: Transducer, type: Optional[int] = None
    ) -> float:
        """Configure a temperature measurement and take a reading
        (MEASure:TEMPerature?).

        Arguments as for `configure_temperature`. Returns the temperature in the
        `temperature_unit`; an open sensor returns +9.9e37 (RTD) or -9.9e37
        (thermistor).
        """
        args = self._transducer_args(transducer, type)
        self._info("measure temperature%s", args)
        self.device.write(f"MEAS:TEMP?{args}")
        return self._read_readings()

    def temperature_transducer(
        self, transducer: Optional[Transducer] = None
    ) -> Transducer:
        """Set or query the temperature transducer (TEMPerature:TRANsducer:TYPE).

        Queries the current value if `transducer` is None, otherwise sets it. Returns
        the queried value or the value passed in.
        """
        if transducer is None:
            transducer = self.Transducer(self._query("TEMP:TRAN:TYPE?"))
        else:
            self.device.write(f"TEMP:TRAN:TYPE {transducer.value}")
        self._info("temperature transducer: %s", transducer.name)
        return transducer

    def rtd_reference(
        self, transducer: Transducer, ohms: Optional[float] = None
    ) -> float:
        """Set or query the nominal resistance R0 of an RTD in Ohm
        (TEMPerature:TRANsducer:RTD:RESistance).

        `transducer` is `Transducer.RTD` or `FRTD`, both share one setting. Queries the
        current value if `ohms` is None, otherwise sets it (49 to 2100). Returns the
        queried value or the value passed in.
        """
        self._assert_choice(
            "transducer", transducer, (self.Transducer.RTD, self.Transducer.FRTD)
        )
        command = f"TEMP:TRAN:{transducer.value}:RES"
        if ohms is None:
            ohms = self._query_float(f"{command}?")
        else:
            self._assert_range("ohms", ohms, 49, 2100)
            self.device.write(f"{command} {ohms}")
        self._info("%s R0: %g Ohm", transducer.name, ohms)
        return ohms

    def transducer_type(
        self, transducer: Transducer, type: Optional[int] = None
    ) -> int:
        """Set or query the type of an RTD or thermistor
        (TEMPerature:TRANsducer:...:TYPE).

        RTDs: 85 (alpha 0.00385). Thermistors: 2252, 5000 or 10000 (Ohm at 25 °C).
        Thermistor and FThermistor share one setting.

        Queries the current value if `type` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        command = f"TEMP:TRAN:{transducer.value}:TYPE"
        if type is None:
            type = self._query_int(f"{command}?")
        else:
            self._check_transducer_type(transducer, type)
            self.device.write(f"{command} {type}")
        self._info("%s type: %d", transducer.name, type)
        return type

    def rtd_offset_compensation(
        self, transducer: Transducer, state: Optional[bool] = None
    ) -> bool:
        """Enable, disable or query offset compensation of an RTD measurement
        (TEMPerature:TRANsducer:RTD:OCOMpensated).

        `transducer` is `Transducer.RTD` or `FRTD`, both share one setting.

        Queries the current value if `state` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_choice(
            "transducer", transducer, (self.Transducer.RTD, self.Transducer.FRTD)
        )
        command = f"TEMP:TRAN:{transducer.value}:OCOM"
        if state is None:
            state = self._query_bool(f"{command}?")
        else:
            self.device.write(f"{command} {self._bool_state(state)}")
        self._info("%s offset compensation: %s", transducer.name, state)
        return state

    class TemperatureUnit(Enum):
        Celsius = "C"
        Fahrenheit = "F"
        Kelvin = "K"

    def temperature_unit(
        self, unit: Optional[TemperatureUnit] = None
    ) -> TemperatureUnit:
        """Set or query the unit of temperature readings (UNIT:TEMPerature).

        Queries the current value if `unit` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if unit is None:
            unit = self.TemperatureUnit(self._query("UNIT:TEMP?"))
        else:
            self.device.write(f"UNIT:TEMP {unit.value}")
        self._info("temperature unit: %s", unit.name)
        return unit

    # Triggering and sampling
    class Slope(Enum):
        Positive = "POS"
        Negative = "NEG"

    def trigger_slope(self, slope: Optional[Slope] = None) -> Slope:
        """Set or query the edge of the external trigger input (TRIGger:SLOPe).

        Queries the current value if `slope` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if slope is None:
            slope = self.Slope(self._query("TRIG:SLOP?"))
        else:
            self.device.write(f"TRIG:SLOP {slope.value}")
        self._info("trigger slope: %s", slope.name)
        return slope

    def trigger_output_slope(self, slope: Optional[Slope] = None) -> Slope:
        """Set or query the edge of the voltmeter complete output
        (OUTPut:TRIGger:SLOPe).

        Queries the current value if `slope` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if slope is None:
            slope = self.Slope(self._query("OUTP:TRIG:SLOP?"))
        else:
            self.device.write(f"OUTP:TRIG:SLOP {slope.value}")
        self._info("voltmeter complete slope: %s", slope.name)
        return slope

    class SampleSource(Enum):
        Immediate = "IMM"  # samples follow each other after the trigger delay
        Timer = "TIM"  # samples are spaced by the sample timer

    def sample_source(self, source: Optional[SampleSource] = None) -> SampleSource:
        """Set or query the timing of the samples after a trigger (SAMPle:SOURce).

        Immediate: each sample follows after the trigger delay. Timer: the samples
        follow at intervals of `sample_timer()`.

        Queries the current value if `source` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if source is None:
            source = self.SampleSource(self._query("SAMP:SOUR?"))
        else:
            self.device.write(f"SAMP:SOUR {source.value}")
        self._info("sample source: %s", source.name)
        return source

    def sample_timer(self, seconds: Optional[float] = None) -> float:
        """Set or query the interval between samples in s for `SampleSource.Timer`
        (SAMPle:TIMer).

        Queries the current value if `seconds` is None, otherwise sets it (up to 3600).
        Returns the queried value or the value passed in.
        """
        if seconds is None:
            seconds = self._query_float("SAMP:TIM?")
        else:
            self._assert_range("seconds", seconds, 0, 3600)
            self.device.write(f"SAMP:TIM {seconds}")
        self._info("sample timer: %g s", seconds)
        return seconds

    # Math
    def statistics(self) -> dict[str, float]:
        """Return the statistics of the readings taken since the `Math.Statistics`
        function was enabled or cleared (CALCulate:AVERage).

        Returns minimum, maximum, average, peak_to_peak, standard_deviation and count.
        Every `initiate()` or `read()` starts them again, unlike on the 34401A.
        """
        stats = super().statistics()
        stats["peak_to_peak"] = self._query_float("CALC:AVER:PTP?")
        stats["standard_deviation"] = self._query_float("CALC:AVER:SDEV?")
        self._info("statistics: %s", stats)
        return stats

    def statistics_clear(self):
        """Clear the statistics (CALCulate:AVERage:CLEar)."""
        self._info("clear statistics")
        self.device.write("CALC:AVER:CLE")

    # Reading memory
    def data_last(self) -> float:
        """Return the most recent reading, also during a measurement (DATA:LAST?).

        Returns 9.91e37 if no reading is available (after `configure()`, during the
        first reading).
        """
        value = self._query_float("DATA:LAST?")
        self._info("last reading: %g", value)
        return value

    def data_remove(self, count: int) -> float | list[float]:
        """Read and remove the `count` oldest readings from reading memory
        (DATA:REMove?).

        Raises ValueError if fewer readings are in memory, see `data_points()`.
        """
        self._assert_range("count", count, 1, self.MAX_SAMPLE_COUNT)
        # the meter doesn't respond if there are not enough readings
        points = self.data_points()
        if points < count:
            raise ValueError(f"only {points} readings in memory (requested {count})")
        self._info("remove %d readings", count)
        self.device.write(f"DATA:REM? {count}")
        return self._read_readings()

    def read_memory(self, max_count: Optional[int] = None) -> list[float]:
        """Read and remove readings from reading memory, at most `max_count` (R?).

        Starts with the oldest reading; None reads all. Works during a measurement.
        Always returns a list, also for one reading, and an empty list if no readings
        are available.
        """
        if max_count is not None and max_count < 0:
            raise ValueError(f"max_count must not be negative (got {max_count})")
        # the meter doesn't respond if the memory is empty
        if self.data_points() == 0:
            return []
        self._info("read memory (max %s)", max_count)
        self.device.write("R?" if max_count is None else f"R? {max_count}")
        readings = self._read_readings()
        return readings if isinstance(readings, list) else [readings]

    class DataFormat(Enum):
        ASCII = "ASC"
        Real32 = "REAL,32"
        Real64 = "REAL,64"

    def data_format(self, fmt: Optional[DataFormat] = None) -> DataFormat:
        """Set or query the format of readings sent by `read_memory()` and
        `data_remove()` (FORMat:DATA).

        Binary formats are faster for many readings; the driver decodes them. Other
        queries always return ASCII. Queries the current value if `fmt` is None,
        otherwise sets it. Returns the queried value or the value passed in.
        """
        if fmt is None:
            response = self._query("FORM?")
            fmt = self.DataFormat("ASC" if response.startswith("ASC") else response)
        else:
            self.device.write(f"FORM {fmt.value}")
        self._info("data format: %s", fmt.name)
        return fmt

    class ByteOrder(Enum):
        Normal = "NORM"  # big endian
        Swapped = "SWAP"  # little endian

    def byte_order(self, order: Optional[ByteOrder] = None) -> ByteOrder:
        """Set or query the byte order of binary readings (FORMat:BORDer).

        Normal: most significant byte first, Swapped: least significant byte first. The
        driver decodes both, so this has no effect on the returned values.

        Queries the current value if `order` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if order is None:
            order = self.ByteOrder(self._query("FORM:BORD?"))
        else:
            self.device.write(f"FORM:BORD {order.value}")
        self._info("byte order: %s", order.name)
        return order

    def _decode_block(self, data: bytes) -> list[float]:
        # *RST and SYSTem:PRESet change the format, so it is not cached
        fmt = self.data_format()
        if fmt is self.DataFormat.ASCII:
            return super()._decode_block(data)
        order = self.byte_order()
        code = ("<" if order is self.ByteOrder.Swapped else ">") + (
            "f" if fmt is self.DataFormat.Real32 else "d"
        )
        return [value for (value,) in struct.iter_unpack(code, data)]

    # Display
    def display_text2(self, text: Optional[str] = None) -> str:
        """Show a message on the second (lower) display line or query it
        (DISPlay:WINDow2:TEXT).

        The display shows up to 18 characters, longer texts are stored and returned in
        full but cut off on the display. Clear it with `display_text2_clear()`.

        Queries the current value if `text` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if text is None:
            text = self._query_string("DISP:WIND2:TEXT?")
        else:
            self.device.write(f"DISP:WIND2:TEXT {self._quote(text)}")
        self._info("display 2 text: %s", text)
        return text

    def display_text2_clear(self):
        """Remove the message from the second display line (DISPlay:WINDow2:TEXT:CLEar)."""
        self._info("clear display 2 text")
        self.device.write("DISP:WIND2:TEXT:CLE")

    # System
    class Language(Enum):
        HP34401A = "34401A"
        HP34410A = "34410A"
        HP34411A = "34411A"

    def language(self, language: Optional[Language] = None) -> Language:
        """Set or query the command language (SYSTem:LANGuage).

        `Language.HP34401A` selects the 34401A compatibility mode, use the `HP34401A`
        driver then. Stored in non-volatile memory.

        Queries the current value if `language` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if language is None:
            language = self.Language(self._query_string("SYST:LANG?"))
        else:
            self.device.write(f"SYST:LANG {self._quote(language.value)}")
        self._info("language: %s", language.name)
        return language

    def line_frequency(self) -> float:
        """Return the measured power line frequency in Hz (SYSTem:LFRequency:ACTual?)."""
        frequency = self._query_float("SYST:LFR:ACT?")
        self._info("line frequency: %g Hz", frequency)
        return frequency

    def lan_mac(self) -> str:
        """Return the MAC address of the LAN interface (SYSTem:COMMunicate:LAN:MAC?)."""
        mac = self._query_string("SYST:COMM:LAN:MAC?")
        self._info("LAN MAC: %s", mac)
        return mac

    def lan_address(self) -> str:
        """Return the current IP address (SYSTem:COMMunicate:LAN:IPADdress?)."""
        address = self._query_string("SYST:COMM:LAN:IPAD? CURR")
        self._info("LAN address: %s", address)
        return address

    def lan_hostname(self) -> str:
        """Return the current host name (SYSTem:COMMunicate:LAN:HOSTname?)."""
        hostname = self._query_string("SYST:COMM:LAN:HOST? CURR")
        self._info("LAN host name: %s", hostname)
        return hostname

    def gpib_address(self) -> int:
        """Return the GPIB address (SYSTem:COMMunicate:GPIB:ADDRess?)."""
        address = self._query_int("SYST:COMM:GPIB:ADDR?")
        self._info("GPIB address: %d", address)
        return address

    # State storage
    def _assert_state(self, location: int):
        self._assert_range(
            "location", location, self.STATES.start, self.STATES.stop - 1
        )

    def save(self, location: int):
        """Save the instrument state to `location` 0-4 (*SAV).

        Location 0 is overwritten with the power-down state.
        """
        self._assert_state(location)
        self._info("save state %d", location)
        self.device.write(f"*SAV {location}")

    def recall(self, location: int):
        """Recall the instrument state from `location` 0-4 (*RCL)."""
        self._assert_state(location)
        self._info("recall state %d", location)
        self.device.write(f"*RCL {location}")

    def state_names(self) -> list[str]:
        """Return the names of the state locations 0-4 (MEMory:STATe:CATalog?)."""
        self.device.write("MEM:STAT:CAT?")
        names = [name.strip('"') for name in self.device.readline().split(",")]
        self._info("state names: %s", names)
        return names

    def state_name(self, location: int, name: Optional[str] = None) -> str:
        """Set or query the name of state `location` 0-4 (MEMory:STATe:NAME).

        Names start with a letter and have up to 12 letters, digits and _, the meter
        stores them in upper case; an empty name restores the default name (e.g.
        STATE_2). Stored in non-volatile memory.

        Queries the current value if `name` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        self._assert_state(location)
        if name is None:
            name = self._query_string(f"MEM:STAT:NAME? {location}")
        elif name == "":
            self.device.write(f"MEM:STAT:NAME {location}")
        else:
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,11}", name):
                raise ValueError(f"invalid state name {name!r}")
            # the name is sent unquoted, a quoted string is rejected
            self.device.write(f"MEM:STAT:NAME {location},{name}")
        self._info("state %d name: %s", location, name)
        return name

    def state_valid(self, location: int) -> bool:
        """Return True if a state is stored in `location` 0-4 (MEMory:STATe:VALid?)."""
        self._assert_state(location)
        valid = self._query_bool(f"MEM:STAT:VAL? {location}")
        self._info("state %d valid: %s", location, valid)
        return valid

    def state_delete(self, location: int):
        """Delete the state stored in `location` 0-4 (MEMory:STATe:DELete).

        Also restores the default name of the location (e.g. STATE_2).
        """
        self._assert_state(location)
        self._info("delete state %d", location)
        self.device.write(f"MEM:STAT:DEL {location}")

    def power_on_state(self, location: Optional[int] = None) -> Optional[int]:
        """Set or query the state recalled at power on (MEMory:STATe:RECall).

        None means factory reset at power on. The location must hold a saved state
        (`state_valid()`), an empty one is rejected with -224. 0 is the power-down
        state. Use `power_on_reset()` to return to the factory reset. Stored in
        non-volatile memory.

        Queries the current value if `location` is None, otherwise recalls `location`
        0-4 at power on. Returns the queried value or the value passed in.
        """
        if location is None:
            if self._query_bool("MEM:STAT:REC:AUTO?"):
                location = self._query_int("MEM:STAT:REC:SEL?")
        else:
            self._assert_state(location)
            self.device.write(f"MEM:STAT:REC:SEL {location}")
            self.device.write("MEM:STAT:REC:AUTO ON")
        self._info("power-on state: %s", location)
        return location

    def power_on_reset(self):
        """Use a factory reset instead of a stored state at power on
        (MEMory:STATe:RECall:AUTO OFF).

        Stored in non-volatile memory.
        """
        self._info("power-on state: reset")
        self.device.write("MEM:STAT:REC:AUTO OFF")

    # Status reporting
    class OperationRegister(IntFlag):
        CalibrationInProgress = 1
        Measuring = 16
        WaitingForTrigger = 32
        ConfigurationChange = 256
        MemoryThreshold = 512
        InstrumentLocked = 1024

    def operation_enable(
        self, mask: Optional[OperationRegister] = None
    ) -> OperationRegister:
        """Set or query the Standard Operation enable mask (STATus:OPERation:ENABle).

        Queries the current value if `mask` is None, otherwise sets it. Returns the
        queried value or the value passed in.
        """
        if mask is None:
            mask = self.OperationRegister(self._query_int("STAT:OPER:ENAB?"))
        else:
            self.device.write(f"STAT:OPER:ENAB {int(mask)}")
        self._info("operation enable: %s", mask)
        return mask

    def operation_event(self) -> OperationRegister:
        """Read and clear the Standard Operation event register (STATus:OPERation?)."""
        event = self.OperationRegister(self._query_int("STAT:OPER:EVEN?"))
        self._info("operation event: %s", event)
        return event

    def operation_condition(self) -> OperationRegister:
        """Return the present Standard Operation condition (STATus:OPERation:CONDition?)."""
        condition = self.OperationRegister(self._query_int("STAT:OPER:COND?"))
        self._info("operation condition: %s", condition)
        return condition

    def questionable_condition(self) -> HP344xx.QuestionableRegister:
        """Return the present Questionable Data condition
        (STATus:QUEStionable:CONDition?)."""
        condition = self.QuestionableRegister(self._query_int("STAT:QUES:COND?"))
        self._info("questionable condition: %s", condition)
        return condition
