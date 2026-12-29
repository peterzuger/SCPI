# SCPI in Python

A lightweight Python library for controlling scientific instruments via **SCPI**
(Standard Commands for Programmable Instruments). This library provides an
interface to communicate with test and measurement equipment such as
multimeters, oscilloscopes, and power supplies over Serial (RS-232/USB) or
TCP/IP.

It relies solely on `pyserial` and standard libraries.

## Usage

### Basic Connection

The library supports a context manager for easy resource handling (automatic
connection/cleanup). You can pass either a device path (Serial or USB-TMC) or an
IP/hostname (TCP), optionally with the port (`"dmm-host:5025"`).

```python
from SCPI.keithley2000 import Keithley2000

# Connect to a Multimeter via Serial (e.g., USB-TTL)
with Keithley2000('/dev/ttyUSB0') as dmm:
    print(dmm.identification())  # Get manufacturer and model

    # Configure for DC Voltage measurement
    dmm.configure(dmm.Function.VoltageDC)

    # Read voltage
    voltage = dmm.read()
    print(f"Voltage: {voltage} V")
```

### Timeouts

By default reads on serial and network connections block until the instrument
answers, so a lost answer hangs the program. USB-TMC devices (`/dev/usbtmc*`)
always have a timeout, the kernel driver's 5 s unless you pass another one.
Pass `timeout` (in seconds) to raise a `TimeoutError` instead:

```python
dmm = Keithley2000('/dev/ttyUSB0', timeout=2.0)
```

A single reading can take several seconds (slow AC filter, 100 PLC), so the
multimeters' `read()` and `measure()` wait at least `READ_TIMEOUT` (20 s).
Pass `timeout` to the call for a different limit, e.g. for many readings:

```python
values = dmm.read(timeout=60.0)
```

After a timeout the instrument may still be busy or send its answer late, so
call `synchronize()` before the next command. It does whatever the instrument
needs to answer the next query correctly, e.g. a device clear for the 34401A
and the Keithley 2000 over RS-232.

### Raw Commands

Commands that are not implemented by a driver can be sent directly:

```python
dmm.scpi_write(":SYST:BEEP")
print(dmm.scpi_query(":SYST:ERR?"))
data = scope.scpi_query_binary(":WAV:DATA?")  # IEEE-488.2 binary block
```

## Supported Instruments

The `SCPI` directory contains specific implementations for the following hardware:

| Class                        | Device Type                  | File              |
|:-----------------------------|:-----------------------------|:------------------|
| `Keithley2000`               | Digital Multimeter           | `keithley2000.py` |
| `HP54600`, `HP54601`, etc.   | Oscilloscope                 | `hp54600.py`      |
| `MP711131`, `MP711128`, etc. | Programmable DC Supply       | `mp711100.py`     |
| `AFG2005`, `AFG2105`, etc.   | Arbitrary Waveform generator | `afg2000.py`      |
| `DP832`, `DP831`, `DP811`, etc. | Programmable DC Supply    | `dp800.py`        |
| `HP34401A`                   | Digital Multimeter (RS-232)  | `hp34401.py`      |
| `HP34410A`                   | Digital Multimeter (USB/LAN) | `hp34410.py`      |

## Adding a New Instrument

To add support for a new device, subclass the main `SCPI` class and implement
the necessary commands: send them with `self._write()` and read the answer with
the `device.read_*()` methods. Sending everything through `_write()` lets a
driver override it in one place, e.g. to pace commands for a slow instrument.

```python
from SCPI import SCPI

class MyNewInstrument(SCPI):
    BAUDRATE = 9600

    def __init__(self, device):
        super().__init__(device, baudrate=self.BAUDRATE)

    def get_temperature(self):
        """Query the temperature in °C."""
        self._write(b":TEMP?")
        return self.device.read_float()
```

Give public methods type hints and a docstring: they describe the command to
tools that inspect the drivers. List the names of inherited methods the
instrument doesn't support in `UNSUPPORTED`, so these tools can hide them.

## Testing

`LoopbackDevice` records written commands and returns canned responses, so
drivers can be tested without hardware:

```python
from SCPI.device import LoopbackDevice

dev = LoopbackDevice({"*IDN?": "ACME,1000,123,1.0"})
print(MyNewInstrument(dev).identification())
print(dev.written)  # ['*IDN?']
```

Run the tests with:

```sh
python -m unittest discover -s tests -p 'test_*.py'
```
