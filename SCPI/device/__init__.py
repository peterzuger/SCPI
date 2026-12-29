#!/usr/bin/env python
from .util import Device
from .loopback import LoopbackDevice
from .serial import SerialDevice
from .socket import SocketDevice
from .usbtmc import usbtmcDevice


def make_device(dev, **kwargs):
    """Open `dev`: a USB-TMC or serial device path, otherwise a network host.

    A host can include the port ("dmm:5025", "[::1]:5025"), which overrides the
    `port` argument.
    """
    if isinstance(dev, Device):
        return dev

    if not dev:
        raise ValueError("invalid device config")

    if dev.startswith("/"):
        if "/dev/usbtmc" in dev:
            return usbtmcDevice(dev, timeout=kwargs.get("timeout"))
        return SerialDevice(
            dev,
            baudrate=kwargs.get("baudrate"),
            timeout=kwargs.get("timeout"),
            dsrdtr=kwargs.get("dsrdtr", False),
        )

    host, port = dev, kwargs.get("port")
    name, sep, number = dev.rpartition(":")
    # a bare IPv6 address has colons too, it needs brackets to include a port
    if sep and number.isdigit() and (":" not in name or name.startswith("[")):
        host, port = name, int(number)
    if port is None:
        raise ValueError(f"no port given for host {dev!r}")
    return SocketDevice(host.strip("[]"), port, timeout=kwargs.get("timeout"))


__all__ = [
    "make_device",
    "Device",
    "LoopbackDevice",
    "SerialDevice",
    "SocketDevice",
    "usbtmcDevice",
]
