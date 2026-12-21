#!/usr/bin/env python
from .util import Device
from .loopback import LoopbackDevice
from .serial import SerialDevice
from .socket import SocketDevice
from .usbtmc import usbtmcDevice


def make_device(dev, **kwargs):
    if isinstance(dev, Device):
        return dev

    if "/dev/usbtmc" in dev:
        return usbtmcDevice(dev, timeout=kwargs.get("timeout"))

    if "/dev/" in dev:
        return SerialDevice(
            dev,
            baudrate=kwargs.get("baudrate"),
            timeout=kwargs.get("timeout"),
            dsrdtr=kwargs.get("dsrdtr", False),
        )

    if "." in dev:
        return SocketDevice(dev, kwargs.get("port"), timeout=kwargs.get("timeout"))

    raise ValueError("invalid device config")


__all__ = [
    "make_device",
    "Device",
    "LoopbackDevice",
    "SerialDevice",
    "SocketDevice",
    "usbtmcDevice",
]
