"""VW set-speed rule: on a VW MQB with StarPilot longitudinal control, SLC writes SET instead of capping beneath it.

This is the Tesla set-speed rule (test_tesla_set_speed.py) behind its own switch, VolkswagenSlcSetSpeed. The comma
already owns SET on this car, so nothing is mirrored to the car and the car's own reported set speed (0 here) is never
read back into SET. With the switch off, on any other VW and on every other car, SLC keeps the cap beneath SET as before.

The runtime tests imported from the Tesla file run again here against the VW car (the `drive` fixture below).
"""
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from opendbc.car.structs import car
from opendbc.car.volkswagen.interface import CarInterface as VolkswagenInterface
from opendbc.car.volkswagen.values import CAR as VW, VolkswagenFlags
from openpilot.cereal import messaging
from openpilot.selfdrive.car import card
from openpilot.selfdrive.car.cruise import VCruiseHelper
from openpilot.starpilot.speed_limits import planner_host, set_speed_rule, tesla_set_speed_card
from openpilot.starpilot.speed_limits.planner_host import SavedSlcLifecycle
from openpilot.starpilot.speed_limits.runtime import Runtime
from openpilot.starpilot.speed_limits.runtime_settings import PEDAL_OVERRIDE_CHOICES, PedalOverride, parse as saved_settings
from openpilot.starpilot.speed_limits.tests import test_engagement as engagement
from openpilot.starpilot.speed_limits.tests import test_runtime_replay as replay_fixture
from openpilot.starpilot.speed_limits.tests.test_runtime_replay import ReplaySM
from openpilot.starpilot.speed_limits.tests.test_tesla_set_speed import (  # noqa: F401  (re-run against the VW car)
  AUTOMATIC, START, command_receipt, dashboard_observation, parse, receipt_event, rule_cp, scene, tick,
  test_a_higher_limit_still_below_the_held_set_speed_leaves_it_alone,
  test_a_new_lower_limit_is_adopted_over_a_held_set_speed_in_either_direction,
  test_accelerator_never_makes_an_override_or_changes_set_speed,
  test_automatic_adoption_writes_set_speed_up_or_down_after_three_seconds,
  test_confirmation_outcomes_preserve_set_speed_until_acceptance,
  test_explicit_adopt_puts_a_changed_set_speed_back_to_the_limit_plus_offset,
  test_failed_adoption_retries_with_current_evidence_and_stops_after_application,
  test_manual_override_compares_against_the_applied_rounded_set_speed,
  test_matching_set_needs_neither_confirmation_nor_command,
  test_offset_edit_does_not_cancel_manual_override,
)

KEY = set_speed_rule.VW_PARAM


def vw_cp(*, long=True, flags=0):
  """A Golf Mk7 (MQB); long is StarPilot longitudinal control, which on VW also means software cruise."""
  cp = VolkswagenInterface.get_non_essential_params(VW.VOLKSWAGEN_GOLF_MK7)
  cp.dashcamOnly = False
  cp.openpilotLongitudinalControl = long
  cp.pcmCruise = not long
  cp.flags |= int(flags)
  return cp


@pytest.fixture
def drive():
  return scene(vw_cp())


class Saved:
  """Saved settings read the way card and the planner host read them."""
  def __init__(self, values):
    self.directory = __import__('tempfile').TemporaryDirectory()
    for name, value in values.items():
      if value is not None:
        Path(self.directory.name, name).write_bytes(value)

  def get_param_path(self, key=''):
    return str(Path(self.directory.name) / key)


# --- the gate ---

def test_only_a_vw_mqb_with_starpilot_longitudinal_is_selected_and_the_tesla_gate_is_unchanged():
  honda = replay_fixture.RuntimeReplayTests()
  honda.setUp()
  assert set_speed_rule.vw_selected(vw_cp()) and set_speed_rule.selected(vw_cp())
  for other in (vw_cp(long=False), vw_cp(flags=VolkswagenFlags.PQ), vw_cp(flags=VolkswagenFlags.MEB),
                vw_cp(flags=VolkswagenFlags.MLB), honda.cp, rule_cp()):
    assert not set_speed_rule.vw_selected(other)
  passive = vw_cp()
  passive.dashcamOnly = True
  assert not set_speed_rule.selected(passive)
  assert set_speed_rule.selected(rule_cp()) and not set_speed_rule.selected(rule_cp(admitted=False))
  assert not set_speed_rule.selected(honda.cp) and not set_speed_rule.selected(None)


@pytest.mark.parametrize('switch,safe_mode,expected', [
  (b'1', None, True), (b'1', b'0', True), (b'0', None, False), (None, None, False), (b'1', b'1', False), (b'yes', None, False)])
def test_the_vw_switch_is_its_own_and_safe_mode_turns_it_off(switch, safe_mode, expected):
  saved = Saved({KEY: switch, 'SafeMode': safe_mode})
  assert set_speed_rule.active(saved, vw_cp()) == expected
  assert not set_speed_rule.active(saved, rule_cp()), 'the VW switch means nothing on a Tesla'
  assert not set_speed_rule.active(saved, vw_cp(long=False))
  # The Tesla switch means nothing on a VW.
  assert not set_speed_rule.active(Saved({'TeslaSpeedSync': b'1'}), vw_cp())
  assert set_speed_rule.active(Saved({'TeslaSpeedSync': b'1'}), rule_cp())


@pytest.mark.parametrize('switch', [True, False])
def test_the_vw_rule_swaps_the_planner_cap_for_a_written_set_speed_only_with_the_switch(switch):
  sm, cp = scene(vw_cp())
  runtime = Runtime(parse(AUTOMATIC, switch=switch))
  first = tick(runtime, sm, cp, 0)
  assert runtime.set_speed_rule == switch
  assert (first.result.ceiling is None) == switch
  later = tick(runtime, sm, cp, 3)
  assert (later.command is not None) == switch and later.message.slcState.hasCeiling == (not switch)
  if switch:
    assert later.command.slcCruiseCommand.targetMps == pytest.approx(25.)


def test_the_switched_off_vw_publishes_what_it_did_before_the_rule_existed():
  def run(cp, settings):
    sm, cp = scene(cp)
    runtime = Runtime(settings, session_id='same-drive')
    outputs = [tick(runtime, sm, cp, 0)]
    sm['slcDashboardObservation'].speedMps = 20.
    outputs.append(tick(runtime, sm, cp, .1))
    assert all(output.command is None for output in outputs) and not runtime.set_speed_rule
    return [(output.message.to_bytes(), output.result.ceiling, output.result.status) for output in outputs]
  assert run(vw_cp(), parse(AUTOMATIC, switch=False)) == run(vw_cp(), saved_settings(AUTOMATIC))
  # A VW without StarPilot longitudinal never takes the rule, whatever the settings say.
  assert run(vw_cp(long=False), parse(AUTOMATIC)) == run(vw_cp(long=False), saved_settings(AUTOMATIC))


# --- card ---

def card_owner(sm, state, *, switch=True, cp=None):
  cp = cp or vw_cp()
  owner = card.Car.__new__(card.Car)
  owner.CP, owner.is_metric = cp, True
  vars(owner)['params'] = Saved({KEY: b'1' if switch else b'0'})
  owner.slc_replay = owner.slc_control_enabled = owner.slc_transport_available = True
  owner.slc_producer_session = 'card-producer'
  owner.slc_receipts = []
  owner.v_cruise_helper = VCruiseHelper(cp)
  owner.v_cruise_helper.v_cruise_kph = owner.v_cruise_helper.v_cruise_cluster_kph = float(sm['carState'].vCruise)
  with patch.object(tesla_set_speed_card.messaging, 'sub_sock', return_value=object()) as subscribe:
    owner.slc_set_speed = tesla_set_speed_card.attach(owner)
  assert subscribe.call_args_list == ([(('slcCruiseCommand',), {'conflate': False})] if set_speed_rule.selected(cp) else [])
  owner.sm = ReplaySM({'slcState': state}, int(state.frameMonoTime))
  return owner


def deliver(owner, commands, now, *, observation, long_active=True):
  queue = deque(commands)
  cs = car.CarState(canValid=True, cruiseState={'available': True})
  with patch.object(tesla_set_speed_card.messaging, 'recv_one_or_none', side_effect=lambda sock: queue.popleft() if queue else None):
    tesla_set_speed_card.apply_commands(owner, cs, observation, now, long_active=long_active)
  return owner.slc_receipts


def test_card_attach_reads_the_vw_switch_and_never_touches_the_tesla_flags(drive):
  sm, cp = drive
  state = tick(Runtime(parse(AUTOMATIC)), sm, cp, 0).message.slcState
  for switch in (True, False):
    owner = card_owner(sm, state, switch=switch)
    helper = owner.v_cruise_helper
    assert owner.slc_set_speed is not None
    assert helper.slc_set_speed == switch and tesla_set_speed_card.rule(owner) == switch
    assert not helper.tesla_set_speed, 'the car is not mirrored, so its reported set speed is never read back'
  stock = card_owner(sm, state, cp=vw_cp(long=False))
  assert stock.slc_set_speed is None and not stock.v_cruise_helper.slc_set_speed and not tesla_set_speed_card.rule(stock)


def test_card_writes_the_vw_command_into_set_and_its_receipt_completes_the_runtime(drive):
  sm, cp = drive
  runtime = Runtime(parse(AUTOMATIC), is_metric=True)
  tick(runtime, sm, cp, 0)
  output = tick(runtime, sm, cp, 3)
  now = START + 3_010_000_000
  owner = card_owner(sm, output.message.slcState)
  owner.sm.logMonoTime['slcState'] = START + 3_000_000_000
  receipts = deliver(owner, [output.command], now, observation=dashboard_observation(sm))
  assert owner.v_cruise_helper.v_cruise_kph == owner.v_cruise_helper.v_cruise_cluster_kph == 90.
  assert [(kind, round(previous * 3.6), round(written * 3.6)) for kind, _, previous, written, _ in receipts] == [
    ('commandApplied', 60, 90)]
  sm['carState'].vCruise = sm['carState'].vCruiseCluster = 90.
  done = tick(runtime, sm, cp, 3.05, cruise_event=receipt_event(owner, receipts[0]))
  assert done.message.slcState.commandStatus == 'applied' and done.command is None
  assert done.message.slcState.isLimitingMaxSet


def test_card_drops_vw_commands_while_the_switch_is_off_and_follows_it_on(drive):
  sm, cp = drive
  runtime = Runtime(parse(AUTOMATIC), is_metric=True)
  tick(runtime, sm, cp, 0)
  output = tick(runtime, sm, cp, 3)
  now = START + 3_010_000_000
  owner = card_owner(sm, output.message.slcState, switch=False)
  owner.sm.logMonoTime['slcState'] = START + 3_000_000_000
  assert deliver(owner, [output.command], now, observation=dashboard_observation(sm)) == []
  assert owner.v_cruise_helper.v_cruise_kph == 60. and not owner.slc_set_speed.commands
  Path(owner.params.get_param_path(KEY)).write_bytes(b'1')
  tesla_set_speed_card.refresh(owner)
  assert owner.v_cruise_helper.slc_set_speed and tesla_set_speed_card.rule(owner)
  receipts = deliver(owner, [output.command], now + 20_000_000, observation=dashboard_observation(sm))
  assert [kind for kind, *_ in receipts] == ['commandApplied'] and owner.v_cruise_helper.v_cruise_kph == 90.
  Path(owner.params.get_param_path(KEY)).write_bytes(b'0')
  tesla_set_speed_card.refresh(owner)
  assert not owner.v_cruise_helper.slc_set_speed and not tesla_set_speed_card.rule(owner)


def test_helper_keeps_its_own_set_speed_while_disengaged_although_the_vw_reports_none():
  """The VW reports a set speed of 0 under StarPilot longitudinal. Unlike the mirrored Tesla, that is never read back,
  so RES can still restore the previous SET."""
  helper = VCruiseHelper(vw_cp())
  helper.slc_set_speed = True
  helper.v_cruise_kph = helper.v_cruise_cluster_kph = 60.
  cs = car.CarState(cruiseState={'available': True, 'enabled': False, 'speed': 0.})
  helper.update_v_cruise(cs, False, True, slc_enabled=True)
  assert helper.slc_pcm and helper.v_cruise_kph == pytest.approx(60.)
  helper.update_v_cruise(cs, False, True, slc_enabled=False)
  assert not helper.slc_pcm, 'SLC off: nothing writes SET'


@pytest.mark.parametrize('switch', [True, False])
@pytest.mark.parametrize('resume', [False, True])
def test_engaging_starts_set_at_the_current_limit_only_with_the_vw_switch(switch, resume):
  runtime, sm, _ = engagement.drive(metric=True, limit=72., offset=5., confirmation=False)
  cp = vw_cp()
  sm.data['slcState'] = runtime.step(sm, cp, now_ns=START).message.slcState
  owner = engagement.owner(sm, cp, metric=True, resume=resume, match=False)  # Match Speed Limit on Engage is off
  owner.slc_set_speed = tesla_set_speed_card.Receiver(object())
  owner.v_cruise_helper.slc_set_speed = switch
  owner.v_cruise_helper.v_cruise_kph = owner.v_cruise_helper.v_cruise_kph_last = 60.
  engagement.engage(owner)
  assert owner.v_cruise_helper.slc_pcm == switch
  if switch:
    # RES too: the rule's SET is the current limit plus offset, as on the Tesla.
    assert owner.v_cruise_helper.v_cruise_kph == owner.v_cruise_helper.v_cruise_cluster_kph == 77.
    assert [receipt[0] for receipt in owner.slc_receipts] == ['engagementAdopt']
  else:
    assert not owner.slc_receipts
    if resume:
      assert owner.v_cruise_helper.v_cruise_kph == pytest.approx(60.)


def test_hold_the_speed_you_reached_works_on_the_vw():
  from openpilot.starpilot.speed_limits.tests.test_tesla_pedal_hold import NOW, car_state, planner_state
  helper = VCruiseHelper(vw_cp())
  helper.slc_set_speed = helper.slc_pcm = helper.tesla_pedal_hold = True
  helper.v_cruise_kph = helper.v_cruise_cluster_kph = 60.
  owner = SimpleNamespace(slc_set_speed=tesla_set_speed_card.Receiver(None), v_cruise_helper=helper, is_metric=True,
                          slc_receipts=[], sm=planner_state(60.))
  for speed in (62., 71., 68.):
    assert not tesla_set_speed_card.pedal_hold(owner, car_state(speed, gas=True), NOW)
  assert tesla_set_speed_card.pedal_hold(owner, car_state(68.), NOW)
  assert helper.v_cruise_kph == 71. and [receipt[0] for receipt in owner.slc_receipts] == ['driverChange']


def test_refresh_reads_the_accelerator_override_choice_for_the_vw(drive):
  sm, cp = drive
  owner = card_owner(sm, tick(Runtime(parse(AUTOMATIC)), sm, cp, 0).message.slcState)
  assert not owner.v_cruise_helper.tesla_pedal_hold
  Path(owner.params.get_param_path('SLCOverrideMode')).write_bytes(str(int(PedalOverride.SPEED_REACHED)).encode())
  tesla_set_speed_card.refresh(owner)
  assert owner.v_cruise_helper.tesla_pedal_hold
  assert PEDAL_OVERRIDE_CHOICES[PedalOverride.SPEED_REACHED]


# --- planner host ---

def saved_params(tmp_path, *, switch, safe_mode=False):
  from openpilot.common.params import Params
  params = Params(str(tmp_path))
  for name, value in {'SpeedLimitController': True, 'IsMetric': True, 'SafeMode': safe_mode}.items():
    params.put_bool(name, value, block=True)
  params.put('SLCPriority1', 'Dashboard', block=True)
  Path(params.get_param_path(KEY)).write_bytes(b'1' if switch else b'0')
  return params


def lifecycle(params, cp):
  with patch.object(planner_host.messaging, 'pub_sock', return_value=Mock()) as publisher:
    host = SavedSlcLifecycle(params, cp, {'SLC_REPLAY_RUNTIME': '1'})
  return host, publisher


@pytest.mark.parametrize('switch,safe_mode', [(True, False), (False, False), (True, True)])
def test_the_planner_host_follows_the_vw_switch(tmp_path, switch, safe_mode):
  params = saved_params(tmp_path, switch=switch, safe_mode=safe_mode)
  host, publisher = lifecycle(params, vw_cp())
  publisher.assert_called_once_with('slcCruiseCommand')
  runtime, changed = host.refresh(START)
  assert changed and runtime.settings.set_speed_rule == (switch and not safe_mode)
  sm, cp = scene(vw_cp())
  tick(runtime, sm, cp, 0)
  assert runtime.set_speed_rule == (switch and not safe_mode)


def test_a_vw_without_starpilot_longitudinal_gets_no_command_publisher(tmp_path):
  params = saved_params(tmp_path, switch=True)
  host, publisher = lifecycle(params, vw_cp(long=False))
  assert host.command_sock is None and not publisher.called
  runtime, _ = host.refresh(START)
  assert not runtime.settings.set_speed_rule


def test_the_planner_host_sends_the_vw_command_card_writes(drive, tmp_path):
  sm, cp = drive
  host, _ = lifecycle(saved_params(tmp_path, switch=True), cp)
  host.runtime = runtime = Runtime(parse(AUTOMATIC))
  actions, cruise = deque(), deque()

  def host_tick(seconds):
    now = START + round(seconds * 1e9)
    sm.advance(now)
    sm['slcDashboardObservation'].validUntilMonoTime = now + 1_000_000_000
    return host.step(sm, now, actions, cruise, drive_changed=False)

  host_tick(0)
  host_tick(3)
  sent = messaging.log_from_bytes(host.command_sock.send.call_args.args[0])
  assert sent.which() == 'slcCruiseCommand' and sent.slcCruiseCommand.targetMps == pytest.approx(25.)
  sm['carState'].vCruise = sm['carState'].vCruiseCluster = 90.
  cruise.append(command_receipt(runtime, sent.slcCruiseCommand, 3.05, 60., 90.))
  assert host_tick(3.05).message.slcState.commandStatus == 'applied'
