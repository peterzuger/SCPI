#!/usr/bin/env python
import typing
import unittest

from SCPI.afg2000 import AFG2005
from SCPI.device import LoopbackDevice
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
        dev = LoopbackDevice({":WAV:BYT?": "MSB"})
        scope = HP54600(dev)
        self.assertEqual(scope.waveform_byteorder(), HP54600.ByteOrder.MSBfirst)
        scope.waveform_byteorder(HP54600.ByteOrder.LSBfirst)
        self.assertEqual(dev.written[-1], ":WAV:BYT LSB")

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

    def test_apply_keeps_zero_offset(self):
        dev = LoopbackDevice()
        AFG2005(dev).apply(AFG2005.Settings(AFG2005.Function.Square, 1e3, 2.0, 0.0))
        self.assertEqual(dev.written, ["SOUR:APPL:SQU 1000.0,2.0,0.0"])


if __name__ == "__main__":
    unittest.main()
