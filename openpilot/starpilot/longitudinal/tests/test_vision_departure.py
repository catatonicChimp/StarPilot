"""A stopped camera lead driving off releases an MQB Golf without the driver pressing the accelerator."""
from dataclasses import replace

import pytest

from openpilot.starpilot.longitudinal.vision_departure import Sample, VisionDeparture

TICK = 50_000_000


def sample(tick, **changes):
  # Stopped 5 m behind a car for one second, then it pulls away at 1 m/s².
  moving = max(0, tick - 20) * .05
  return replace(Sample(stamp=(tick + 1) * TICK, usable=True, probability=.99, distance=5. + moving ** 2 / 2,
                        lateral=.1, speed=moving, acceleration=1. if moving else 0., signal=False), **changes)


def run(ticks, change=None):
  policy = VisionDeparture()
  return [policy.step(change(tick, sample(tick)) if change is not None else sample(tick)) for tick in range(ticks)]


def test_departure_is_confirmed_within_a_second_of_the_lead_moving():
  result = run(50)
  assert not any(result[:21])
  first = result.index(True)
  assert .3 <= (first - 20) * .05 <= 1.
  assert all(result[first:])


def test_a_lead_that_never_stopped_or_never_opens_the_gap_is_not_a_departure():
  assert not any(run(60, lambda t, s: replace(s, speed=1.)))
  assert not any(run(60, lambda t, s: replace(s, distance=5.)))


def test_camera_speed_flicker_is_not_a_departure():
  assert not any(run(120, lambda t, s: replace(s, distance=5. + .1 * (t % 2), speed=.6 if t % 6 < 3 else 0., acceleration=.5)))


@pytest.mark.parametrize('change', [
  {'signal': True}, {'usable': False}, {'probability': .9}, {'lateral': 1.2}, {'acceleration': -.5},
])
def test_signals_pedals_and_uncertain_leads_withdraw_immediately(change):
  assert run(40)[-1]
  assert not run(40, lambda t, s: replace(s, **change) if t == 39 else s)[-1]


def test_a_signal_seen_during_the_stop_blocks_until_the_car_moves():
  assert not any(run(60, lambda t, s: replace(s, signal=t == 5)))


def test_lead_replacement_and_a_missing_frame_start_again():
  assert not run(36, lambda t, s: replace(s, distance=s.distance + 3.) if t >= 30 else s)[-1]
  assert not run(36, lambda t, s: replace(s, stamp=s.stamp + 5 * TICK) if t >= 30 else s)[-1]


def test_a_lead_steering_away_is_not_followed():
  assert not run(50, lambda t, s: replace(s, lateral=.1 + max(0, t - 20) * .06))[-1]


def test_departure_ends_once_the_lead_has_gone():
  result = run(120)
  assert any(result) and not result[-1]


NOW = 100_000_000_000
DRIVE = NOW - 10_000_000_000


def launch(tmp_path, *, case='go', faster=True, ticks=70):
  """Real stop runtime and planner behind a camera lead while the driving model still asks to stop."""
  from openpilot.common.params import Params
  from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
  from openpilot.starpilot.longitudinal.enhanced_stop_runtime import EnhancedStopRuntime
  from openpilot.starpilot.longitudinal.tests.test_conditional_handoff import Frame as NativeFrame
  from openpilot.starpilot.tests.test_mqb_stopped_lead import params as mqb

  params = Params(str(tmp_path))
  params.put_bool('ForceStops', case == 'enhanced', block=True)
  cp = mqb()
  cp.steerRatio, cp.wheelbase, cp.longitudinalActuatorDelay = 15.6, 2.64, .15
  cp.radarUnavailable = case != 'radar_car'
  if case == 'other_car':
    cp.brand = 'hyundai'
  planner, owner, output = LongitudinalPlanner(cp), EnhancedStopRuntime(params), []
  for tick in range(ticks):
    now = NOW + tick * TICK
    moving = max(0, tick - 20) * .05
    sm = NativeFrame()
    sm.logMonoTime = dict.fromkeys(sm, now - 5_000_000)
    sm.recv_time = dict.fromkeys(sm, (now - 5_000_000) / 1e9)
    car, model, lead = sm['carState'], sm['modelV2'], sm['radarState'].leadOne
    rolled = case == 'rolling' and tick >= 45
    car.vEgo = car.vEgoRaw = .1 if rolled else 0.
    car.standstill = not rolled
    car.leftBlinker = case == 'blinker'
    sm['selfdriveState'].experimentalMode = True
    model.timestampEof = now - 10_000_000
    model.action.shouldStop = case != 'model_go' or tick < 40
    model.action.desiredAcceleration = -.12 if model.action.shouldStop else .3
    # Rolling with an unusable forecast: nothing else may prove or veto the release.
    model.position.x = [15. * i / 32 for i in range(33)] if not rolled else []
    model.position.y = model.velocity.x = model.orientationRate.z = [0.] * 33
    lead.present, lead.radar, lead.radarTrackId = True, False, -1
    lead.vLead = lead.vLeadK = lead.vRel = moving
    lead.dRel, lead.aLeadK = 5. + moving ** 2 / 2, 1. if moving else 0.
    lead.yRel, lead.modelProb = 0., .99
    sm['radarState'].leadTwo.present = False
    model.leadsV3 = [{'prob': .99, 'x': [lead.dRel + 1.52], 'y': [0.], 'v': [moving]}]
    if case == 'light' and tick == 5:
      owner.light.committed = True

    def stop(follow, sm=sm, now=now):
      return owner.sample(sm, cp, now_ns=now, now_boot_ns=now, drive_id=DRIVE, follow_seconds=follow,
                          traffic_mode=False, takeoff_enabled=faster)

    planner.update(sm, now_ns=now, force_stop_provider=stop, faster_lead_takeoff=faster, takeoff_drive_id=DRIVE)
    output.append((planner.output_a_target, planner.output_should_stop))
  return output


def test_planner_releases_behind_a_departing_camera_lead_while_the_model_still_says_stop(tmp_path):
  output = launch(tmp_path, ticks=45)
  assert all(stop and target <= 0. for target, stop in output[:21])
  first = next(i for i, (_, stop) in enumerate(output) if not stop)
  assert (first - 20) * .05 <= 1.
  # A gentle roll only: full launch acceleration waits for the driving model to agree.
  assert all(.1 <= target <= .6 and not stop for target, stop in output[first:])


def test_launch_uses_normal_acceleration_once_the_model_agrees(tmp_path):
  assert launch(tmp_path, case='model_go', ticks=45)[-1][0] > .6


def test_release_survives_the_first_moments_of_rolling(tmp_path):
  assert not any(stop for _, stop in launch(tmp_path, case='rolling', ticks=52)[45:])


@pytest.mark.parametrize('case', ['light', 'blinker', 'enhanced', 'radar_car', 'other_car'])
def test_lights_turns_enhanced_stops_and_other_cars_keep_the_hold(tmp_path, case):
  assert all(stop for _, stop in launch(tmp_path, case=case, ticks=60))


def test_toggle_off_keeps_the_hold(tmp_path):
  assert all(stop for _, stop in launch(tmp_path, faster=False, ticks=60))
