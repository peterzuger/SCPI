#!/usr/bin/env python
import socket
import unittest
from unittest import mock

from SCPI import SCPI
from SCPI.device import LoopbackDevice, SerialDevice, SocketDevice, make_device


class LoopbackDeviceTest(unittest.TestCase):
    def test_records_messages(self):
        dev = LoopbackDevice()
        dev.write("*RST")
        dev.write(b":CONF:VOLT:DC")
        self.assertEqual(dev.written, ["*RST", ":CONF:VOLT:DC"])

    def test_responses(self):
        dev = LoopbackDevice({"MEAS?": "+1.25E+00"})
        dev.write("MEAS?")
        self.assertEqual(dev.read_float(), 1.25)

    def test_binary_block(self):
        dev = LoopbackDevice()
        dev.queue(b"#15hello\n")
        self.assertEqual(dev.read_binary_block(), b"hello")

    def test_binary_block_text(self):
        dev = LoopbackDevice()
        dev.queue(b"ACME,1000\n1.5\n")
        with self.assertRaisesRegex(ValueError, "ACME,1000"):
            dev.read_binary_block()
        self.assertEqual(dev.read_float(), 1.5)

    def test_binary_block_incomplete(self):
        for data in (b"", b"#", b"#3", b"#31", b"#15hel"):
            dev = LoopbackDevice()
            dev.queue(data)
            with self.subTest(data), self.assertRaises(TimeoutError):
                dev.read_binary_block()

    def test_timeout(self):
        dev = LoopbackDevice()
        with self.assertRaises(TimeoutError):
            dev.readline()


class SocketDeviceTest(unittest.TestCase):
    def test_closed_connection(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            dev = SocketDevice("127.0.0.1", server.getsockname()[1], timeout=2)
            conn, _ = server.accept()
            conn.sendall(b"ACME\n\n#15hel")
            conn.close()
            self.assertEqual(dev.readline(), "ACME")
            self.assertEqual(dev.readline(), "")
            with self.assertRaises(ConnectionError):
                dev.read_binary_block()
            with self.assertRaises(ConnectionError):
                dev.readline()
            dev.close()


class MakeDeviceTest(unittest.TestCase):
    def test_paths(self):
        with mock.patch("SCPI.device.usbtmcDevice") as usbtmc:
            make_device("/dev/usbtmc0", timeout=3)
        usbtmc.assert_called_once_with("/dev/usbtmc0", timeout=3)
        with mock.patch("SCPI.device.SerialDevice") as serial:
            make_device(
                "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0", baudrate=9600
            )
        serial.assert_called_once_with(
            "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0",
            baudrate=9600,
            timeout=None,
            dsrdtr=False,
        )

    def test_hosts(self):
        for dev, port, expected in (
            ("dmm-host", 5025, ("dmm-host", 5025)),
            ("192.168.1.5", 5555, ("192.168.1.5", 5555)),
            ("dmm.lan", None, ("dmm.lan", None)),
            ("dmm-host:5000", 5025, ("dmm-host", 5000)),
            ("dmm-host:5000", None, ("dmm-host", 5000)),
            ("fe80::1", 5025, ("fe80::1", 5025)),
            ("[fe80::1]:5000", 5025, ("fe80::1", 5000)),
        ):
            with self.subTest(dev), mock.patch("SCPI.device.SocketDevice") as sock:
                if expected[1] is None:
                    with self.assertRaises(ValueError):
                        make_device(dev, port=port)
                    sock.assert_not_called()
                else:
                    make_device(dev, port=port, timeout=2)
                    sock.assert_called_once_with(*expected, timeout=2)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            make_device("")


class SCPITest(unittest.TestCase):
    def test_identification(self):
        dev = LoopbackDevice({"*IDN?": "ACME,1000,123,1.0"})
        with SCPI(dev) as scpi:
            self.assertEqual(scpi.identification(), "ACME,1000,123,1.0")

    def test_operation_complete(self):
        dev = LoopbackDevice({"*OPC?": "1"})
        self.assertTrue(SCPI(dev).operation_complete())

    def test_operation_complete_timeout(self):
        with self.assertRaises(TimeoutError):
            SCPI(LoopbackDevice()).operation_complete(timeout=0.01)

    def test_operation_complete_uses_timeout(self):
        for timeout in (0.5, 30.0):
            dev = LoopbackDevice({"*OPC?": "1"})
            dev._timeout = 5.0
            with mock.patch.object(dev, "_set_timeout") as set_timeout:
                self.assertTrue(SCPI(dev).operation_complete(timeout))
            self.assertEqual(
                set_timeout.mock_calls, [mock.call(timeout), mock.call(5.0)]
            )

    def test_operation_complete_invalid_timeout(self):
        for timeout in (0, -1):
            dev = LoopbackDevice({"*OPC?": "1"})
            with self.subTest(timeout), self.assertRaises(ValueError):
                SCPI(dev).operation_complete(timeout)
            self.assertEqual(dev.written, [])

    def test_self_test_timeout(self):
        dev = LoopbackDevice({"*TST?": "0"})
        dev._timeout = 5.0
        with mock.patch.object(dev, "_set_timeout") as set_timeout:
            self.assertTrue(SCPI(dev).test())
        self.assertEqual(set_timeout.mock_calls, [mock.call(30.0), mock.call(5.0)])

    def test_synchronize(self):
        with mock.patch("serial.Serial") as serial:
            port = serial.return_value
            port.read.side_effect = [b"A", b""]
            SCPI(SerialDevice("/dev/null", 9600, timeout=5.0)).synchronize()
        port.write.assert_any_call(b"*IDN?")
        port.reset_input_buffer.assert_called_once()
        self.assertEqual(port.timeout, 5.0)

    def test_synchronize_not_serial(self):
        dev = LoopbackDevice({"*IDN?": "ACME", "VAL?": "1.5"})
        scpi = SCPI(dev)
        scpi.synchronize()
        self.assertEqual(scpi.scpi_query("VAL?"), "1.5")

    def test_raw(self):
        dev = LoopbackDevice({"SYST:ERR?": '0,"No error"'})
        scpi = SCPI(dev)
        scpi.scpi_write("OUTP ON")
        self.assertEqual(scpi.scpi_query("SYST:ERR?"), '0,"No error"')
        self.assertEqual(dev.written, ["OUTP ON", "SYST:ERR?"])

    def test_raw_binary(self):
        dev = LoopbackDevice()
        dev.queue(b"#14\x00\x01\x02\x03\n")
        self.assertEqual(SCPI(dev).scpi_query_binary("WAV:DATA?"), b"\x00\x01\x02\x03")


if __name__ == "__main__":
    unittest.main()
