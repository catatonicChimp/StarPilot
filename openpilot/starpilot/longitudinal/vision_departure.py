"""Release a stopped camera lead's queue on an MQB with openpilot longitudinal.

The driving model keeps asking for a stop until our own car rolls, and at a standstill that short
forecast looks the same as a red light. A radar lead can overrule it; a camera lead needs more proof:
the same centered car was seen stopped, then its speed and its distance both show it driving away.
A light or sign recognised on the approach or during the stop always keeps the hold.
"""
from dataclasses import dataclass
import math

from opendbc.car.volkswagen.long_aol import qualified

MAX_FRAME_GAP_NS = 150_000_000
CONFIRM_NS = 300_000_000
STOPPED_SPEED = .2
STOPPED_NS = 500_000_000
MIN_STOPPED_DISTANCE = 2.
MAX_STOPPED_DISTANCE = 8.
MAX_DISTANCE = 12.
MAX_LATERAL = .75
MAX_LATERAL_SHIFT = .6
MAX_RANGE_STEP = .75
MIN_PROBABILITY = .95
MOVING_SPEED = .35
MIN_OPENING = .25
MIN_ACCELERATION = -.2


@dataclass(frozen=True)
class Sample:
  stamp: int
  usable: bool  # engaged at a standstill, no pedals, one fresh camera lead
  probability: float
  distance: float
  lateral: float
  speed: float
  acceleration: float
  signal: bool  # a light or sign, not merely a short forecast


def supported(cp) -> bool:
  return qualified(cp, marked_only=True) and bool(cp.radarUnavailable)


class VisionDeparture:
  def __init__(self):
    self.signal_seen = False
    self._forget()

  def reset(self) -> None:
    self.signal_seen = False
    self._forget()

  def _forget(self) -> None:
    self.last: Sample | None = None
    self.stopped_since: int | None = None
    self.anchor: tuple[float, float] | None = None
    self.moving_since: int | None = None

  def step(self, sample: Sample) -> bool:
    """One call per model frame at a standstill; reset() once the car moves or the driver takes over."""
    self.signal_seen |= sample.signal
    values = (sample.probability, sample.distance, sample.lateral, sample.speed, sample.acceleration)
    if (not sample.usable or self.signal_seen or not all(math.isfinite(value) for value in values) or
        not MIN_PROBABILITY <= sample.probability <= 1. or abs(sample.lateral) > MAX_LATERAL or
        not 0. < sample.distance <= MAX_DISTANCE):
      self._forget()
      return False
    if self.last is not None and (not 0 < sample.stamp - self.last.stamp <= MAX_FRAME_GAP_NS or
                                  abs(sample.distance - self.last.distance) > MAX_RANGE_STEP):
      self._forget()
    self.last = sample

    if abs(sample.speed) <= STOPPED_SPEED:
      self.moving_since = None
      if not MIN_STOPPED_DISTANCE <= sample.distance <= MAX_STOPPED_DISTANCE:
        self.stopped_since = None
        return False
      if self.stopped_since is None:
        self.stopped_since = sample.stamp
      if sample.stamp - self.stopped_since >= STOPPED_NS:
        # Follow the settling camera range so the opening is measured from where the lead really stood.
        self.anchor = (sample.distance, sample.lateral)
      return False
    self.stopped_since = None
    if (self.anchor is None or sample.speed < MOVING_SPEED or sample.acceleration < MIN_ACCELERATION or
        abs(sample.lateral - self.anchor[1]) > MAX_LATERAL_SHIFT):
      self.moving_since = None
      return False
    if self.moving_since is None:
      self.moving_since = sample.stamp
    return sample.stamp - self.moving_since >= CONFIRM_NS and sample.distance - self.anchor[0] >= MIN_OPENING
