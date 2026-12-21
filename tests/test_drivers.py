#!/usr/bin/env python
import typing
import unittest

from SCPI.afg2000 import AFG2005
from SCPI.device import LoopbackDevice
from SCPI.dp800 import DP800, DP811, DP831, DP832
from SCPI.hp54600 import HP54600, HP54601
from SCPI.keithley2000 import Keithley2000


class HP54600Test(unittest.TestCase):
    def test_digitize(self):
        dev = LoopbackDevice()
        HP54600(dev).digitize([1, 2])
        self.assertEqual(dev.written, [":DIG CHAN1,CHAN2"])

    def test_waveform_preamble(self):
        dev = LoopbackDevice(
            {":WAV:PRE?": "1,1,2000,1,2.0E-6,-1.0E-3,0,0.01,0.0,128"}
        )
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
                ":WAV:PRE?": "1,1,4,1,1.0E-6,-2.0E-6,0,0.5,0.0,128",
                ":WAV:DATA?": b"#14\x80\x82\x7e\x80",
            }
        )
        wf = HP54600(dev).read_waveform(1, points=4)
        self.assertEqual(wf.source, "CHAN1")
        self.assertEqual(wf.values, [0.0, 1.0, -1.0, 0.0])
        self.assertAlmostEqual(wf.x_origin, -2.0e-6)
        self.assertAlmostEqual(wf.times()[3], 1.0e-6)
        self.assertEqual(
            dev.written,
            [
                ":WAV:SOUR CHAN1",
                ":WAV:FORM BYTE",
                ":WAV:POIN 4",
                ":DIG CHAN1",
                ":WAV:PRE?",
                ":WAV:DATA?",
                ":RUN",
            ],
        )

    def test_measurment_source(self):
        dev = LoopbackDevice({":MEAS:SOUR?": "CHAN2"})
        scope = HP54600(dev)
        self.assertEqual(scope.measurment_source(), 2)
        scope.measurment_source(1)
        self.assertEqual(dev.written[-1], ":MEAS:SOUR CHAN1")

    def test_type_hints(self):
        hints = typing.get_type_hints(HP54600.WaveformPreamble)
        self.assertIs(hints["format"], HP54600.WaveformFormat)


class Keithley2000Test(unittest.TestCase):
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

    def test_calculate_limit_immediate(self):
        dev = LoopbackDevice()
        Keithley2000(dev).calculate_limit_immediate(3)
        self.assertEqual(dev.written, [":CALC3:IMM"])


class AFG2005Test(unittest.TestCase):
    def test_apply_query(self):
        dev = LoopbackDevice(
            {"SOUR:APPL?": '"SIN +6.50000000E+01,+1.000E+01,+0.00E+00"'}
        )
        settings = AFG2005(dev).apply()
        self.assertEqual(
            settings, AFG2005.Settings(AFG2005.Function.Sine, 65.0, 10.0, 0.0)
        )

    def test_function_arb(self):
        dev = LoopbackDevice({"SOUR:FUNC?": "ARB"})
        self.assertEqual(AFG2005(dev).function(), AFG2005.Function.User)

    def test_apply_keeps_zero_offset(self):
        dev = LoopbackDevice()
        AFG2005(dev).apply(AFG2005.Settings(AFG2005.Function.Square, 1e3, 2.0, 0.0))
        self.assertEqual(dev.written, ["SOUR:APPL:SQU 1000.0,2.0,0.0"])


class DP800Test(unittest.TestCase):
    @staticmethod
    def psu(responses=None, model=DP832):
        dev = LoopbackDevice(responses)
        psu = model(dev)
        psu.SETTLE = 0
        return dev, psu

    def test_apply_query_channel(self):
        dev, psu = self.psu({":APPL? CH1": "CH1:30V/3A,26.000,0.100"})
        self.assertEqual(psu.apply(1), DP800.Channel(1, 26.0, 0.1, "30V/3A"))

    def test_apply_query_current_channel(self):
        dev, psu = self.psu({":APPL?": "26.000,0.100"})
        self.assertEqual(psu.apply(), DP800.Channel(None, 26.0, 0.1))

    def test_apply_set(self):
        dev, psu = self.psu()
        psu.apply(2, 3.3, 0.5)
        psu.apply(None, 5)
        self.assertEqual(dev.written, [":APPL CH2,3.3,0.5", ":APPL 5"])

    def test_voltage_limit(self):
        dev, psu = self.psu()
        with self.assertRaises(ValueError):
            psu.voltage(3, 6)
        with self.assertRaises(ValueError):
            psu.output(4, True)
        self.assertEqual(dev.written, [])

    def test_negative_channel(self):
        dev, psu = self.psu(model=DP831)
        psu.voltage(3, -20)
        self.assertEqual(dev.written, [":SOUR3:VOLT -20"])
        with self.assertRaises(ValueError):
            psu.voltage(3, 5)

    def test_measure_all(self):
        dev, psu = self.psu({":MEAS:ALL? CH2": "2.0000,0.0500,0.100"})
        self.assertEqual(
            psu.measure_all(2), {"voltage": 2.0, "current": 0.05, "power": 0.1}
        )

    def test_output(self):
        dev, psu = self.psu({":OUTP? CH1": "ON"})
        self.assertTrue(psu.output(1))
        psu.set_outputs(ch1=False, ch3=True)
        self.assertEqual(dev.written, [":OUTP? CH1", ":OUTP CH1,OFF", ":OUTP CH3,ON"])

    def test_protection(self):
        dev, psu = self.psu({":OUTP:OCP:QUES? CH1": "YES", ":OUTP:OVP:QUES?": "NO"})
        self.assertTrue(psu.protection_tripped(DP800.Protection.Current, 1))
        self.assertFalse(psu.protection_tripped(DP800.Protection.Voltage))
        psu.protection_value(DP800.Protection.Voltage, 2, 10.5)
        self.assertEqual(dev.written[-1], ":OUTP:OVP:VAL CH2,10.5")
        with self.assertRaises(ValueError):
            psu.protection_value(DP800.Protection.Current, 1, 3.5)

    def test_step_with_unit(self):
        dev, psu = self.psu({":SOUR1:VOLT:STEP?": "0.100V"})
        self.assertEqual(psu.voltage_step(1), 0.1)

    def test_sense_not_supported(self):
        dev, psu = self.psu({":OUTP:SENS? CH1": "NONE"})
        self.assertIsNone(psu.output_sense(1))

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

    def test_trigger_out_condition(self):
        dev, psu = self.psu({":TRIG:OUT:COND? D1": ">V,8.800"})
        cond = DP800.TriggerOutCondition
        self.assertEqual(psu.trigger_out_condition(1), (cond.VoltageAbove, 8.8))
        psu.trigger_out_condition(2, cond.Auto)
        self.assertEqual(dev.written[-1], ":TRIG:OUT:COND D2,AUTO")

    def test_system_error(self):
        dev, psu = self.psu({":SYST:ERR?": '-113,"Undefined header; keyword"'})
        self.assertEqual(psu.system_error(), ("-113", "Undefined header; keyword"))

    def test_self_test(self):
        dev, psu = self.psu({"*TST?": "TopBoard:PASS,BottomBoard:FAIL,Fan:PASS"})
        self.assertFalse(psu.test())


if __name__ == "__main__":
    unittest.main()
