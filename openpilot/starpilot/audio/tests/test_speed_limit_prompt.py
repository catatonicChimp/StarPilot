"""The Accept/Reject speed-limit prompt chimes once, and never talks over another sound."""
import time

import pytest

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.selfdrive.ui.soundd import SAMPLE_BUFFER, Soundd

AudibleAlert = log.SelfdriveState.AudibleAlert


class SM(dict):
  """The part of SubMaster that soundd reads, holding real messages."""
  def __init__(self):
    super().__init__()
    self.updated, self.valid, self.alive, self.logMonoTime, self.recv_time = {}, {}, {}, {}, {}
    self.receive('selfdriveState', enabled=True)

  def receive(self, service, *, valid=True, age_ns=0, **fields):
    message = getattr(messaging.new_message(service), service)
    for key, value in fields.items():
      setattr(message, key, value)
    self[service] = message
    self.updated[service] = self.alive[service] = True
    self.valid[service] = valid
    self.logMonoTime[service] = time.monotonic_ns() - age_ns
    self.recv_time[service] = time.monotonic()


@pytest.fixture
def drive(tmp_path):
  sound = Soundd(params=Params(str(tmp_path / 'params')), pack_root=tmp_path)
  sm = SM()

  def tick(*, alert=AudibleAlert.none, enabled=True, play=False, limit=None):
    """One 20 Hz soundd cycle. Returns the sound that started, if any."""
    sm.receive('selfdriveState', enabled=enabled, alertSound=alert)
    if limit is not None:
      sm.receive('slcState', **limit)
    before = (sound.current_alert, sound.current_sound_frame)
    sound.get_audible_alert(sm)
    started = sound.current_alert != before[0] or sound.current_sound_frame < before[1]
    result = sound.current_alert if started and sound.current_alert != AudibleAlert.none else None
    if play:
      for _ in range(60):
        sound.get_sound_data(SAMPLE_BUFFER)
    return result

  return tick


def prompt(decision=1, **fields):
  return {'enabled': True, 'sessionId': 'drive', 'hasPending': True, 'decisionId': decision, 'pendingSpeedLimit': 22.2, **fields}


NO_PROMPT = {'enabled': True, 'sessionId': 'drive'}


def test_one_chime_for_each_prompt(drive):
  assert drive(limit=NO_PROMPT) is None
  assert drive(limit=prompt(1), play=True) == AudibleAlert.prompt
  assert all(drive(limit=prompt(1, presentationId=n), play=True) is None for n in range(1, 20)), 'a redrawn prompt is the same prompt'
  assert drive(limit=NO_PROMPT) is None
  assert drive(limit=prompt(2), play=True) == AudibleAlert.prompt
  assert drive(limit=NO_PROMPT) is None
  assert drive(limit=prompt(2, sessionId='restarted'), play=True) == AudibleAlert.prompt


@pytest.mark.parametrize('limit', [
  prompt(automaticAdoptionPending=True),  # adopted without asking
  prompt(hasPending=False),
  prompt(decision=0),
  prompt(enabled=False),
  prompt(valid=False),
  prompt(age_ns=2_000_000_000),
])
def test_silent_when_nothing_is_being_asked(drive, limit):
  assert drive(limit=limit) is None


def test_silent_while_disengaged_and_without_a_limit_publisher(drive):
  assert drive() is None
  assert drive(limit=prompt(), enabled=False) is None
  assert drive(limit=prompt()) == AudibleAlert.prompt, 'asked again once engaged'


@pytest.mark.parametrize('other', [AudibleAlert.engage, AudibleAlert.disengage, AudibleAlert.warningImmediate])
def test_another_sound_finishes_first_then_the_prompt_chimes(drive, other):
  assert drive(alert=other, limit=prompt()) == other
  assert drive(limit=prompt()) is None, 'the other sound is still playing'
  later = [drive(limit=prompt(), play=True) for _ in range(4)]
  assert [sound for sound in later if sound is not None] == [AudibleAlert.prompt]


def test_a_prompt_answered_while_another_sound_plays_never_chimes(drive):
  assert drive(alert=AudibleAlert.engage, limit=prompt()) == AudibleAlert.engage
  assert all(drive(limit=NO_PROMPT, play=True) is None for _ in range(4))


def test_a_warning_cuts_straight_through_the_chime(drive):
  assert drive(limit=prompt()) == AudibleAlert.prompt
  assert drive(alert=AudibleAlert.warningImmediate, limit=prompt()) == AudibleAlert.warningImmediate
