"""Open-road follow time for an MQB with openpilot longitudinal.

The planner reaches the full follow gap while it is still closing, so an overtake starts far back,
and it brakes to rebuild that gap at once when a car merges in. Here the gap starts shorter and
returns to the selected one over about a minute. It only ever shortens a safe situation:
a braking or much slower lead gets the full gap back immediately, plus a margin while it brakes.
"""
from dataclasses import dataclass
import math

import numpy as np
from opendbc.car.volkswagen.long_aol import qualified

MAX_FRAME_GAP_NS = 150_000_000
STOP_DISTANCE = 6.  # same standing distance and comfort brake as the planner's gap
COMFORT_BRAKE = 2.5
NEAR_FOLLOW = 1.
MAX_SHORTENING = .25
MERGE_FLOOR = .8
GROW_PER_SECOND = 1 / 240
RESTORE_PER_SECOND = 4.
SPEED_BP = [16., 19.]
CLOSING_HOLD = .4
CLOSING_BP = [4., 7.]
# The camera often reports little deceleration for a lead that is braking, so also watch its speed fall.
LEAD_DECEL_BP = [.5, 1.5]
SPEED_DROP_BP = [.6, 1.8]
SPEED_DROP_LEAK = .5
BRAKING_EXTRA = .8  # pays back a shortened gap, so hard braking ends no closer than from the selected one
NEW_LEAD_STEP = 5.


@dataclass(frozen=True)
class EasedLead:
  distance: float
  speed: float
  acceleration: float


@dataclass(frozen=True)
class GapSample:
  stamp: int
  speed: float
  leads: tuple[EasedLead, ...]
  blocked: bool


def owner_for(cp):
  return GapEasing() if qualified(cp, marked_only=True) else None


class GapEasing:
  def __init__(self):
    self.reset()

  def reset(self) -> None:
    self.follow: float | None = None
    self.nearest: float | None = None
    self.peak_speed = 0.
    self.shortened = 0.
    self.stamp = 0

  def step(self, sample: GapSample, base: float) -> float | None:
    """Follow time for this model frame, or None for the selected one."""
    values = (sample.speed, base, *(value for lead in sample.leads for value in (lead.distance, lead.speed, lead.acceleration)))
    if sample.blocked or not all(math.isfinite(value) for value in values) or sample.speed < SPEED_BP[0]:
      self.reset()
      return None
    dt = (sample.stamp - self.stamp) * 1e-9
    if self.follow is not None and not 0 < sample.stamp - self.stamp <= MAX_FRAME_GAP_NS:
      self.reset()
    self.stamp = sample.stamp
    v = sample.speed
    near = max(NEAR_FOLLOW, base - MAX_SHORTENING)
    if near >= base:
      self.reset()
      return None
    if not sample.leads:
      self.follow, self.nearest = near, None
      return None
    nearest = min(lead.distance for lead in sample.leads)
    closing = max(v - lead.speed for lead in sample.leads)
    room = min((lead.distance - STOP_DISTANCE - (v ** 2 - lead.speed ** 2) / (2 * COMFORT_BRAKE)) / v for lead in sample.leads)
    follow = near if self.follow is None else self.follow
    nearest_speed = min(sample.leads, key=lambda lead: lead.distance).speed
    new_lead = self.nearest is None or abs(self.nearest - nearest) > NEW_LEAD_STEP
    if new_lead:
      self.peak_speed = nearest_speed
    self.peak_speed = max(nearest_speed, self.peak_speed - SPEED_DROP_LEAK * dt)
    if self.nearest is None or self.nearest - nearest > NEW_LEAD_STEP:
      # A car that appears inside the gap sets where the gap starts, not something to brake for.
      follow = min(follow, max(MERGE_FLOOR, room))
    elif nearest - self.nearest > NEW_LEAD_STEP:
      follow = min(follow, near)
    self.nearest = nearest
    braking = max(float(np.interp(-min(lead.acceleration for lead in sample.leads), LEAD_DECEL_BP, [0., 1.])),
                  float(np.interp(self.peak_speed - nearest_speed, SPEED_DROP_BP, [0., 1.])))
    if braking == 0. or new_lead:
      # How much of the selected gap was missing before the lead braked.
      self.shortened = float(np.interp((nearest - STOP_DISTANCE) / v, [near, base], [1., 0.]))
    wanted = near + braking * (base + BRAKING_EXTRA * self.shortened - near)
    if braking > 0.:
      follow = max(follow, min(wanted, follow + RESTORE_PER_SECOND * dt))
    elif follow > base:
      follow = max(base, follow - RESTORE_PER_SECOND * dt)
    elif closing <= CLOSING_HOLD:
      follow = min(base, follow + GROW_PER_SECOND * dt)
    self.follow = follow
    if follow >= base:
      return follow if follow > base else None
    # Full gap for a much slower car, and a smooth hand-over from town speed.
    share = min(float(np.interp(v, SPEED_BP, [0., 1.])), float(np.interp(closing, CLOSING_BP, [1., 0.])))
    follow = base - share * (base - follow)
    return follow if follow < base else None
