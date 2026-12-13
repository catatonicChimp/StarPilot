#!/usr/bin/env python3
"""Render what the VW MQB cluster would show for a given openpilot state trace.

A standalone "little UI" to eyeball how the cluster reacts to the salvaged features
(HCCA lane style, cluster lane lines, lead icon, SLC target, set-speed marker, FCW),
without a car. It replays a JSON trace of per-frame state and draws an ASCII dashboard.

The mapping mirrors the in-tree code (opendbc_repo/opendbc/car/volkswagen/mqbcan.py +
carcontroller.py), so it is the same logic the car runs — just re-expressed here with no
opendbc/cereal dependency so it can run anywhere with numpy.

Input: a JSON list of frames, each with the fields openpilot publishes (see SAMPLE_TRACE).
Run:  python3 tools/vw_cluster_replay.py [trace.json] [--fps 10]
"""
import argparse
import json
import sys
import time

import numpy as np

# ---------------------------------------------------------------------------
# Mapping (mirrors mqbcan.py / carcontroller.py)
# ---------------------------------------------------------------------------

# Lead icon: 15 notches on the stock radar's scale (34..972), modelled on a 2016 Golf Mk7.
LEAD_ICON_NOTCHES = [34 + 67 * i for i in range(15)]
LEAD_ICON_NOTCH_HYSTERESIS = 0.75
LEAD_ICON_GLIDE_TC = 0.4
LEAD_ICON_SMOOTHING_TC = 1.0


def lead_icon_position(lead_distance, v_ego):
  position = 690 * np.log(max(lead_distance, 0.1) / (4.16 + 0.90 * v_ego)) + 118
  position = max(position, np.interp(v_ego, [0., 15.], [101., 34.]))
  return float(np.clip(position, LEAD_ICON_NOTCHES[0], LEAD_ICON_NOTCHES[-1]))


class LeadIcon:
  def __init__(self, dt):
    self.glide = 1. - np.exp(-dt / LEAD_ICON_GLIDE_TC)
    self.smoothing = 1. - np.exp(-dt / LEAD_ICON_SMOOTHING_TC)
    self.notch = None
    self.target = 0.
    self.position = 0.

  def update(self, lead_distance, v_ego):
    if lead_distance <= 0:
      self.notch = None
      return 0
    target = lead_icon_position(lead_distance, v_ego)
    self.target = target if self.notch is None else self.target + self.smoothing * (target - self.target)
    notch_step = LEAD_ICON_NOTCHES[1] - LEAD_ICON_NOTCHES[0]
    if self.notch is None or abs(self.target - LEAD_ICON_NOTCHES[self.notch]) > LEAD_ICON_NOTCH_HYSTERESIS * notch_step:
      new_notch = int(np.argmin([abs(self.target - n) for n in LEAD_ICON_NOTCHES]))
      if self.notch is None:
        self.position = LEAD_ICON_NOTCHES[new_notch]
      self.notch = new_notch
    self.position += self.glide * (LEAD_ICON_NOTCHES[self.notch] - self.position)
    if abs(LEAD_ICON_NOTCHES[self.notch] - self.position) < 1.:
      self.position = LEAD_ICON_NOTCHES[self.notch]
    return int(round(self.position))


def lane_lines(left_visible, right_visible, left_depart, right_depart, lat_active, hcca):
  """Return (left, right) display state. States: 'off', 'on', 'warn', 'hcca'.

  Plain LKAS codes: LDW_Lernmodus = 3 if depart else 1 + visible  ->  off=1, on=2, warn=3.
  HCCA style (lat_active, both visible, at most one departing): combined 4-bit values 1..3.
  """
  if hcca and lat_active and left_visible and right_visible and not (left_depart and right_depart):
    hcca_val = 3 if left_depart else 2 if right_depart else 1
    return ('hcca' if hcca_val in (1, 2) else 'hcca-warn', 'hcca-warn' if hcca_val == 2 else ('hcca' if hcca_val in (1, 3) else 'hcca'))
  def s(visible, depart):
    return 'warn' if depart else ('on' if visible else 'off')
  return s(left_visible, left_depart), s(right_visible, right_depart)


# ---------------------------------------------------------------------------
# ASCII renderer
# ---------------------------------------------------------------------------

def render(frame, lead, lat_active, hcca):
  l, r = lane_lines(frame['leftLaneVisible'], frame['rightLaneVisible'],
                    frame['leftLaneDepart'], frame['rightLaneDepart'], lat_active, hcca)
  icon = lead.update(frame['leadDistance'], frame['vEgo'])
  notch_idx = int(np.argmin([abs(icon - n) for n in LEAD_ICON_NOTCHES])) if icon > 0 else None
  fcw = frame.get('fcw', False)

  lane_left = {'off': '   ', 'on': '═══', 'warn': '╪╪╪', 'hcca': '╔══', 'hcca-warn': '╔╪╪'}[l]
  lane_right = {'off': '   ', 'on': '═══', 'warn': '╪╪╪', 'hcca': '══╗', 'hcca-warn': '╪╪╗'}[r]

  lead_str = f"● notch {notch_idx + 1}/15 ({icon})" if notch_idx is not None else "○ no lead"
  set_str = f"{frame['setSpeed'] * 3.6:.0f} km/h"
  fcw_str = "  ⚠⚠ BRAKE! ⚠⚠" if fcw else ""

  return f"""┌────────────────────────── VW MQB cluster ──────────────────────────┐
│  t={frame.get('t', 0):6.2f}s  vEgo={frame['vEgo'] * 3.6:5.1f} km/h  lat={'Y' if lat_active else 'N'}  hcca={'Y' if hcca else 'N'}
│                                                                     │
│       {lane_left}             {lane_right}          lane style: {l} / {r}
│           ┌─────┐                                                │
│           │  ▲  │   lead: {lead_str:<22}          │
│           └─────┘                                                │
│                                                                     │
│   SET: {set_str:<12}  {fcw_str}                       │
└─────────────────────────────────────────────────────────────────────┘"""


# ---------------------------------------------------------------------------
# Sample trace + CLI
# ---------------------------------------------------------------------------

SAMPLE_TRACE = [
  {"t": 0.0, "vEgo": 0.0, "leftLaneVisible": True, "rightLaneVisible": True, "leftLaneDepart": False,
   "rightLaneDepart": False, "leadVisible": False, "leadDistance": 0.0, "setSpeed": 27.8, "fcw": False},
  {"t": 1.0, "vEgo": 8.0, "leftLaneVisible": True, "rightLaneVisible": True, "leftLaneDepart": False,
   "rightLaneDepart": False, "leadVisible": True, "leadDistance": 30.0, "setSpeed": 27.8, "fcw": False},
  {"t": 2.0, "vEgo": 15.0, "leftLaneVisible": True, "rightLaneVisible": True, "leftLaneDepart": False,
   "rightLaneDepart": False, "leadVisible": True, "leadDistance": 20.0, "setSpeed": 27.8, "fcw": False},
  {"t": 3.0, "vEgo": 20.0, "leftLaneVisible": True, "rightLaneVisible": True, "leftLaneDepart": False,
   "rightLaneDepart": True, "leadVisible": True, "leadDistance": 12.0, "setSpeed": 27.8, "fcw": False},
  {"t": 4.0, "vEgo": 22.0, "leftLaneVisible": True, "rightLaneVisible": True, "leftLaneDepart": False,
   "rightLaneDepart": False, "leadVisible": True, "leadDistance": 8.0, "setSpeed": 27.8, "fcw": True},
  {"t": 5.0, "vEgo": 25.0, "leftLaneVisible": True, "rightLaneVisible": True, "leftLaneDepart": False,
   "rightLaneDepart": False, "leadVisible": True, "leadDistance": 15.0, "setSpeed": 27.8, "fcw": False},
]


def main():
  ap = argparse.ArgumentParser()
  ap.add_argument('trace', nargs='?', help='JSON trace file; default runs the built-in sample')
  ap.add_argument('--fps', type=float, default=10.0, help='replay rate')
  ap.add_argument('--hcca', action='store_true', default=True, help='enable HCCA lane style')
  ap.add_argument('--lat-active', action='store_true', default=True)
  args = ap.parse_args()

  if args.trace:
    try:
      with open(args.trace) as f:
        trace = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
      sys.exit(f"error reading trace {args.trace!r}: {e}")
  else:
    trace = SAMPLE_TRACE

  lead = LeadIcon(dt=1.0 / args.fps)
  for frame in trace:
    print(render(frame, lead, lat_active=args.lat_active, hcca=args.hcca))
    if args.trace:
      time.sleep(1.0 / args.fps)
      sys.stdout.write('\033[7A\033[J')


if __name__ == '__main__':
  main()
