#!/usr/bin/env python
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Waveform:
    """A sampled waveform: `values[i]` was taken at `x_origin + i * x_increment`.

    Instruments that can capture waveforms return this from `read_waveform()`.
    """

    source: str
    x_increment: float
    x_origin: float
    values: list[float]
    x_unit: str = "s"
    y_unit: str = "V"
    # step between two adjacent raw values (resolution) if known
    y_increment: Optional[float] = None

    def times(self) -> list[float]:
        """Return the time (x value) of every sample."""
        return [self.x_origin + i * self.x_increment for i in range(len(self.values))]
