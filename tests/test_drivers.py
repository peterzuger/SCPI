#!/usr/bin/env python
import math
import os
import struct
import tempfile
import typing
import unittest
from unittest import mock

from SCPI.afg2000 import AFG2005, AFG2112
from SCPI.device import LoopbackDevice, SerialDevice
from SCPI.dp800 import DP800, DP811, DP822, DP831, DP832
from SCPI.hp34401 import HP34401A
from SCPI.hp34410 import HP34410A
from SCPI.hp54600 import HP54600, HP54601, HP54602, HP54610, HP54616C
from SCPI.keithley2000 import Keithley2000
from SCPI.mp711100 import MP711127, MP711131


class UnansweredQueriesTest(unittest.TestCase):
    """Queries the instruments don't answer must fail without being sent."""

    def assertRejected(self, driver, method, *args):
        with self.assertRaises(ValueError):
            getattr(driver, method)(*args)
        self.assertEqual(driver.device.written, [])

    def test_keithley(self):
        self.assertRejected(Keithley2000(LoopbackDevice()), "calculate_limit_fail", 1)
        self.assertRejected(
            Keithley2000(LoopbackDevice()), "calculate_immediate", 1, True
        )
        for method, calc in (
            ("calculate_format", 3),
            ("calculate_state", 3),
            ("calculate_data", 3),
            ("calculate_kmath_factors", 2),
            ("calculate_kmath_units", 2),
            ("calculate_kmath_percent", 2),
            ("calculate_kmath_acquire", 2),
            ("calculate_limits", 1),
            ("calculate_limit_state", 1),
            ("calculate_limit_clear", 1),
            ("calculate_limit_clear_auto", 1),
            ("calculate_limit_immediate", 1),
        ):
            with self.subTest(method):
                self.assertRejected(Keithley2000(LoopbackDevice()), method, calc)

    def test_afg(self):
        for method in (
            "test",
            "event_status_register",
            "service_request_register",
            "operation_complete",
            "wait",
            "trigger",
        ):
            self.assertRejected(AFG2005(LoopbackDevice()), method)

    def test_output_range(self):
        self.assertRejected(DP832(LoopbackDevice()), "output_range")

    def test_output_sense(self):
        for cls in (DP832, DP831):
            self.assertRejected(cls(LoopbackDevice()), "output_sense", 1)
            self.assertIn("output_range", cls.UNSUPPORTED)
        dev = LoopbackDevice({":OUTP:SENS?": "OFF"})
        self.assertFalse(DP811(dev).output_sense())

    def test_unsupported_names(self):
        for cls in (AFG2005, DP832, HP54616C):
            for name in cls.UNSUPPORTED:
                self.assertTrue(callable(getattr(cls, name)), name)

    def test_key_lock(self):
        self.assertRejected(DP832(LoopbackDevice()), "system_key_lock", "BOGUS")
        dev = LoopbackDevice({":SYST:KLOC? CH1": "1", ":SYST:KLOC? ALL": "1,0,1"})
        self.assertTrue(DP832(dev).system_key_lock("CH1"))
        self.assertFalse(DP832(dev).system_key_lock("ALL"))
        for key in ("RANGE1", "range2"):
            self.assertRejected(DP832(LoopbackDevice()), "system_key_lock", key)
        dev = LoopbackDevice({":SYST:KLOC? RANGE1": "0"})
        self.assertFalse(DP811(dev).system_key_lock("RANGE1"))


class Keithley2000QueriesTest(unittest.TestCase):
    def test_null(self):
        dev = LoopbackDevice({":VOLT:DC:REF:STAT?": "1"})
        dmm = Keithley2000(dev)
        self.assertTrue(dmm.null(dmm.Function.VoltageDC))
        dmm.null_acquire(dmm.Function.VoltageDC)
        self.assertEqual(dev.written[-1], ":VOLT:DC:REF:ACQ")

    def test_fetch_without_reading(self):
        dev = LoopbackDevice({"SYST:ERR?": '-230,"Data corrupt or stale"'})
        with self.assertRaisesRegex(ValueError, "no valid reading"):
            Keithley2000(dev).fetch()

    def test_fetch_late_reading(self):
        dev = LoopbackDevice({"SYST:ERR?": "+1.5E+00"})
        with self.assertRaises(TimeoutError):
            Keithley2000(dev).fetch()

    def test_route_scan(self):
        dmm = Keithley2000(LoopbackDevice({":ROUT:SCAN:INT?": "(@1:4)"}))
        self.assertEqual(dmm.route_scan(dmm.Route.Internal), [1, 2, 3, 4])

    def test_channels(self):
        for response, channels in (
            ("(@)", []),
            ("(@11)", [11]),
            ("(@1,3:5)", [1, 3, 4, 5]),
        ):
            dmm = Keithley2000(LoopbackDevice({":ROUT:MULT:CLOS:STAT?": response}))
            self.assertEqual(dmm.route_multi_state(), channels)

    def test_threshold(self):
        dmm = Keithley2000(LoopbackDevice({":FREQ:THR:VOLT:RANG?": "10.000000"}))
        self.assertEqual(dmm.threshold(dmm.Function.Frequency), 10.0)

    def test_continuous_reading(self):
        dev = LoopbackDevice({":FETC?": "1.5"})
        readings = Keithley2000(dev).continuous_reading()
        self.assertEqual(next(readings), 1.5)
        dev.responses.clear()
        with self.assertRaises(TimeoutError):
            next(readings)
        dev.responses[":FETC?"] = "2.5"
        self.assertEqual(next(readings), 2.5)

    def test_return_types(self):
        for name in ("fetch", "function", "range", "calculate_format"):
            self.assertIn("return", typing.get_type_hints(getattr(Keithley2000, name)))

    def test_format_elements(self):
        dev = LoopbackDevice()
        F = Keithley2000.FormatElements
        Keithley2000(dev).format_elements(F.Reading | F.Unit)
        with self.assertRaises(ValueError):
            Keithley2000(dev).format_elements(F(0))
        self.assertEqual(dev.written, [":FORM:ELEM READ,UNIT"])

    def test_status_queue_enable(self):
        dev = LoopbackDevice({":STAT:QUE:ENAB?": "(-440:-222,-110)"})
        self.assertEqual(Keithley2000(dev).status_queue_enable(), ["-440:-222", -110])


class SystemErrorTest(unittest.TestCase):
    def test_formats(self):
        for response, error in (
            ('+0,"No error"', (0, "No error")),
            ("No Error", (0, "No error")),
            ("+0", (0, "No error")),
            ("-222", (-222, "Data out of range")),
            ('-113,"Undefined header"', (-113, "Undefined header")),
        ):
            for cls in (AFG2005, DP832, HP34401A, HP54600, Keithley2000):
                self.assertEqual(
                    cls(LoopbackDevice({"SYST:ERR?": response})).system_error(), error
                )

    def test_unsupported(self):
        psu = MP711127(LoopbackDevice())
        for method in (
            psu.system_error,
            psu.system_errors,
            psu.event_status_enable,
            psu.event_status_register,
            psu.service_request_enable,
            psu.service_request_register,
            psu.wait,
            psu.clear,
            psu.operation_complete,
            psu.trigger,
            psu.test,
        ):
            with self.assertRaisesRegex(ValueError, "not supported"):
                method()
        self.assertEqual(psu.device.written, [])


class CapabilitiesTest(unittest.TestCase):
    MODELS = (HP34401A, HP34410A, Keithley2000)

    def test_tables(self):
        for cls in self.MODELS:
            with self.subTest(cls.__name__):
                self.assertEqual(set(cls.UNITS), set(cls.Function))
                self.assertLessEqual(cls.FUNCTIONS, set(cls.Function))
                self.assertEqual(set(cls.RANGES), set(cls.RANGE_FUNCTIONS))
                self.assertLessEqual(cls.RANGE_FUNCTIONS, cls.FUNCTIONS)
                self.assertLessEqual(cls.NPLC_FUNCTIONS, cls.FUNCTIONS)
                for ranges in cls.RANGES.values():
                    self.assertEqual(list(ranges), sorted(set(ranges)))
                self.assertEqual(list(cls.NPLC_VALUES), sorted(set(cls.NPLC_VALUES)))
                self.assertEqual(
                    list(cls.THRESHOLD_RANGES), sorted(set(cls.THRESHOLD_RANGES))
                )

    def test_values_accepted(self):
        for cls in self.MODELS:
            with self.subTest(cls.__name__):
                dmm = cls(LoopbackDevice())
                for function, ranges in cls.RANGES.items():
                    for upper in ranges:
                        dmm.range(function, upper)
                for function in cls.NPLC_FUNCTIONS:
                    for cycles in cls.NPLC_VALUES:
                        dmm.nplc(function, cycles)
                for voltage in cls.THRESHOLD_RANGES:
                    dmm.threshold(cls.Function.Frequency, voltage)

    def test_nominal_range(self):
        F = HP34401A.Function
        dmm = HP34401A(LoopbackDevice({"VOLT:AC:RANG?": "+1.00000000E+03"}))
        self.assertEqual(dmm.nominal_range(F.VoltageAC), 750)
        self.assertEqual(dmm.nominal_range(F.VoltageDC, 1000), 1000)
        self.assertEqual(dmm.nominal_range(F.Period, 1000), 750)
        K = Keithley2000.Function
        dmm = Keithley2000(LoopbackDevice({":FREQ:THR:VOLT:RANG?": "1010"}))
        self.assertEqual(dmm.nominal_range(K.Frequency), 1000)
        for function, reported, nominal in (
            (K.VoltageDC, 1010, 1000),
            (K.VoltageAC, 757.5, 750),
            (K.CurrentDC, 3.1, 3),
            (K.CurrentAC, 3.1, 3),
            (K.Resistance4W, 120e6, 100e6),
            (K.Resistance, 0.1e3, 100),
        ):
            with self.subTest(function.name):
                self.assertEqual(dmm.nominal_range(function, reported), nominal)
        for cls in self.MODELS:
            with self.subTest(cls.__name__), self.assertRaises(ValueError):
                cls(LoopbackDevice()).nominal_range(cls.Function.Diode, 1)


class ReadTimeoutTest(unittest.TestCase):
    CASES = [
        (HP34401A, "READ?", "MEAS:VOLT:DC?", "+1.0E+00"),
        (HP34410A, "READ?", "MEAS:VOLT:DC?", "+1.0E+00"),
        (Keithley2000, ":READ?", ":MEAS:VOLT:DC?", "1.0"),
    ]

    def _set_timeouts(self, cls, query, answer, call):
        dev = LoopbackDevice({query: answer})
        dmm = cls(dev)
        dev._timeout = 5.0
        with mock.patch.object(dev, "_set_timeout") as set_timeout:
            self.assertEqual(call(dmm), 1.0)
        return [c.args[0] for c in set_timeout.mock_calls]

    def test_minimum(self):
        for cls, read, measure, answer in self.CASES:
            with self.subTest(cls.__name__):
                for query, call in (
                    (read, lambda dmm: dmm.read()),
                    (measure, lambda dmm: dmm.measure(dmm.Function.VoltageDC)),
                ):
                    timeouts = self._set_timeouts(cls, query, answer, call)
                    self.assertEqual(timeouts, [cls.READ_TIMEOUT, 5.0])

    def test_argument(self):
        for cls, read, measure, answer in self.CASES:
            with self.subTest(cls.__name__):
                for query, call, timeout in (
                    (read, lambda dmm: dmm.read(timeout=1.0), 1.0),
                    (
                        measure,
                        lambda dmm: dmm.measure(dmm.Function.VoltageDC, timeout=60),
                        60,
                    ),
                ):
                    timeouts = self._set_timeouts(cls, query, answer, call)
                    self.assertEqual(timeouts, [timeout, 5.0])

    def test_fetch(self):
        dev = LoopbackDevice({":FETC?": "1.0"})
        dmm = Keithley2000(dev)
        dev._timeout = 5.0
        with mock.patch.object(dev, "_set_timeout") as set_timeout:
            self.assertEqual(dmm.fetch(), 1.0)
            set_timeout.assert_not_called()
            self.assertEqual(dmm.fetch(timeout=0.5), 1.0)
        self.assertEqual(set_timeout.mock_calls, [mock.call(0.5), mock.call(5.0)])

    def test_invalid(self):
        for cls, *_ in self.CASES:
            dmm = cls(LoopbackDevice())
            for call in (dmm.read, dmm.fetch):
                with self.subTest(cls.__name__), self.assertRaises(ValueError):
                    call(timeout=0)
            self.assertEqual(dmm.device.written, [])


class LocalTest(unittest.TestCase):
    def test_local(self):
        cases = [
            (AFG2005, False, []),
            (DP832, True, [":SYST:LOC"]),
            (HP34401A, True, ["SYST:LOC"]),
            (HP34410A, False, []),
            (HP54600, True, [":SYST:LOCK OFF"]),
            (Keithley2000, True, [":INIT:CONT 1;:SYST:LOC"]),
            (MP711131, True, [":SYST:LOC"]),
        ]
        for cls, result, written in cases:
            with self.subTest(cls.__name__):
                instrument = cls(LoopbackDevice())
                instrument.device.written.clear()
                self.assertIs(instrument.local(), result)
                self.assertEqual(instrument.device.written, written)

    def test_hp54600_system_lock(self):
        dev = LoopbackDevice({":SYST:LOCK?": "ON"})
        scope = HP54600(dev)
        self.assertTrue(scope.system_lock())
        self.assertTrue(scope.system_lock(True))
        self.assertEqual(dev.written, [":SYST:LOCK?", ":SYST:LOCK ON"])


class MP711100Test(unittest.TestCase):
    @mock.patch("SCPI.mp711100.time.sleep")
    def test_wake_up(self, sleep):
        from SCPI.device import SerialDevice
        from SCPI.device.util import Missing

        dev = mock.MagicMock(spec=SerialDevice)
        MP711131(dev)
        self.assertEqual(
            dev.method_calls,
            [mock.call.write(b"", end=Missing), mock.call.reset_input()],
        )
        sleep.assert_called_once_with(MP711131.WAKE_DELAY)

    def test_limits(self):
        for model, method, ok, bad in (
            (MP711131, "voltage_limit", 62, 62.5),
            (MP711131, "current_limit", 10.2, 10.3),
            (MP711131, "voltage", 60, 61),
            (MP711131, "current", 10, 10.1),
            (MP711127, "voltage_limit", 31, 31.5),
            (MP711127, "current_limit", 5.1, 5.2),
        ):
            with self.subTest(model=model, method=method):
                dev = LoopbackDevice()
                with self.assertRaisesRegex(ValueError, r"<= value <="):
                    getattr(model(dev), method)(bad)
                self.assertEqual(dev.written, [])

    def test_read_back(self):
        dev = LoopbackDevice({"CURR?": "5.115"})
        # the current setpoint is reduced by the power limit
        self.assertEqual(MP711131(dev).current(10), 5.115)
        self.assertEqual(dev.written, ["CURR 10", "CURR?"])

    def test_rejected(self):
        dev = LoopbackDevice({"VOLT:LIM?": "ERR\n61.00", "VOLT?": "30.00"})
        psu = MP711131(dev)
        with self.assertRaisesRegex(ValueError, "rejected .* still 61.00"):
            psu.voltage_limit(62)
        # the answers are in step again
        self.assertEqual(psu.voltage(), 30)


class FetchTest(unittest.TestCase):
    def test_empty(self):
        with self.assertRaises(ValueError):
            HP34401A(LoopbackDevice({"DATA:POIN?": "0"})).fetch()

    def test_still_measuring(self):
        dev = LoopbackDevice(
            {"STAT:OPER:COND?": "+16", "DATA:POIN?": "+0", "FETC?": "1.5"}
        )
        self.assertEqual(HP34410A(dev).fetch(), 1.5)


class HP54600Test(unittest.TestCase):
    def test_digitize(self):
        dev = LoopbackDevice({":TRIG:MODE?": "AUTL"})
        HP54600(dev).digitize([1, 2])
        with self.assertRaises(ValueError):
            HP54600(dev).digitize([1, 3])
        self.assertEqual(dev.written, [":TRIG:MODE?", ":DIG CHAN1,CHAN2"])

    @mock.patch("SCPI.hp54600.time.sleep")
    def test_digitize_trigger_check(self, sleep):
        answers = {":TRIG:MODE?": "NORM", ":TIM:RANG?": "+1.0E-003", ":TER?": "+1"}
        dev = LoopbackDevice(answers)
        HP54600(dev).digitize([1])
        sleep.assert_called_once_with(0.202)
        self.assertEqual(
            dev.written,
            [":TRIG:MODE?", ":RUN", ":TER?", ":TIM:RANG?", ":TER?", ":DIG CHAN1"],
        )
        dev = LoopbackDevice({**answers, ":TRIG:MODE?": "SING", ":TER?": "+0"})
        with self.assertRaisesRegex(ValueError, "no trigger event in trigger mode"):
            HP54600(dev).digitize([1])
        self.assertNotIn(":DIG CHAN1", dev.written)

    def test_merge(self):
        dev = LoopbackDevice()
        HP54600(dev).merge(2)
        with self.assertRaises(ValueError):
            HP54600(dev).merge(3)
        self.assertEqual(dev.written, [":MERG PMEM2"])

    def test_write_data(self):
        dev = LoopbackDevice()
        HP54600(dev).trace_data(5, b"\x00\xff")
        HP54600(dev).waveform_data(b"\x80\x81\x82")
        self.assertEqual(
            bytes(dev.raw), b":TRAC:DATA 5,#12\x00\xff\n:WAV:DATA #13\x80\x81\x82\n"
        )

    def test_measurement_delay_parameters(self):
        D, S = HP54600.DelayParameter, HP54600.Slope
        dev = LoopbackDevice({":MEAS:DEF? DEL": "+1,-2"})
        scope = HP54600(dev)
        self.assertEqual(
            scope.measurement_delay_parameters(), [D(1, S.Positive), D(2, S.Negative)]
        )
        scope.measurement_delay_parameters([D(3, S.Negative), D(5)])
        self.assertEqual(dev.written[-1], ":MEAS:DEF DEL,-3,5")
        for edges in ([D(1)], [D(0), D(1)], [D(1), D(6)]):
            with self.subTest(edges), self.assertRaises(ValueError):
                scope.measurement_delay_parameters(edges)
        self.assertEqual(len(dev.written), 2)

    def test_waveform_scaling_queries(self):
        dev = LoopbackDevice({":WAV:XINC?": "2.0E-6", ":WAV:YREF?": "128"})
        scope = HP54600(dev)
        self.assertEqual(scope.waveform_xincrement(), 2e-6)
        self.assertEqual(scope.waveform_yreference(), 128)
        with self.assertRaises(TypeError):
            scope.waveform_xorigin(0.5)

    def test_trigger(self):
        dev = LoopbackDevice(
            {
                ":TRIG:MODE?": "AUTL",
                ":TRIG:SOUR?": "CHAN1",
                ":TRIG:LEV?": "+3.12500000E-003",
                ":TRIG:SLOP?": "NEG",
            }
        )
        scope = HP54600(dev)
        self.assertEqual(scope.trigger_mode(), HP54600.TriggerMode.AutoLevel)
        self.assertEqual(scope.trigger_source(), "CHAN1")
        self.assertEqual(scope.trigger_level(), 3.125e-3)
        self.assertEqual(scope.trigger_slope(), HP54600.Slope.Negative)
        scope.trigger_mode(HP54600.TriggerMode.Normal)
        scope.trigger_source("ext")
        scope.trigger_level(-0.4)
        scope.trigger_slope(HP54600.Slope.Positive)
        self.assertEqual(
            dev.written[-4:],
            [":TRIG:MODE NORM", ":TRIG:SOUR EXT", ":TRIG:LEV -0.4", ":TRIG:SLOP POS"],
        )
        with self.assertRaises(ValueError):
            scope.trigger_source("CHAN3")
        HP54601(dev).trigger_source("CHAN4")
        with self.assertRaises(ValueError):
            HP54601(dev).trigger_source("EXT")

    def test_trigger_settings(self):
        # answers of a 54600B, firmware A.01.33
        setup = (
            "TRIG:MODE NORM;SOURCE CHAN1;LEVEL +0.00000000E+000;HOLD +2.00000000E-007;"
            "SLOPE POS;COUP DC;REJ OFF;NREJ ON;POL NEG;TVMODE FIELD1;TVHF OFF"
        )
        dev = LoopbackDevice(
            {
                ":TRIG:COUP?": "DC",
                ":TRIG:HOLD?": "+2.00000000E-007",
                ":TRIG:REJ?": "OFF",
                ":TRIG:NREJ?": "ON",
                ":TRIG:POL?": "NEG",
                ":TRIG:SET?": setup,
            }
        )
        scope = HP54600(dev)
        self.assertEqual(scope.trigger_coupling(), HP54600.TriggerCoupling.DC)
        self.assertEqual(scope.trigger_holdoff(), 200e-9)
        self.assertEqual(scope.trigger_reject(), HP54600.TriggerReject.Off)
        self.assertTrue(scope.trigger_noise_reject())
        self.assertEqual(scope.trigger_polarity(), HP54600.TriggerPolarity.Negative)
        self.assertEqual(scope.trigger_setup(), setup)
        scope.trigger_coupling(HP54600.TriggerCoupling.AC)
        scope.trigger_holdoff(1e-3)
        scope.trigger_reject(HP54600.TriggerReject.LowFrequency)
        scope.trigger_noise_reject(False)
        scope.trigger_polarity(HP54600.TriggerPolarity.Positive)
        self.assertEqual(
            dev.written[-5:],
            [
                ":TRIG:COUP AC",
                ":TRIG:HOLD 0.001",
                ":TRIG:REJ LF",
                ":TRIG:NREJ OFF",
                ":TRIG:POL POS",
            ],
        )

    def test_external_trigger(self):
        dev = LoopbackDevice(
            {
                ":EXT:COUP?": "GND",
                ":EXT:OFFS?": "+1.50000000E-001",
                ":EXT:PROB?": "X20",
                ":EXT:SKEW?": "-2.00000000E-009",
                ":EXT:INP?": "ONEM",
                ":EXT:PMOD?": "AUT",
            }
        )
        scope = HP54610(dev)
        self.assertEqual(scope.ext_coupling(), HP54600.ChannelCoupling.GND)
        self.assertEqual(scope.ext_offset(), 0.15)
        self.assertEqual(scope.ext_probe(), HP54610.ProbeAttenuation.X20)
        self.assertEqual(scope.ext_skew(), -2e-9)
        self.assertEqual(scope.ext_input(), HP54610.Impedance.High)
        self.assertEqual(scope.ext_pmode(), HP54610.PMode.Auto)
        scope.ext_coupling(HP54600.ChannelCoupling.AC)
        scope.ext_offset(-0.2)
        scope.ext_probe(HP54610.ProbeAttenuation.X10)
        scope.ext_skew(1e-9)
        scope.ext_input(HP54610.Impedance.Fifty)
        scope.ext_pmode(HP54610.PMode.Manual)
        self.assertEqual(
            dev.written[-6:],
            [
                ":EXT:COUP AC",
                ":EXT:OFFS -0.2",
                ":EXT:PROB X10",
                ":EXT:SKEW 1e-09",
                ":EXT:INP FIFT",
                ":EXT:PMOD MAN",
            ],
        )

    def test_external_trigger_models(self):
        # the 54600/01/02 have no :EXTernal subsystem
        for cls in (HP54600, HP54601, HP54602):
            for name in (
                "ext_coupling",
                "ext_offset",
                "ext_probe",
                "ext_skew",
                "ext_input",
                "ext_pmode",
            ):
                with self.subTest(cls=cls, name=name):
                    self.assertFalse(hasattr(cls, name))
        # :EXTernal:OFFSet and :EXTernal:SKEW are only on the 54610
        for method in ("ext_offset", "ext_skew"):
            with self.subTest(method):
                dev = LoopbackDevice()
                with self.assertRaises(ValueError):
                    getattr(HP54616C(dev), method)()
                self.assertEqual(dev.written, [])
        dev = LoopbackDevice({":EXT:PROB?": "X100"})
        self.assertEqual(HP54616C(dev).ext_probe(), HP54610.ProbeAttenuation.X100)

    def test_display_data_hidden(self):
        for cls in (HP54600, HP54601, HP54602):
            dev = LoopbackDevice()
            with self.subTest(cls), self.assertRaises(ValueError):
                cls(dev).display_data()
            self.assertEqual(dev.written, [])
        dev = LoopbackDevice()
        dev.queue(b"#10\n")
        HP54610(dev).display_data()
        self.assertEqual(dev.written, [":DISP:DATA?"])

    def test_vautoscale(self):
        for cls in (HP54600, HP54601):
            dev = LoopbackDevice()
            with self.assertRaises(ValueError):
                cls(dev).vautoscale()
            self.assertEqual(dev.written, [])
        for cls in (HP54602, HP54610):
            dev = LoopbackDevice()
            cls(dev).vautoscale()
            self.assertEqual(dev.written, [":VAUT"])

    def test_timebase_range(self):
        dev = LoopbackDevice()
        for r in (1000, 10e-9, -1):
            with self.subTest(r), self.assertRaises(ValueError):
                HP54600(dev).timebase_range(r)
        self.assertEqual(dev.written, [])
        HP54600(dev).timebase_range(50)
        HP54610(dev).timebase_range(10e-9)
        self.assertEqual(dev.written, [":TIM:RANG 50", ":TIM:RANG 1e-08"])

    def test_measurement_set100(self):
        dev = LoopbackDevice()
        HP54600(dev).measurement_set100()
        self.assertEqual(dev.written, [":MEAS:SET100"])

    def test_waveform_preamble(self):
        dev = LoopbackDevice({":WAV:PRE?": "1,1,2000,1,2.0E-6,-1.0E-3,0,0.01,0.0,128"})
        pre = HP54600(dev).waveform_preamble()
        self.assertIsInstance(pre, HP54600.WaveformPreamble)
        self.assertEqual(pre.format, HP54600.WaveformFormat.Byte)
        self.assertEqual(pre.points, 2000)
        self.assertEqual(pre.yreference, 128)

    def test_waveform_byteorder(self):
        dev = LoopbackDevice({":WAV:BYT?": "MSBF"})
        scope = HP54600(dev)
        self.assertEqual(scope.waveform_byteorder(), HP54600.ByteOrder.MSBfirst)
        scope.waveform_byteorder(HP54600.ByteOrder.LSBfirst)
        self.assertEqual(dev.written[-1], ":WAV:BYT LSBF")

    def test_view_pmem(self):
        dev = LoopbackDevice()
        HP54600(dev).view(pmem=2)
        self.assertEqual(dev.written, [":VIEW PMEM2"])

    def test_display_pixel(self):
        dev = LoopbackDevice()
        HP54600(dev).display_pixel((3, 7), 1)
        self.assertEqual(dev.written, [":DISP:PIX 3,7,1"])

    def test_channel_range_enum(self):
        dev = LoopbackDevice({":CHAN3:RANG?": "HIGH"})
        r = HP54601(dev).channel_range(3)
        self.assertEqual(r, HP54601.ChannelRange.High)

    def test_read_waveform(self):
        dev = LoopbackDevice(
            {
                ":STAT? CHAN1": "ON",
                ":TRIG:MODE?": "AUTO",
                ":WAV:POIN?": "+4",
                ":WAV:PRE?": "1,1,4,1,1.0E-6,-2.0E-6,0,0.5,0.0,128",
                ":WAV:DATA?": b"#14\x80\x82\x7e\x80",
            }
        )
        wf = HP54600(dev).read_waveform(1, points=4)
        self.assertEqual(wf.source, "CHAN1")
        self.assertEqual(wf.values, [0.0, 1.0, -1.0, 0.0])
        self.assertAlmostEqual(wf.x_origin, -2.0e-6)
        self.assertAlmostEqual(wf.times()[3], 1.0e-6)
        self.assertEqual(wf.y_increment, 0.5)
        self.assertEqual(
            dev.written,
            [
                ":STAT? CHAN1",
                ":WAV:SOUR CHAN1",
                ":WAV:FORM BYTE",
                ":WAV:POIN 4",
                ":WAV:POIN?",
                ":TRIG:MODE?",
                ":DIG CHAN1",
                ":WAV:PRE?",
                ":WAV:DATA?",
                ":RUN",
            ],
        )

    def test_read_waveform_rejected(self):
        dev = LoopbackDevice({":STAT? CHAN2": "OFF"})
        with self.assertRaisesRegex(ValueError, "channel 2 is off"):
            HP54600(dev).read_waveform(2)
        dev = LoopbackDevice({":STAT? CHAN1": "ON", ":WAV:POIN?": "+500"})
        with self.assertRaisesRegex(ValueError, "4000 points not accepted"):
            HP54600(dev).read_waveform(1, points=4000)

    def test_blank(self):
        dev = LoopbackDevice()
        with self.assertRaises(ValueError):
            HP54600(dev).blank("BOGUS")
        HP54600(dev).blank("chan1")
        HP54610(dev).blank("EXT")
        self.assertEqual(dev.written, [":BLAN CHAN1", ":BLAN EXT"])

    def test_display_inverse(self):
        dev = LoopbackDevice()
        HP54600(dev).display_inverse(False)
        self.assertEqual(dev.written, [":DISP:INV OFF"])

    def test_measurement_source(self):
        dev = LoopbackDevice({":MEAS:SOUR?": "CHAN2"})
        scope = HP54600(dev)
        self.assertEqual(scope.measurement_source(), 2)
        scope.measurement_source(1)
        self.assertEqual(dev.written[-1], ":MEAS:SOUR CHAN1")

    def test_type_hints(self):
        hints = typing.get_type_hints(HP54600.WaveformPreamble)
        self.assertIs(hints["format"], HP54600.WaveformFormat)


class Keithley2000Test(unittest.TestCase):
    def test_renamed_type_parameters(self):
        K = Keithley2000
        dev = LoopbackDevice()
        k = K(dev)
        k.average_type(K.Function.VoltageDC, filter_type=K.AverageType.Moving)
        k.voltage_unit(voltage_type=K.VoltageType.DC, unit=K.VoltageUnit.dB)
        k.db_reference(voltage_type=K.VoltageType.AC, reference=1)
        self.assertEqual(len(dev.written), 3)

    def test_text_state_query(self):
        dev = LoopbackDevice({":DISP:TEXT:STAT?": "1"})
        self.assertTrue(Keithley2000(dev).text_state())
        self.assertEqual(dev.written, [":DISP:TEXT:STAT?"])

    def test_route_multi_open(self):
        dev = LoopbackDevice()
        Keithley2000(dev).route_multi_open([1, 2])
        self.assertEqual(dev.written, [":ROUT:MULT:OPEN (@1,2)"])

    def test_threshold_query(self):
        dev = LoopbackDevice({":FREQ:THR:VOLT:RANG?": "10"})
        dmm = Keithley2000(dev)
        self.assertEqual(dmm.threshold(Keithley2000.Function.Frequency), 10)

    def test_synchronize(self):
        with mock.patch("serial.Serial") as serial:
            port = serial.return_value
            # the rest of a late reading, then the answer to Ctrl-C
            port.readline.side_effect = [b"-3.45260460E-01\n", b"DCL\x11\n"]
            port.read.side_effect = [b""]
            dmm = Keithley2000(SerialDevice("/dev/null", 19200, timeout=5.0))
            dmm.synchronize()
        writes = [c.args[0] for c in port.write.mock_calls]
        self.assertEqual(writes[:3], [b"\x03", b"*IDN?", b"\n"])
        self.assertEqual(port.readline.call_count, 2)
        self.assertEqual(port.timeout, 5.0)

    def test_synchronize_timeout(self):
        with mock.patch("serial.Serial") as serial:
            port = serial.return_value
            port.readline.return_value = b""
            dmm = Keithley2000(SerialDevice("/dev/null", 19200, timeout=5.0))
            with self.assertRaises(TimeoutError):
                dmm.synchronize()
        port.write.assert_called_once_with(b"\x03")

    def test_synchronize_not_serial(self):
        dev = LoopbackDevice()
        Keithley2000(dev).synchronize()
        self.assertEqual(dev.written, [])

    def test_readings_formats(self):
        cases = [
            ("-3.83231912E-01", -0.383231912),
            ("-3.83231912E-01VDC", -0.383231912),
            ("+9.9E37", 9.9e37),
            ("+0.00000000E+00HZ", 0.0),
            ("-4.47E-01VDC,00INTCHAN", [-0.447, 0.0]),
            ("-3.5E-01VDC,-3.6E-01VDC", [-0.35, -0.36]),
        ]
        for answer, value in cases:
            with self.subTest(answer):
                dmm = Keithley2000(LoopbackDevice({":READ?": answer, ":DATA?": answer}))
                self.assertEqual(dmm.read(), value)
                self.assertEqual(dmm.data(), value)

    def test_readings_invalid(self):
        for answer in ("", "DCL", "1.0,", '0,"No error"'):
            with self.subTest(answer), self.assertRaises(ValueError):
                Keithley2000(LoopbackDevice({":READ?": answer})).read()

    def test_trace_data(self):
        dev = LoopbackDevice({":TRAC:DATA?": "-3.4E-01VDC,-3.5E-01VDC"})
        self.assertEqual(Keithley2000(dev).trace_data(), [-0.34, -0.35])
        dev = LoopbackDevice({":TRAC:DATA?": "1.0"})
        self.assertEqual(Keithley2000(dev).trace_data(), [1.0])
        dev = LoopbackDevice({":TRAC:DATA?": ""})
        self.assertEqual(Keithley2000(dev).trace_data(), [])

    @mock.patch("SCPI.keithley2000.time.sleep")
    @mock.patch("SCPI.keithley2000.time.monotonic")
    def test_command_interval(self, monotonic, sleep):
        with mock.patch("serial.Serial"):
            dmm = Keithley2000(SerialDevice("/dev/null", 19200))
        # time before and after each write
        monotonic.side_effect = [100.0, 100.0, 100.01, 100.06, 100.2, 100.2]
        dmm.abort()  # long after the start, no wait
        dmm.abort()  # 10 ms after the previous one, waits the rest
        dmm.abort()  # long enough after the previous one
        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 0.04)

    @mock.patch("SCPI.keithley2000.time.sleep")
    def test_command_interval_not_serial(self, sleep):
        dmm = Keithley2000(LoopbackDevice())
        dmm.abort()
        dmm.abort()
        sleep.assert_not_called()
        self.assertEqual(dmm.device.written, [":ABOR", ":ABOR"])

    def test_nplc(self):
        F = Keithley2000.Function
        dev = LoopbackDevice({":VOLT:DC:NPLC?": "+1.000000E+01"})
        dmm = Keithley2000(dev)
        self.assertEqual(dmm.nplc(F.VoltageDC), 10)
        dmm.nplc(F.Resistance, 0.2)
        self.assertEqual(dev.written, [":VOLT:DC:NPLC?", ":RES:NPLC 0.2"])

    def test_calculate_limit_immediate(self):
        dev = LoopbackDevice()
        Keithley2000(dev).calculate_limit_immediate(3)
        self.assertEqual(dev.written, [":CALC3:IMM"])

    def test_route_channels(self):
        for method, arg in (
            ("route_close", -1),
            ("route_close", 0),
            ("route_close", 11),
            ("route_multi_close", [-3]),
            ("route_multi_close", [12]),
            ("route_multi_close", []),
            ("route_multi_open", [0]),
            ("route_multi_open", []),
        ):
            dev = LoopbackDevice()
            with self.subTest(method=method, arg=arg), self.assertRaises(ValueError):
                getattr(Keithley2000(dev), method)(arg)
            self.assertEqual(dev.written, [])
        dev = LoopbackDevice()
        Keithley2000(dev).route_multi_close([1, 11])
        Keithley2000(dev).route_close(10)
        self.assertEqual(dev.written, [":ROUT:MULT:CLOS (@1,11)", ":ROUT:CLOS (@10)"])

    def test_functions_without_setting(self):
        F = Keithley2000.Function
        for method, functions in (
            ("range", (F.Period, F.Frequency, F.Temperature, F.Diode, F.Continuity)),
            ("autorange", (F.Period, F.Frequency, F.Temperature, F.Diode)),
            ("digits", (F.Diode, F.Continuity)),
            ("null", (F.Diode, F.Continuity)),
            ("null_value", (F.Diode, F.Continuity)),
            ("null_acquire", (F.Diode, F.Continuity)),
        ):
            for function in functions:
                dev = LoopbackDevice()
                with self.subTest(method=method, function=function):
                    with self.assertRaisesRegex(ValueError, "not available"):
                        getattr(Keithley2000(dev), method)(function)
                    self.assertEqual(dev.written, [])
        dev = LoopbackDevice({":FREQ:DIG?": "5", ":VOLT:AC:RANG?": "10"})
        self.assertEqual(Keithley2000(dev).digits(F.Frequency), 5)
        self.assertEqual(Keithley2000(dev).range(F.VoltageAC), 10)

    def test_status_register_enable(self):
        K = Keithley2000
        dev = LoopbackDevice()
        dmm = K(dev)
        M = K.Register.Measurement
        R = K.MeasurementRegister
        flags = R.ReadingAvailable | R.BufferFull
        self.assertEqual(dmm.status_register_enable(M, flags), flags)
        self.assertEqual(dmm.status_register_enable(M, 32), 32)
        with self.assertRaises(ValueError):
            dmm.status_register_enable(K.Register.Operation, flags)
        self.assertEqual(dev.written, [":STAT:MEAS:ENAB 544", ":STAT:MEAS:ENAB 32"])

    def test_calculate_format_subsystem(self):
        K = Keithley2000
        for calc, form in ((1, K.CALC2Format.Mean), (2, K.CALC1Format.MXB)):
            dev = LoopbackDevice()
            with self.subTest(calc), self.assertRaisesRegex(ValueError, "valid"):
                K(dev).calculate_format(calc, form)
            self.assertEqual(dev.written, [])
        dev = LoopbackDevice()
        self.assertEqual(
            K(dev).calculate_format(2, K.CALC1Format.NONE), K.CALC2Format.NONE
        )
        self.assertEqual(dev.written, [":CALC2:FORM NONE"])

    def test_display_text(self):
        for text in ("1234567890123", 'say "hi"', "Ä°Ω"):
            dev = LoopbackDevice()
            with self.subTest(text), self.assertRaises(ValueError):
                Keithley2000(dev).display_text(text)
            self.assertEqual(dev.written, [])
        dev = LoopbackDevice()
        dmm = Keithley2000(dev)
        dmm.display_text("HELLO")
        dmm.display_text_clear()
        self.assertEqual(
            dev.written,
            [':DISP:TEXT:DATA "HELLO";:DISP:TEXT:STAT 1', ":DISP:TEXT:STAT 0"],
        )

    def test_configure_range(self):
        dev = LoopbackDevice({"*OPC?": "1", ":READ?": "1.5"})
        dmm = Keithley2000(dev)
        dmm.configure(Keithley2000.Function.VoltageDC, 10)
        self.assertEqual(dmm.measure(Keithley2000.Function.Resistance, 1e3), 1.5)
        self.assertEqual(
            dev.written,
            [":CONF:VOLT:DC", "*OPC?", ":VOLT:DC:RANG 10",
             ":CONF:RES", "*OPC?", ":RES:RANG 1000.0", ":READ?"],
        )  # fmt: skip
        with self.assertRaises(ValueError):
            dmm.configure(Keithley2000.Function.Frequency, 10)

    def test_trigger_count_query(self):
        for response, count in (("+9.9e37", 0), ("+1", 1), ("9999", 9999)):
            with self.subTest(response):
                dev = LoopbackDevice({":TRIG:COUN?": response})
                self.assertEqual(Keithley2000(dev).trigger_count(), count)

    def test_trace_feed_query(self):
        F = Keithley2000.Feed
        for response, feed in (
            ("SENS1", F.Sense),
            ("CALC1", F.Calculate),
            ("NONE", F.NONE),
        ):
            with self.subTest(response):
                dev = LoopbackDevice({":TRAC:FEED?": response})
                self.assertEqual(Keithley2000(dev).trace_feed(), feed)


class AFG2005Test(unittest.TestCase):
    def test_apply_query(self):
        dev = LoopbackDevice(
            {"SOUR:APPL?": '"SIN +6.50000000E+01,+1.000E+01,+0.00E+00"'}
        )
        settings = AFG2005(dev).apply()
        self.assertEqual(
            settings, AFG2005.Settings(AFG2005.Function.Sine, 65.0, 10.0, 0.0)
        )

    def test_apply_query_empty_line(self):
        dev = LoopbackDevice(
            {
                "SOUR:APPL?": '"SIN +1.00000000E+03,+5.000E-02,+0.00E+00"\r\n\n',
                "SYST:ERR?": "No Error",
            }
        )
        afg = AFG2112(dev)
        self.assertEqual(afg.apply().frequency, 1000.0)
        self.assertEqual(afg.system_error(), (0, "No error"))

    def test_function_arb(self):
        dev = LoopbackDevice({"SOUR:FUNC?": "ARB"})
        self.assertEqual(AFG2005(dev).function(), AFG2005.Function.User)

    def test_apply_keeps_zero_offset(self):
        dev = LoopbackDevice()
        AFG2005(dev).apply(AFG2005.Function.Square, 1e3, 2.0, 0.0)
        self.assertEqual(dev.written, ["SOUR:APPL:SQU 1000.0,2.0,0.0"])

    def test_apply_arguments(self):
        dev = LoopbackDevice()
        afg = AFG2005(dev)
        self.assertEqual(
            afg.apply(AFG2005.Function.Ramp, amplitude=0.5),
            AFG2005.Settings(AFG2005.Function.Ramp, None, 0.5, None),
        )
        self.assertEqual(dev.written, ["SOUR:APPL:RAMP ,0.5,"])
        sine = AFG2005.Function.Sine
        for kwargs in ({"frequency": 1e3}, {"function": sine, "amplitude": 30}):
            with self.subTest(kwargs), self.assertRaises(ValueError):
                afg.apply(**kwargs)
        self.assertEqual(len(dev.written), 1)

    def test_data(self):
        dev = LoopbackDevice()
        AFG2005(dev).data([1, -2])
        self.assertEqual(bytes(dev.raw), b"DATA:DAC VOLATILE,0,1,-2\n")
        dev = LoopbackDevice()
        AFG2005(dev).data(AFG2005.list_to_bytes([1, -2]))
        self.assertEqual(bytes(dev.raw), b"DATA:DAC VOLATILE,0,#14\x01\x00\xfe\xff\n")
        dev = LoopbackDevice()
        AFG2005(dev).data(AFG2005.list_to_bytes([0] * 4096))
        self.assertTrue(bytes(dev.raw).startswith(b"DATA:DAC VOLATILE,0,#48192"))
        afg = AFG2005(LoopbackDevice())
        for data in ([512], list(range(4097)), bytes(2 * 4097), b"\x00\x01\x02"):
            with self.subTest(len(data)), self.assertRaises(ValueError):
                afg.data(data)

    def test_frequency_rounded(self):
        dev = LoopbackDevice()
        afg = AFG2005(dev)
        self.assertEqual(afg.frequency(8000 / 3966), 2.0)
        self.assertEqual(afg.frequency(1000.06), 1000.1)
        afg.apply(AFG2005.Function.User, 2.0171457)
        self.assertEqual(
            dev.written, ["SOUR:FREQ 2.0", "SOUR:FREQ 1000.1", "SOUR:APPL:USER 2.0,,"]
        )

    def test_data_file_text(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("# arbitrary waveform\n1, -2\n\n+3  -4\n")
            path = f.name
        try:
            dev = LoopbackDevice()
            AFG2005(dev).data(file=path)
            self.assertEqual(
                bytes(dev.raw),
                b"DATA:DAC VOLATILE,0,#18"
                + AFG2005.list_to_bytes([1, -2, 3, -4])
                + b"\n",
            )
        finally:
            os.unlink(path)

    def test_data_file_binary(self):
        points = [511, -511, 0]
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(AFG2005.list_to_bytes(points))
            path = f.name
        try:
            dev = LoopbackDevice()
            AFG2005(dev).data(file=path)
            self.assertEqual(
                bytes(dev.raw),
                b"DATA:DAC VOLATILE,0,#16" + AFG2005.list_to_bytes(points) + b"\n",
            )
        finally:
            os.unlink(path)

    def test_data_file_errors(self):
        def write(content) -> str:
            with tempfile.NamedTemporaryFile(delete=False) as f:
                f.write(content if isinstance(content, bytes) else content.encode())
                path = f.name
            self.addCleanup(os.unlink, path)
            return path

        afg = AFG2005(LoopbackDevice())
        cases = {
            "neither": {},
            "both": {"data": [1], "file": write("1")},
            "out of range": {"file": write("512")},
            "too many points": {"file": write(",".join(["1"] * 4097))},
            "not an int": {"file": write("1.5")},
            "no points": {"file": write("# only a comment\n")},
            "odd binary length": {"file": write(b"\xff\xfe\x00")},
        }
        for label, kwargs in cases.items():
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    afg.data(**kwargs)
        with self.assertRaises(OSError):
            afg.data(file="/nonexistent/points.txt")


class AFG2112Test(unittest.TestCase):
    def test_sweep_frequencies(self):
        dev = LoopbackDevice(
            {"SOUR:FREQ:STAR?": "+1.0E+02", "SOUR:FREQ:STOP?": "+1.0E+03"}
        )
        awg = AFG2112(dev)
        Sweep = AFG2112.Modulation.Sweep
        self.assertEqual(awg.modulation_startstop_frequency(Sweep), (100, 1000))
        awg.modulation_startstop_frequency(Sweep, (2000, 500))
        self.assertEqual(dev.written[2:], ["SOUR:FREQ:STAR 2000", "SOUR:FREQ:STOP 500"])
        with self.assertRaises(ValueError):
            awg.modulation_startstop_frequency(Sweep, (100, 13e6))
        self.assertEqual(len(dev.written), 4)

    def test_gate_and_modulation_frequency(self):
        dev = LoopbackDevice()
        awg = AFG2112(dev)
        for t in (0, 0.5, 100):
            with self.subTest(t), self.assertRaises(ValueError):
                awg.gate(t)
        for freq in (0.001, 20001):
            with self.subTest(freq), self.assertRaises(ValueError):
                awg.modulation_frequency(AFG2112.Modulation.AM, freq)
        self.assertEqual(dev.written, [])
        awg.gate(10)
        awg.modulation_frequency(AFG2112.Modulation.FM, 0.002)
        self.assertEqual(dev.written, ["COUN:GAT 10", "SOUR:FM:INT:FREQ 0.002"])


class DP800Test(unittest.TestCase):
    @staticmethod
    def psu(responses=None, model=DP832):
        dev = LoopbackDevice(responses)
        psu = model(dev)
        psu.SETTLE = 0
        return dev, psu

    def test_questionable_flags(self):
        for model, names in (
            (DP832, {"Temperature", "Fan", "Instrument"}),
            (DP811, {"Voltage", "Current", "Temperature", "OVP", "OCP", "Fan",
                     "Instrument"}),
        ):  # fmt: skip
            flags = typing.get_type_hints(model.status_questionable_enable)["return"]
            self.assertEqual({f.name for f in flags}, names, model)
        dev, psu = self.psu({":STAT:QUES:ENAB?": "8208"})
        Q = DP832.QuestionableRegister
        self.assertEqual(psu.status_questionable_enable(), Q.Instrument | Q.Temperature)

    def test_settle(self):
        dev, psu = self.psu({"*IDN?": "RIGOL"})
        psu.SETTLE = 10
        psu.clear()
        with mock.patch("time.sleep") as sleep:
            psu.identification()
        sleep.assert_called_once()

    def test_apply_query_channel(self):
        dev, psu = self.psu({":APPL? CH1": "CH1:30V/3A,26.000,0.100"})
        self.assertEqual(psu.apply(channel=1), DP800.Channel(1, 26.0, 0.1, "30V/3A"))

    def test_apply_query_current_channel(self):
        dev, psu = self.psu({":APPL?": "26.000,0.100"})
        self.assertEqual(psu.apply(), DP800.Channel(None, 26.0, 0.1))

    def test_apply_set(self):
        dev, psu = self.psu()
        psu.apply(3.3, 0.5, channel=2)
        psu.apply(5)
        self.assertEqual(dev.written, [":APPL CH2,3.3,0.5", ":APPL 5"])

    def test_value_first_channel_keyword(self):
        dev, psu = self.psu({":SOUR2:VOLT?": "5.000"})
        psu.voltage(5)
        psu.current(1, channel=2)
        self.assertEqual(psu.voltage(channel=2), 5.0)
        self.assertEqual(dev.written, [":VOLT 5", ":SOUR2:CURR 1", ":SOUR2:VOLT?"])
        with self.assertRaises(TypeError):
            psu.voltage(2, 5)

    def test_voltage_limit(self):
        dev, psu = self.psu()
        with self.assertRaises(ValueError):
            psu.voltage(6, channel=3)
        with self.assertRaises(ValueError):
            psu.output(True, channel=4)
        self.assertEqual(dev.written, [])

    def test_negative_channel(self):
        dev, psu = self.psu(model=DP831)
        psu.voltage(-20, channel=3)
        self.assertEqual(dev.written, [":SOUR3:VOLT -20"])
        with self.assertRaises(ValueError):
            psu.voltage(5, channel=3)

    def test_measure_all(self):
        dev, psu = self.psu({":MEAS:ALL? CH2": "2.0000,0.0500,0.100"})
        self.assertEqual(
            psu.measure_all(channel=2), {"voltage": 2.0, "current": 0.05, "power": 0.1}
        )

    def test_output(self):
        dev, psu = self.psu({":OUTP? CH1": "ON"})
        self.assertTrue(psu.output(channel=1))
        psu.set_outputs(ch1=False, ch3=True)
        self.assertEqual(dev.written, [":OUTP? CH1", ":OUTP CH1,OFF", ":OUTP CH3,ON"])

    def test_protection(self):
        dev, psu = self.psu({":OUTP:OCP:QUES? CH1": "YES", ":OUTP:OVP:QUES?": "NO"})
        self.assertTrue(psu.protection_tripped(DP800.Protection.Current, channel=1))
        self.assertFalse(psu.protection_tripped(DP800.Protection.Voltage))
        psu.protection_value(DP800.Protection.Voltage, 10.5, channel=2)
        self.assertEqual(dev.written[-1], ":OUTP:OVP:VAL CH2,10.5")
        with self.assertRaises(ValueError):
            psu.protection_value(DP800.Protection.Current, 3.5, channel=1)

    def test_step_with_unit(self):
        dev, psu = self.psu({":SOUR1:VOLT:STEP?": "0.100V"})
        self.assertEqual(psu.voltage_step(channel=1), 0.1)

    def test_sense_not_supported(self):
        dev, psu = self.psu({":OUTP:SENS? CH1": "NONE"}, DP822)
        self.assertIsNone(psu.output_sense(channel=1))

    def test_channel_info(self):
        dev, psu = self.psu({":INST?": "CH1:30V/3A"})
        self.assertEqual(psu.channel_info(), (1, "30V/3A"))

    def test_couple(self):
        dev, psu = self.psu({":INST:COUP?": "CH1:30V/3A,CH2:30V/3A"})
        self.assertEqual(psu.couple(), [1, 2])
        psu.couple([1, 2, 3])
        psu.couple([])
        self.assertEqual(dev.written[1:], [":INST:COUP ALL", ":INST:COUP NONE"])

    def test_output_range(self):
        dev, psu = self.psu({":OUTP:RANG?": "40V/5A"}, model=DP811)
        self.assertEqual(psu.output_range(), DP800.Range.P40V)

    def test_analyze_value(self):
        dev, psu = self.psu({":ANAL:VAL? 5": "Volt:1.2817V,Curr:0.0485A,Power:0.0622W"})
        self.assertEqual(
            psu.analyze_value(5),
            {"voltage": 1.2817, "current": 0.0485, "power": 0.0622},
        )
        dev, psu = self.psu({":ANAL:VAL? 1000": "NULL"})
        with self.assertRaisesRegex(ValueError, "outside the record"):
            psu.analyze_value(1000)

    def test_trigger_out_condition(self):
        dev, psu = self.psu({":TRIG:OUT:COND? D1": ">V,8.800"})
        cond = DP800.TriggerOutCondition
        self.assertEqual(psu.trigger_out_condition(1), (cond.VoltageAbove, 8.8))
        psu.trigger_out_condition(2, cond.Auto)
        self.assertEqual(dev.written[-1], ":TRIG:OUT:COND D2,AUTO")

    def test_system_error(self):
        dev, psu = self.psu({"SYST:ERR?": '-113,"Undefined header; keyword"'})
        self.assertEqual(psu.system_error(), (-113, "Undefined header; keyword"))

    def test_self_test(self):
        dev, psu = self.psu({"*TST?": "TopBoard:PASS,BottomBoard:FAIL,Fan:PASS"})
        self.assertFalse(psu.test())


class HP34401ATest(unittest.TestCase):
    F = HP34401A.Function

    def test_configure_query(self):
        dev = LoopbackDevice({"CONF?": '"VOLT +1.000000E+01,+1.000000E-05"'})
        config = HP34401A(dev).configure()
        self.assertEqual(config, HP34401A.Configuration(self.F.VoltageDC, 10.0, 1e-5))

    def test_configure_query_without_range(self):
        dev = LoopbackDevice({"CONF?": '"CONT"'})
        self.assertEqual(
            HP34401A(dev).configure(), HP34401A.Configuration(self.F.Continuity)
        )

    @mock.patch("SCPI.hp34401.time.sleep")
    def test_synchronize(self, sleep):
        with mock.patch("serial.Serial") as serial:
            port = serial.return_value
            port.dsr = True
            dmm = HP34401A(SerialDevice("/dev/null", 9600, timeout=5.0, dsrdtr=True))
            port.reset_mock()
            port.read.side_effect = [b""]
            dmm.synchronize()
        writes = [c.args[0] for c in port.write.mock_calls]
        self.assertEqual(writes[0], b"\x03")
        # the Ctrl-C drops an unprocessed SYST:REM, enter remote again before *IDN?
        commands = [w.strip() for w in writes[1:]]
        self.assertLess(commands.index(b"SYST:REM"), commands.index(b"*IDN?"))
        self.assertEqual(port.reset_input_buffer.call_count, 1)

    def test_synchronize_not_serial(self):
        dev = LoopbackDevice()
        HP34401A(dev).synchronize()
        self.assertEqual(dev.written, [])

    def test_null(self):
        dev = LoopbackDevice(
            {"FUNC?": '"VOLT"', "CALC:STAT?": "1", "CALC:FUNC?": "NULL"}
        )
        dmm = HP34401A(dev)
        self.assertTrue(dmm.null(self.F.VoltageDC))
        dmm.null(self.F.VoltageDC, True)
        dmm.null_value(self.F.VoltageDC, 1.5)
        self.assertEqual(
            dev.written,
            ["FUNC?", "CALC:STAT?", "CALC:FUNC?",
             "FUNC?", "CALC:FUNC NULL", "CALC:STAT ON",
             "FUNC?", "CALC:NULL:OFFS 1.5"],
        )  # fmt: skip
        dev.written.clear()
        with self.assertRaises(ValueError):
            dmm.null(self.F.Resistance, True)
        with self.assertRaises(ValueError):
            dmm.null(self.F.Diode, True)

    def test_ac_bandwidth(self):
        dev = LoopbackDevice()
        dmm = HP34401A(dev)
        dmm.ac_bandwidth(self.F.CurrentAC, 3)
        self.assertEqual(dev.written, ["DET:BAND 3"])
        with self.assertRaises(ValueError):
            dmm.ac_bandwidth(self.F.VoltageDC, 3)

    def test_configure_set(self):
        dev = LoopbackDevice({"CONF?": '"VOLT:RAT +1.000000E+01,+1.000000E-05"'})
        dmm = HP34401A(dev)
        config = dmm.configure(self.F.VoltageRatio, 10, 1e-5)
        self.assertEqual(config.function, self.F.VoltageRatio)
        dmm.configure(self.F.CurrentDC)
        dmm.configure(self.F.Diode)
        self.assertEqual(
            dev.written[::2], ["CONF:VOLT:DC:RAT 10,1e-05", "CONF:CURR:DC", "CONF:DIOD"]
        )

    def test_configure_invalid(self):
        dev = LoopbackDevice()
        dmm = HP34401A(dev)
        with self.assertRaises(ValueError):
            dmm.configure(self.F.VoltageDC, None, 1e-5)
        with self.assertRaises(ValueError):
            dmm.configure(self.F.Continuity, 1000)
        with self.assertRaises(ValueError):
            dmm.configure(self.F.Capacitance)
        self.assertEqual(dev.written, [])

    def test_measure_readings(self):
        dev = LoopbackDevice({"MEAS:FREQ? 10": "+1.00000000E+03,+1.00100000E+03"})
        self.assertEqual(HP34401A(dev).measure(self.F.Frequency, 10), [1000.0, 1001.0])

    def test_read_single(self):
        dev = LoopbackDevice({"READ?": "-9.90000000E+37"})
        self.assertEqual(HP34401A(dev).read(), -9.9e37)

    def test_function(self):
        dev = LoopbackDevice({"FUNC?": '"CURR"'})
        dmm = HP34401A(dev)
        self.assertEqual(dmm.function(), self.F.CurrentDC)
        dmm.function(self.F.Resistance)
        self.assertEqual(dev.written[-1], 'FUNC "RES"')

    def test_range(self):
        dev = LoopbackDevice({"FREQ:VOLT:RANG?": "+1.00000000E+01"})
        dmm = HP34401A(dev)
        self.assertEqual(dmm.threshold(self.F.Frequency), 10.0)
        dmm.threshold(self.F.Period, 1)
        dmm.threshold_autorange(self.F.Period, True)
        dmm.range(self.F.CurrentAC, 1)
        self.assertEqual(
            dev.written,
            ["FREQ:VOLT:RANG?", "PER:VOLT:RANG 1", "PER:VOLT:RANG:AUTO ON",
             "CURR:AC:RANG 1"],
        )  # fmt: skip
        for method, function in (
            (dmm.range, self.F.Continuity),
            (dmm.range, self.F.Frequency),
            (dmm.threshold, self.F.VoltageDC),
        ):
            with self.subTest(method.__name__), self.assertRaises(ValueError):
                method(function, 1)

    def test_nplc(self):
        dev = LoopbackDevice()
        dmm = HP34401A(dev)
        dmm.nplc(self.F.Resistance, 0.2)
        self.assertEqual(dev.written, ["RES:NPLC 0.2"])
        with self.assertRaises(ValueError):
            dmm.nplc(self.F.VoltageDC, 2)
        with self.assertRaises(ValueError):
            dmm.nplc(self.F.VoltageAC, 1)

    def test_trigger_count_infinite(self):
        dev = LoopbackDevice({"TRIG:COUN?": "+9.90000000E+37"})
        dmm = HP34401A(dev)
        self.assertEqual(dmm.trigger_count(), 0)
        self.assertEqual(dmm.trigger_count(0), 0)
        self.assertEqual(dmm.trigger_count(math.inf), 0)
        dmm.trigger_count(5)
        self.assertEqual(
            dev.written[1:], ["TRIG:COUN INF", "TRIG:COUN INF", "TRIG:COUN 5"]
        )
        for count in (1.5, -1, 50001):
            with self.subTest(count), self.assertRaises(ValueError):
                dmm.trigger_count(count)
        self.assertEqual(len(dev.written), 4)
        dev = LoopbackDevice({"TRIG:COUN?": "+2.00000000E+00"})
        self.assertEqual(HP34410A(dev).trigger_count(), 2)

    def test_display_text_quotes(self):
        dev = LoopbackDevice({"DISP:TEXT?": '"SAY ""HI"""'})
        dmm = HP34401A(dev)
        dmm.display_text('SAY "HI"')
        self.assertEqual(dev.written, ['DISP:TEXT "SAY ""HI"""'])
        self.assertEqual(dmm.display_text(), 'SAY "HI"')

    def test_system_errors(self):
        dev = LoopbackDevice()
        dev.queue(
            '-410,"Query INTERRUPTED"\r\n-221,"Settings conflict"\r\n+0,"No error"\r\n'
        )
        errors = HP34401A(dev).system_errors()
        self.assertEqual(
            errors, [(-410, "Query INTERRUPTED"), (-221, "Settings conflict")]
        )

    def test_data_feed(self):
        dev = LoopbackDevice({"DATA:FEED?": '""'})
        dmm = HP34401A(dev)
        self.assertFalse(dmm.data_feed())
        dmm.data_feed(True)
        self.assertEqual(dev.written[-1], 'DATA:FEED RDG_STORE, "CALC"')

    def test_statistics(self):
        dev = LoopbackDevice(
            {
                "CALC:AVER:MIN?": "-1.0E-03",
                "CALC:AVER:MAX?": "+2.0E-03",
                "CALC:AVER:AVER?": "+5.0E-04",
                "CALC:AVER:COUN?": "+3.00000000E+00",
            }
        )
        stats = HP34401A(dev).statistics()
        self.assertEqual(
            stats, {"minimum": -0.001, "maximum": 0.002, "average": 0.0005, "count": 3}
        )


class HP34410ATest(unittest.TestCase):
    F = HP34410A.Function

    def test_configure_temperature(self):
        dev = LoopbackDevice(
            {"CONF?": '"TEMP THER,5000,+1.00000000E+00,+3.00000000E-07"'}
        )
        dmm = HP34410A(dev)
        config = dmm.configure_temperature(HP34410A.Transducer.Thermistor, 5000)
        self.assertEqual(dev.written[0], "CONF:TEMP THER,5000")
        self.assertEqual(config.transducer, HP34410A.Transducer.Thermistor)
        self.assertEqual(config.transducer_type, 5000)
        self.assertIsNone(config.range)
        with self.assertRaises(ValueError):
            dmm.configure_temperature(HP34410A.Transducer.RTD, 5000)

    def test_configure_ratio_not_supported(self):
        with self.assertRaises(ValueError):
            HP34410A(LoopbackDevice()).measure(self.F.VoltageRatio)

    def test_read_memory_empty(self):
        dev = LoopbackDevice({"DATA:POIN?": "+0"})
        self.assertEqual(HP34410A(dev).read_memory(), [])
        self.assertEqual(dev.written, ["DATA:POIN?"])

    def test_read_memory_negative(self):
        dev = LoopbackDevice({"DATA:POIN?": "+3"})
        with self.assertRaises(ValueError):
            HP34410A(dev).read_memory(-1)
        self.assertEqual(dev.written, [])

    def test_read_memory_ascii(self):
        dev = LoopbackDevice(
            {"DATA:POIN?": "+1", "R? 5": "#215+2.84730041E-03", "FORM?": "ASC,9"}
        )
        self.assertEqual(HP34410A(dev).read_memory(5), [2.84730041e-03])

    def test_read_memory_real(self):
        block = struct.pack("<2d", 1.5, -0.25)
        dev = LoopbackDevice(
            {
                "DATA:POIN?": "+2",
                "R?": b"#216" + block,
                "FORM?": "REAL,64",
                "FORM:BORD?": "SWAP",
            }
        )
        self.assertEqual(HP34410A(dev).read_memory(), [1.5, -0.25])

    def test_data_remove_not_enough_readings(self):
        dev = LoopbackDevice({"DATA:POIN?": "+2"})
        with self.assertRaises(ValueError):
            HP34410A(dev).data_remove(3)

    def test_data_last_with_unit(self):
        dev = LoopbackDevice({"DATA:LAST?": "+2.84730041E-03 VDC"})
        self.assertEqual(HP34410A(dev).data_last(), 2.84730041e-03)

    def test_aperture(self):
        dev = LoopbackDevice()
        dmm = HP34410A(dev)
        dmm.aperture(self.F.VoltageDC, 0.0005)
        dmm.aperture(self.F.Period, 0.001)
        self.assertEqual(dev.written, ["VOLT:DC:APER 0.0005", "PER:APER 0.001"])
        with self.assertRaises(ValueError):
            dmm.aperture(self.F.Frequency, 0.5)
        with self.assertRaises(ValueError):
            dmm.aperture(self.F.VoltageDC, 2)

    def test_aperture_query(self):
        F = self.F
        for cls, valid, invalid in (
            (
                HP34401A,
                (F.Frequency, F.Period),
                (F.VoltageDC, F.VoltageAC, F.Continuity),
            ),
            (HP34410A, (F.VoltageDC, F.Temperature, F.Period), (F.CurrentAC, F.Diode)),
        ):
            for function in invalid:
                dev = LoopbackDevice()
                with self.subTest(cls=cls, function=function):
                    with self.assertRaisesRegex(ValueError, "only for .*Period"):
                        cls(dev).aperture(function)
                    self.assertEqual(dev.written, [])
            for function in valid:
                dev = LoopbackDevice({f"{function.value}:APER?": "+1.0E-01"})
                self.assertEqual(cls(dev).aperture(function), 0.1)
        with self.assertRaisesRegex(ValueError, "^Capacitance is not supported by the"):
            HP34401A(LoopbackDevice()).aperture(F.Capacitance)

    def test_fetch_peak(self):
        dev = LoopbackDevice(
            {
                "FUNC?": '"VOLT:AC"',
                "VOLT:AC:PEAK:STAT?": "1",
                "FETC:VOLT:AC:PTP?": "+1.0E-02",
            }
        )
        self.assertEqual(
            HP34410A(dev).fetch_peak(self.F.VoltageAC), {"peak_to_peak": 0.01}
        )

    def test_fetch_peak_without_detection(self):
        for function, state in (('"VOLT"', "0"), ('"CURR"', "1")):
            dev = LoopbackDevice({"FUNC?": function, "VOLT:DC:PEAK:STAT?": state})
            with self.subTest(function), self.assertRaisesRegex(ValueError, "peak"):
                HP34410A(dev).fetch_peak(self.F.VoltageDC)
            self.assertFalse(any(c.startswith("FETC") for c in dev.written))

    def test_rtd_transducer_message(self):
        dmm = HP34410A(LoopbackDevice())
        with self.assertRaisesRegex(
            ValueError, r"^transducer must be RTD or FRTD \(got FThermistor\)$"
        ):
            dmm.rtd_offset_compensation(HP34410A.Transducer.FThermistor)

    def test_state_name(self):
        dev = LoopbackDevice({"MEM:STAT:NAME? 2": "MY_STATE"})
        dmm = HP34410A(dev)
        self.assertEqual(dmm.state_name(2), "MY_STATE")
        dmm.state_name(2, "BENCH_1")
        dmm.state_name(2, "")
        self.assertEqual(
            dev.written[1:], ["MEM:STAT:NAME 2,BENCH_1", "MEM:STAT:NAME 2"]
        )
        with self.assertRaises(ValueError):
            dmm.state_name(2, "1 invalid")
        with self.assertRaises(ValueError):
            dmm.save(5)

    def test_power_on_state(self):
        dev = LoopbackDevice({"MEM:STAT:REC:AUTO?": "0"})
        dmm = HP34410A(dev)
        self.assertIsNone(dmm.power_on_state())
        dmm.power_on_state(1)
        self.assertEqual(
            dev.written[1:], ["MEM:STAT:REC:SEL 1", "MEM:STAT:REC:AUTO ON"]
        )

    def test_state_names(self):
        dev = LoopbackDevice({"MEM:STAT:CAT?": '"POWER_DOWN","STATE_1","STATE_2"'})
        self.assertEqual(
            HP34410A(dev).state_names(), ["POWER_DOWN", "STATE_1", "STATE_2"]
        )

    def test_type_hints(self):
        for cls in (HP34401A, HP34410A):
            for name in dir(cls):
                attr = getattr(cls, name)
                if (
                    not name.startswith("_")
                    and callable(attr)
                    and not isinstance(attr, type)
                ):
                    typing.get_type_hints(attr)


if __name__ == "__main__":
    unittest.main()
