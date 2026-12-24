"""Closer approach and a gradually rebuilt gap at open-road speed on an MQB."""
from dataclasses import replace

import pytest

from openpilot.starpilot.longitudinal.gap_easing import EasedLead, GapEasing, GapSample, owner_for

BASE = 1.24
TICK = 50_000_000
V = 110 / 3.6


def sample(tick, *, leads, speed=V, **changes):
  return replace(GapSample((tick + 1) * TICK, speed, tuple(leads), False), **changes)


def drive(seconds, make, policy=None, start=0):
  policy = policy or GapEasing()
  for tick in range(start, start + int(seconds * 20)):
    result = policy.step(make(tick), BASE)
  return policy, result


def test_closing_on_a_slower_car_keeps_the_shorter_gap():
  _, follow = drive(20, lambda t: sample(t, leads=[EasedLead(90. - .05 * t * 2, V - 2., 0.)]))
  assert follow == pytest.approx(1., abs=.02)


def test_gap_returns_to_normal_over_about_a_minute_once_speeds_match():
  def matched(tick):
    return sample(tick, leads=[EasedLead(36., V, 0.)])

  policy, early = drive(5, matched)
  assert early is not None and early < 1.05
  policy, middle = drive(25, matched, policy, 100)
  assert 1.05 < middle < 1.2
  assert drive(50, matched, policy, 600)[1] is None


def test_a_car_merging_close_starts_from_the_gap_it_left():
  policy, _ = drive(90, lambda t: sample(t, leads=[EasedLead(45., V, 0.)]))
  follow = policy.step(sample(1800, leads=[EasedLead(32., V, 0.)]), BASE)
  # 32 m is 6 m standing distance plus .85 s: nothing to brake for.
  assert follow == pytest.approx(.85, abs=.03)


def test_a_dangerously_close_merge_keeps_a_floor():
  assert GapEasing().step(sample(0, leads=[EasedLead(12., V, 0.)]), BASE) == pytest.approx(.8, abs=.001)


def test_a_much_slower_car_gets_the_full_gap():
  assert drive(3, lambda t: sample(t, leads=[EasedLead(90., V - 9., 0.)]))[1] is None


def test_a_braking_lead_restores_more_than_the_full_gap_quickly():
  policy, follow = drive(3, lambda t: sample(t, leads=[EasedLead(36., V - 1., 0.)]))
  assert follow < 1.05
  _, follow = drive(.5, lambda t: sample(t, leads=[EasedLead(35., V - 1.5, -2.)]), policy, 60)
  assert follow is None or follow >= BASE


def test_the_second_lead_counts_too():
  policy, follow = drive(3, lambda t: sample(t, leads=[EasedLead(36., V - 1., 0.), EasedLead(60., V - 1., 0.)]))
  assert follow < 1.05
  _, follow = drive(.5, lambda t: sample(t, leads=[EasedLead(35., V - 1., 0.), EasedLead(58., V - 3., -2.)]), policy, 60)
  assert follow is None or follow >= BASE


def test_town_speed_keeps_the_normal_gap():
  v = 50 / 3.6
  assert drive(5, lambda t: sample(t, speed=v, leads=[EasedLead(30., v - 1., 0.)]))[1] is None


def test_blocked_or_stale_input_restores_the_normal_gap():
  policy, follow = drive(3, lambda t: sample(t, leads=[EasedLead(36., V - 1., 0.)]))
  assert follow is not None
  assert policy.step(sample(60, leads=[EasedLead(36., V - 1., 0.)], blocked=True), BASE) is None
  assert policy.step(sample(61, leads=[EasedLead(float('nan'), V, 0.)]), BASE) is None


def test_never_longer_than_a_short_selected_gap():
  assert GapEasing().step(sample(0, leads=[EasedLead(30., V, 0.)]), .75) is None


def test_only_the_admitted_mqb_uses_it():
  from openpilot.starpilot.tests.test_mqb_stopped_lead import params
  cp = params()
  assert owner_for(cp) is not None
  cp.brand = 'hyundai'
  assert owner_for(cp) is None


@pytest.mark.parametrize('case,expected', [('mqb', 1.), ('other_car', BASE), ('gas', BASE), ('lead_brakes', BASE + .8)])
def test_planner_uses_the_eased_gap_for_this_car_only(case, expected):
  from unittest.mock import patch
  from openpilot.selfdrive.controls.lib import longitudinal_planner as module
  from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import long_mpc
  from openpilot.starpilot.longitudinal.tests.test_conditional_handoff import Frame
  from openpilot.starpilot.tests.test_mqb_stopped_lead import params

  cp = params()
  cp.steerRatio, cp.wheelbase, cp.longitudinalActuatorDelay = 15.6, 2.64, .15
  if case == 'other_car':
    cp.brand = 'hyundai'
  now, drive_id = 100_000_000_000, 90_000_000_000
  with patch.object(module, 'get_T_FOLLOW', return_value=BASE), patch.object(long_mpc, 'get_T_FOLLOW', return_value=BASE):
    planner = module.LongitudinalPlanner(cp, init_v=V)
    for tick in range(40):
      stamp = now + tick * TICK
      sm = Frame()
      sm.logMonoTime = dict.fromkeys(sm, stamp - 5_000_000)
      sm.recv_time = dict.fromkeys(sm, (stamp - 5_000_000) / 1e9)
      car, lead = sm['carState'], sm['radarState'].leadOne
      car.vEgo = car.vEgoRaw = V
      car.vCruise = 110.
      car.gasPressed = case == 'gas'
      lead.present, lead.radar, lead.radarTrackId, lead.modelProb = True, False, -1, .99
      lead.dRel, lead.vLead, lead.vLeadK = 36. if case == 'lead_brakes' else 60., V - 1., V - 1.
      lead.aLeadK = -2. if case == 'lead_brakes' and tick > 20 else 0.
      sm['radarState'].leadTwo.present = False
      planner.update(sm, now_ns=stamp, drive_id=drive_id)
  assert float(planner.mpc.params[0, 4]) == pytest.approx(expected, abs=.02)


def test_falling_lead_speed_counts_as_braking_when_the_camera_reports_none():
  policy, follow = drive(3, lambda t: sample(t, leads=[EasedLead(36., V - .5, 0.)]))
  assert follow < 1.05
  _, follow = drive(1.2, lambda t: sample(t, leads=[EasedLead(35., V - .5 - 1.5 * (t - 59) * .05, 0.)]), policy, 60)
  assert follow is None or follow >= BASE


def test_camera_speed_noise_is_not_braking():
  _, follow = drive(5, lambda t: sample(t, leads=[EasedLead(36., V + (.25 if t % 14 < 7 else -.25), 0.)]))
  assert follow is not None and follow < 1.1


def test_a_lead_merely_easing_off_does_not_open_an_emergency_gap():
  policy, _ = drive(3, lambda t: sample(t, leads=[EasedLead(36., V - .5, 0.)]))
  _, follow = drive(2, lambda t: sample(t, leads=[EasedLead(35., V - .5 - .8 * (t - 59) * .05, -.6)]), policy, 60)
  assert follow is not None and follow < BASE


def test_a_braking_lead_already_at_the_normal_distance_gets_no_extra_gap():
  policy, _ = drive(3, lambda t: sample(t, leads=[EasedLead(50., V - 1., 0.)]))
  for tick in range(60, 100):
    follow = policy.step(sample(tick, leads=[EasedLead(50. - (tick - 60) * .2, V - 1. - (tick - 60) * .1, -2.)]), BASE)
    assert follow is None or follow <= BASE
  assert follow is None
