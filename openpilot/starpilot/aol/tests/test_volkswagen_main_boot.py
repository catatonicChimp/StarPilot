"""Fresh stock MQB MAIN-on startup; Dom default follows MAIN without synthetic edge/SET."""
import pytest
from opendbc.car import structs, gen_empty_fingerprint
from opendbc.car.volkswagen.interface import CarInterface
from opendbc.car.volkswagen.values import CAR
from openpilot.starpilot.aol.intent import AolSettings
from openpilot.starpilot.car.volkswagen.aol import VolkswagenStockCardIntent
from opendbc.safety.tests import test_volkswagen_stock_aol as stock_tests


@pytest.mark.parametrize('enabled', (False, True))
@pytest.mark.parametrize('main_action', (0, 9))
def test_current_valid_boot_main_default_intent_requires_no_set_or_main_cycle(enabled, main_action):
  fp = gen_empty_fingerprint()
  fp[0][0xAD] = 8
  cp = CarInterface.get_params(CAR.VOLKSWAGEN_GOLF_MK7, fp, [], False, False, False)
  owner = VolkswagenStockCardIntent(cp, AolSettings(enabled, 5., 0, main_action, (0, 0, 0), (0, 0, 0)))
  state = structs.CarState(canValid=True, vEgo=20., gearShifter=structs.CarState.GearShifter.drive)
  state.cruiseState.available = True
  for tick in range(15):
    owner.update(state, now_ns=1_000_000_000 + tick * 10_000_000)
  assert owner.allowed_latch == (enabled and main_action == 0)
  assert not state.cruiseState.enabled


@pytest.mark.parametrize('word', (8, 24))
def test_current_fresh_native_main_boot_retains_only_lateral_and_fault_does_not_rearm(word):
  owner = stock_tests.TestVolkswagenStockAol()
  try:
    owner.configure(word)
    for _ in range(12):
      owner.feed()
    owner.safety.aol_set_host_request(3)
    assert not owner.safety.get_controls_allowed()
    assert owner.safety.aol_get_permission_mask() == 1
    owner.feed(permanent=True)
    assert owner.safety.aol_get_permission_mask() == 0
    for _ in range(12):
      owner.feed()
    assert owner.safety.aol_get_permission_mask() == 0
  finally:
    owner.tearDown()


@pytest.mark.parametrize('main_action', (0, 9))
def test_startup_transport_wait_is_consumed_once_and_permanent_fault_never_rearms_held_main(main_action):
  fp = gen_empty_fingerprint()
  fp[0][0xAD] = 8
  cp = CarInterface.get_params(CAR.VOLKSWAGEN_GOLF_MK7, fp, [], False, False, False)
  owner = VolkswagenStockCardIntent(cp, AolSettings(True, 5., 0, main_action, (0, 0, 0), (0, 0, 0)))
  state = structs.CarState(canValid=True, vEgo=20., gearShifter=structs.CarState.GearShifter.drive)
  state.cruiseState.available = True
  owner.update(state, now_ns=1_000_000_000, fault_active=True)
  assert not owner.allowed_latch
  owner.update(state, now_ns=1_010_000_000, fault_active=False)
  assert owner.allowed_latch == (main_action == 0)
  assert not owner.main_startup_pending
  state.steerFaultPermanent = True
  owner.update(state, now_ns=1_020_000_000, fault_active=True)
  assert not owner.allowed_latch
  state.steerFaultPermanent = False
  owner.update(state, now_ns=1_030_000_000, fault_active=False)
  assert not owner.allowed_latch  # A held MAIN cannot undo a later disarming fault.


@pytest.mark.parametrize('word', (9, 25))
def test_debug_op_long_cold_main_grants_no_longitudinal_axis_before_native_set(word):
  from opendbc.safety.tests import test_volkswagen_long_aol as long_tests
  owner, debug = long_tests.configure(word)
  try:
    for _ in range(12):
      owner.feed()
    owner.safety.aol_set_host_request(3)
    assert not owner.safety.get_controls_allowed()
    assert owner.safety.aol_get_permission_mask() == (1 if debug else 0)
    assert not owner.safety.safety_tx_hook(owner.packet('ACC_06', {'ACC_Sollbeschleunigung_02': 0.5}))
  finally:
    owner.tearDown()


@pytest.mark.parametrize('main_action', (0, 9))
def test_missing_initial_can_fields_cannot_consume_main_boot_request(main_action):
  fp = gen_empty_fingerprint()
  fp[0][0xAD] = 8
  cp = CarInterface.get_params(CAR.VOLKSWAGEN_GOLF_MK7, fp, [], False, False, False)
  owner = VolkswagenStockCardIntent(cp, AolSettings(True, 5., 0, main_action, (0, 0, 0), (0, 0, 0)))
  # Parser defaults before cruise/EPS arrive are not qualified physical OFF/fault observations.
  state = structs.CarState(canValid=False, steerFaultPermanent=True, accFaulted=True)
  owner.update(state, now_ns=1_000_000_000, fault_active=True)
  assert not owner.allowed_latch
  assert owner.main_startup_pending == (main_action == 0)
  state.canValid = True
  state.steerFaultPermanent = False
  state.accFaulted = False
  state.vEgo = 20.
  state.gearShifter = structs.CarState.GearShifter.drive
  state.cruiseState.available = True
  owner.update(state, now_ns=1_010_000_000, fault_active=False)
  assert owner.allowed_latch == (main_action == 0)
  assert not owner.main_startup_pending


@pytest.mark.parametrize('alpha', (False, True))
def test_mqb_parked_delayed_start_keeps_main_request_unconsumed(alpha):
  from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
  from openpilot.starpilot.aol.runtime import AxisDecision
  from openpilot.selfdrive.selfdrived.events import Events
  from types import SimpleNamespace
  from openpilot.selfdrive.selfdrived.state import StateMachine
  from unittest.mock import patch
  from openpilot.cereal import log
  fp = gen_empty_fingerprint()
  fp[1][0xFD] = 8
  cp = CarInterface.get_params(CAR.VOLKSWAGEN_GOLF_MK7, fp, [], alpha, False, False)
  # The regular factory owner marks CP before creating Card intent.
  from openpilot.starpilot.car.volkswagen.aol import policy_for
  policy = policy_for(cp)
  cp.safetyConfigs[-1].safetyParam |= policy.safety_param_addition
  cp.alternativeExperience |= policy.alternative_experience_addition
  owner = VolkswagenStockCardIntent(cp, AolSettings(True, 0., 0, 0, (0, 0, 0), (0, 0, 0)))
  cs = structs.CarState(canValid=True, standstill=True, gearShifter=structs.CarState.GearShifter.drive)
  cs.cruiseState.available = True
  owner.update(cs, now_ns=1_000_000_000, fault_active=False)
  assert not owner.allowed_latch, 'VW_PARKED_START_CONSUMED_MAIN_ARM'
  assert owner.main_startup_pending
  # A delayed host source expires normally; no accepted actuation exists to lose.
  sd = SelfdriveD.__new__(SelfdriveD)
  sd.CP = cp
  sd.aol_replay = sd.axis_transport_required = True
  sd.aol_car_state_log_ns = 1_000_000_000
  sd.conditional_car_state_valid = True
  sd.aol_axis_decision = AxisDecision()
  sd.aol_last_intent = SimpleNamespace(allowedLatch=owner.allowed_latch, carStateLogMonoTime=1_000_000_000)
  sd.aol_publication_retained_intent = None
  sd.aol_fault_reason = 'none'
  sd.aol_authority_lost = False
  sd.initialized = True
  sd.enabled = sd.active = False
  sd.events = Events()
  sd.state_machine = StateMachine()
  with patch('openpilot.selfdrive.selfdrived.selfdrived.REPLAY', False), patch.object(sd, 'retain_ordinary_source_state', return_value=False):
    sd._expire_axis_source(cs, 1_100_000_001)
  assert not sd.aol_authority_lost
  assert log.OnroadEvent.EventName.controlsMismatch not in sd.events.names
  cs.standstill = False
  cs.vEgo = cs.vEgoRaw = 1.
  owner.update(cs, now_ns=1_200_000_000, fault_active=False)
  # A speed crossing alone cannot start a manual Alpha Long request after a source gap.
  # The actual Card/Panda callers exercise arming after healthy feedback returns.
  assert owner.allowed_latch is not alpha
  assert owner.main_startup_pending is alpha


@pytest.mark.parametrize('word', (8, 24, 9, 25))
def test_parked_native_start_waits_for_current_main_and_movement(word):
  from opendbc.safety.tests import test_volkswagen_long_aol as long_tests
  owner, debug = long_tests.configure(word)
  owner.manual = word in (24, 25)
  try:
    owner.safety.set_aol_test_heartbeat(False)
    for _ in range(100):
      owner.feed(moving=False)
      owner.safety.aol_set_host_request(0)
      assert owner.safety.aol_get_permission_mask() == 0
    owner.safety.set_aol_test_heartbeat(True)
    for _ in range(12):
      owner.feed()
    assert not owner.safety.get_controls_allowed()
    assert owner.safety.aol_get_permission_mask() == (1 if word in (8, 24) or debug else 0)
  finally:
    owner.tearDown()


@pytest.mark.parametrize('alpha', (False, True))
def test_main_on_during_permanent_fault_does_not_queue_automatic_rearm(alpha):
  fp = gen_empty_fingerprint()
  fp[1][0xFD] = 8
  cp = CarInterface.get_params(CAR.VOLKSWAGEN_GOLF_MK7, fp, [], alpha, False, False)
  owner = VolkswagenStockCardIntent(cp, AolSettings(True, 0., 0, 0, (0, 0, 0), (0, 0, 0)))
  cs = structs.CarState(canValid=True, vEgo=20., gearShifter=structs.CarState.GearShifter.drive)
  owner.update(cs, now_ns=1_000_000_000, fault_active=False)
  cs.cruiseState.available = True
  cs.steerFaultPermanent = True
  owner.update(cs, now_ns=1_010_000_000, fault_active=True)
  assert not owner.allowed_latch and not owner.main_startup_pending
  cs.steerFaultPermanent = False
  owner.update(cs, now_ns=1_020_000_000, fault_active=False)
  assert not owner.allowed_latch


class StockWait:
  """One stock MQB arm with a current native denial and the factory cruise-off event."""

  def __init__(self, *, rearm):
    from openpilot.cereal import messaging
    from openpilot.starpilot.aol.transport_pause import TransportPauseFeedback
    from openpilot.starpilot.aol.wire import PandaSlot, SafetyState, encode_safety
    from openpilot.starpilot.car.volkswagen.aol import policy_for

    fp = gen_empty_fingerprint()
    fp[0][0xAD] = 8
    self.cp = cp = CarInterface.get_params(CAR.VOLKSWAGEN_ATLAS_MK1, fp, [], False, False, False)
    policy = policy_for(cp)
    cp.safetyConfigs[-1].safetyParam |= policy.safety_param_addition
    cp.alternativeExperience |= policy.alternative_experience_addition
    self.owner = owner = VolkswagenStockCardIntent(cp, AolSettings(True, 5., 0, 0, (0, 0, 0), (0, 0, 0)))
    self.cs = cs = structs.CarState(canValid=True, vEgo=8., vEgoRaw=8., gearShifter=structs.CarState.GearShifter.drive)
    cs.cruiseState.available = True
    self.arm = arm = 2_000_000_000
    if rearm:
      owner.update(cs, now_ns=arm - 300_000_000)
      cs.cruiseState.available = False
      owner.update(cs, now_ns=arm - 100_000_000)
      assert not owner.allowed_latch
      cs.cruiseState.available = True
    owner.update(cs, now_ns=arm)
    assert owner.allowed_latch

    self.event = event = messaging.new_message('onroadEvents', 1, valid=True)
    event.onroadEvents[0].name = 'pcmDisable'
    event.onroadEvents[0].userDisable = True
    self.axis = axis = messaging.new_message('aolAxisState', valid=True)
    axis.aolAxisState.sessionId = axis.aolAxisState.faultSessionId = 'drive'
    axis.aolAxisState.intentProducerSessionId = 'card'
    axis.aolAxisState.sequence = 2
    axis.aolAxisState.faultReason = 'none'
    axis.aolAxisState.qualified = True
    axis.aolAxisState.desiredLateral = True
    self.health = health = messaging.new_message('pandaStates', 1, valid=True)
    health.pandaStates[0].safetyModel = 'volkswagen'
    health.pandaStates[0].safetyParam = 8
    health.pandaStates[0].alternativeExperience = 32
    self.wire = messaging.new_message('aolSafetyWire', 0, valid=True)
    self.denial = lambda stamp: SafetyState(1, True, stamp, stamp + 200_000_000, 15, 8, False, False, True, False, 'board', 'drive',
                                            stamp, (PandaSlot(0, 'board', 15, 8, 32),))
    self.encode = encode_safety
    self.feedback = feedback = TransportPauseFeedback(cp)
    feedback.session, feedback.sequence, feedback.ever_lateral_active = 'drive', 1, rearm
    feedback.signature = (None,) * 14 + ('card', 0)
    self.at(110_000_000)

  def at(self, elapsed_ns):
    """Publish every source 2 ms before this frame."""
    self.now = self.arm + elapsed_ns
    stamp = self.now - 2_000_000
    axis = self.axis.aolAxisState
    axis.observedMonoTime = axis.faultEventMonoTime = stamp
    axis.sourceCarStateMonoTime = stamp - 3_000_000
    axis.validUntilMonoTime = stamp + 30_000_000
    for message in (self.event, self.axis, self.health, self.wire):
      message.logMonoTime = stamp
    self.native = self.denial(stamp)
    self.wire.aolSafetyWire = self.encode(self.native)
    return self

  def waiting(self):
    from openpilot.starpilot.aol.tests.test_gm_held_native import Peers
    from openpilot.starpilot.car.volkswagen.aol import awaiting_initial_request
    return awaiting_initial_request(self.cp, self.cs, Peers([self.axis, self.event, self.health, self.wire]), self.native,
      self.feedback, self.owner, now_ns=self.now, producer='card')

  def observe_readiness(self):
    from openpilot.starpilot.aol.tests.test_gm_held_native import Peers
    self.owner.observe_startup_readiness(Peers([self.axis, self.event, self.health, self.wire]), self.cs, native=self.native,
      panda_ready=True, now_ns=self.now, producer='card')


@pytest.mark.parametrize('rearm', (False, True))
def test_stock_mqb_arm_waits_only_for_the_current_native_receipt(rearm):
  case = StockWait(rearm=rearm)
  assert case.waiting()  # The republished cruise-off event is newer than this arm.
  if rearm:
    assert case.owner.intent_publication(case.cs, case.arm + 50_000_000)[-1] == case.arm + 250_000_000
    assert case.owner.intent_publication(case.cs, case.arm + 250_000_000)[-1] == case.arm + 300_000_000
  for name in ('buttonCancel', 'pedalPressed', 'wrongCarMode', 'doorOpen'):
    case.event.onroadEvents[0].name = name
    assert not case.waiting(), name
  case.event.onroadEvents[0].name = 'pcmDisable'
  for field in ('softDisable', 'immediateDisable'):
    setattr(case.event.onroadEvents[0], field, True)
    assert not case.waiting(), field
    setattr(case.event.onroadEvents[0], field, False)
  assert case.waiting()
  # Cruise engaged and withdrew inside this arm: its cruise-off event is a real withdrawal.
  case.cs.cruiseState.enabled = True
  case.owner.update(case.cs, now_ns=case.now)
  case.cs.cruiseState.enabled = False
  assert not case.waiting()


@pytest.mark.parametrize('rearm', (False, True))
def test_stock_mqb_arm_expires_after_two_denied_panda_polls(rearm):
  case = StockWait(rearm=rearm)
  assert case.at(299_000_000).waiting()
  assert case.at(300_000_000).waiting()
  assert not case.at(300_000_001).waiting()
  case.owner.update(case.cs, now_ns=case.now, native_rejection_ns=case.native.observedMonoTime)
  assert not case.owner.allowed_latch
  for elapsed in range(310, 1000, 10):  # A refused request is never repeated by itself.
    case.owner.update(case.cs, now_ns=case.arm + elapsed * 1_000_000)
    assert not case.owner.allowed_latch


@pytest.mark.parametrize('rearm', (False, True))
@pytest.mark.parametrize('newer', ('axis', 'event'))
def test_stock_mqb_wait_tolerates_one_split_event_delivery(rearm, newer):
  # SelfdriveD publishes the axis and its matching event as two messages.
  case = StockWait(rearm=rearm)
  def split(gap_ns):
    case.axis.aolAxisState.faultEventMonoTime = case.axis.aolAxisState.observedMonoTime - (gap_ns if newer == 'event' else 0)
    case.event.logMonoTime = case.axis.aolAxisState.observedMonoTime - (gap_ns if newer == 'axis' else 0)
    return case.waiting()
  assert split(10_000_000)
  assert split(1_000_000_000)  # The older side may be the previous 1 Hz publication.
  # The newer side must itself be current, so a lost peer cannot hold the wait open.
  case.axis.aolAxisState.faultEventMonoTime = case.now - (60_000_000 if newer == 'event' else 40_000_000)
  case.event.logMonoTime = case.now - (40_000_000 if newer == 'event' else 60_000_000)
  assert not case.waiting()


def test_stock_mqb_main_rearm_delayed_by_brake_gets_a_fresh_wait():
  case = StockWait(rearm=False)
  owner, cs = case.owner, case.cs
  owner.update(cs, now_ns=case.now, native_rejection_ns=case.native.observedMonoTime)
  assert not owner.allowed_latch
  case.feedback.ever_lateral_active = True  # Steering may already have been active this drive.
  cs.cruiseState.available, cs.brakePressed = False, True
  owner.update(cs, now_ns=case.arm + 60_000_000_000)
  cs.cruiseState.available = True
  for elapsed in (60_500, 61_000, 62_000):
    owner.update(cs, now_ns=case.arm + elapsed * 1_000_000)
    assert not owner.allowed_latch and not owner.stock_main_rearm_ns
  cs.brakePressed = False
  owner.update(cs, now_ns=case.arm + 63_000_000_000)
  assert owner.allowed_latch and owner.stock_main_rearm_ns == case.arm + 63_000_000_000
  assert case.at(63_110_000_000).waiting()
  assert not case.at(63_300_000_001).waiting()
  # MAIN off while the arm is still delayed cancels it.
  cs.cruiseState.available = False
  owner.update(cs, now_ns=case.now)
  assert not owner.allowed_latch and not owner.main_startup_pending and not owner.stock_main_rearm_ns


@pytest.mark.parametrize('name', ('calibrationIncomplete', 'commIssue'))
def test_stock_mqb_startup_waits_for_host_readiness(name):
  case = StockWait(rearm=False)
  owner = case.owner = VolkswagenStockCardIntent(case.cp, case.owner.settings)
  blocked = case.event.onroadEvents[0]
  blocked.name, blocked.userDisable, blocked.softDisable = name, False, True
  def frame(elapsed):
    case.at(elapsed * 1_000_000)
    case.observe_readiness()
    owner.update(case.cs, now_ns=case.now, fault_active=False)
  for elapsed in range(0, 5000, 10):
    frame(elapsed)
    assert not owner.allowed_latch and owner.main_startup_pending and not owner.startup_arm_ns
  blocked.name, blocked.userDisable, blocked.softDisable = 'pcmDisable', True, False
  frame(5000)
  assert owner.allowed_latch and owner.startup_arm_ns == case.now
  # Readiness only delays a request. It never withdraws one that already started.
  blocked.name, blocked.userDisable, blocked.softDisable = name, False, True
  frame(5010)
  assert owner.allowed_latch
