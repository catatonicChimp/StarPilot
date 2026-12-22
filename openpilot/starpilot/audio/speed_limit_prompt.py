"""Chime for the Accept/Reject speed-limit prompt.

Sound only: an on-screen alert would hide the prompt's own Accept and Reject buttons (ui/onroad_state.py,
manual_slc_confirmation). The prompt appears only when Confirm limits is on, so this needs no switch of its own, and it
uses the General Prompt volume.
"""

SERVICE = 'slcState'
MAX_AGE_NS = 500_000_000


class SpeedLimitPrompt:
  def __init__(self):
    self.prompt = None
    self.announced = None

  def waiting(self, sm, now_ns: int) -> bool:
    """A prompt is up and has not chimed yet. soundd lets any sound that is already playing finish first."""
    self.prompt = self._current(sm, now_ns)
    return self.prompt is not None and self.prompt != self.announced

  def announce(self) -> None:
    self.announced = self.prompt

  @staticmethod
  def _current(sm, now_ns: int) -> tuple[str, int] | None:
    """The prompt waiting for the driver's answer. Its decision id stays the same while the card is redrawn."""
    received_ns = int(sm.logMonoTime.get(SERVICE, 0))
    if not 0 < received_ns <= now_ns or now_ns - received_ns > MAX_AGE_NS or not sm.valid[SERVICE]:
      return None
    state = sm[SERVICE]
    if not (sm['selfdriveState'].enabled and state.enabled and state.hasPending and state.decisionId > 0 and
            not state.automaticAdoptionPending):
      return None
    return str(state.sessionId), int(state.decisionId)
