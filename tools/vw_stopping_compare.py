#!/usr/bin/env python3
"""Compare openpilot-longitudinal vs factory-ACC stopping behaviour on VW MQB.

Two inputs, both plain CSV (one line per frame, comma-separated, header row):

  time,vEgo,accel,longControlState
  (time s, vEgo m/s, requested accel m/s^2, longControlState: 0=off 1=pid 2=stopping 3=starting)

The trace is produced by replaying a comma route (rlog) and emitting one row per
carControl frame — see EXTRACT below.

For each stop it computes the hand-over speed, the stopping distance openpilot would
request under the 5f1091255 logic (acc_stopping_distance), and the implied decel, so an
opLong route can be diffed against a factory-ACC (stock radar) route.

  python3 tools/vw_stopping_compare.py <trace.csv> [--tag opLong|factory]
"""
import argparse
import csv

import numpy as np

# Mirror of mqbcan.acc_stopping_distance (commit 5f1091255)
ACC_STOPPING_DISTANCE_MIN = 0.3
ACC_STOPPING_DISTANCE_MAX = 20.46
ACC_STOPPING_DECEL_MIN = 0.5
ACC_STOPPING_DECEL_MAX = 1.0


def acc_stopping_distance(v_ego, accel):
  decel = float(np.clip(-accel, ACC_STOPPING_DECEL_MIN, ACC_STOPPING_DECEL_MAX))
  return float(np.clip(v_ego ** 2 / (2 * decel), ACC_STOPPING_DISTANCE_MIN, ACC_STOPPING_DISTANCE_MAX))


def stops(trace):
  """Yield (handover_speed, stopping_distance, implied_decel, stop_time) per stop."""
  cur = None  # hand-over frame
  for row in trace:
    state = int(row['longControlState'])
    v = float(row['vEgo'])
    if state == 2 and cur is None:  # entering stopping
      cur = row
    elif state != 2 and cur is not None and v < 0.2:  # stopped after a stopping phase
      v0 = float(cur['vEgo'])
      dist = acc_stopping_distance(v0, float(cur['accel']))
      implied = v0 ** 2 / (2 * dist) if dist > 0 else 0.0
      yield v0, dist, implied, float(row['time']) - float(cur['time'])
      cur = None


def main():
  ap = argparse.ArgumentParser()
  ap.add_argument('trace', help='CSV trace: time,vEgo,accel,longControlState')
  ap.add_argument('--tag', default='opLong', help='label for this route')
  args = ap.parse_args()

  try:
    with open(args.trace) as f:
      trace = list(csv.DictReader(f))
  except (OSError, csv.Error) as e:
    raise SystemExit(f"error reading trace {args.trace!r}: {e}") from e

  ss = list(stops(trace))
  if not ss:
    print("no stops found")
    return

  hs = np.array([s[0] for s in ss])
  dist = np.array([s[1] for s in ss])
  decel = np.array([s[2] for s in ss])
  dur = np.array([s[3] for s in ss])

  print(f"{args.tag}: {len(ss)} stops")
  print(f"  handover speed (km/h): min {hs.min() * 3.6:.1f}  med {np.median(hs) * 3.6:.1f}  max {hs.max() * 3.6:.1f}")
  print(f"  requested stop dist (m): min {dist.min():.2f}  med {np.median(dist):.2f}  max {dist.max():.2f}")
  print(f"  implied decel (m/s^2):  min {decel.min():.2f}  med {np.median(decel):.2f}  max {decel.max():.2f}")
  print(f"  stop duration (s):      min {dur.min():.2f}  med {np.median(dur):.2f}  max {dur.max():.2f}")
  print()
  print("  #  v0(km/h)  dist(m)  decel(m/s^2)  dur(s)")
  for i, (v0, d, a, t) in enumerate(ss, 1):
    print(f"  {i:2d}  {v0 * 3.6:7.2f}  {d:6.2f}  {a:11.2f}  {t:6.2f}")


if __name__ == '__main__':
  main()
