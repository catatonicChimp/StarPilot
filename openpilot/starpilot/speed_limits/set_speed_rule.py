"""Which cars SLC may write SET on (the set-speed rule), and whether it does now.

Two cars take the rule. A Tesla Model 3/Y that started with the scroll frame admitted, with Comma can set speed on Tesla
dashboard on (opendbc.car.tesla.speed_sync, starpilot/car/tesla/set_speed.py): there the comma's SET is mirrored to the
car. And a VW MQB with StarPilot longitudinal control, with its own switch (VW_PARAM): there the comma already owns SET,
so the rule needs nothing from the car.

selected() is fixed when the car starts and decides who gets the command transport. active() follows the saved switch:
card and the planner host each read it about once a second. Every other car is neither, and nothing is read for it.
"""
from opendbc.car.tesla.speed_sync import selected as tesla_selected
from openpilot.starpilot.car.tesla import set_speed as tesla_set_speed
from openpilot.starpilot.saved_source import read_saved

VW_PARAM = 'VolkswagenSlcSetSpeed'


def vw_selected(cp) -> bool:
  """A VW MQB (not PQ, MLB or MEB) with StarPilot longitudinal control, so the comma's own software SET drives it."""
  try:
    from opendbc.car.volkswagen.values import VolkswagenFlags
    other = VolkswagenFlags.PQ | VolkswagenFlags.MLB | VolkswagenFlags.MEB | VolkswagenFlags.MEB_GEN2
    return bool(cp.brand == 'volkswagen' and cp.openpilotLongitudinalControl and not cp.pcmCruise and
                not cp.passive and not cp.dashcamOnly and not cp.notCar and not cp.flags & other)
  except (AttributeError, TypeError, ValueError):
    return False


def selected(cp) -> bool:
  """This car may take the rule: SLC's command transport is set up for it."""
  return bool(tesla_selected(cp) or vw_selected(cp))


def vw_requested(params) -> bool:
  """The VW switch is saved on, and Safe Mode is off."""
  return bool(read_saved(params, VW_PARAM, 8) == (b'1', True) and
              read_saved(params, 'SafeMode', 8) in ((None, True), (b'0', True)))


def active(params, cp) -> bool:
  """SLC writes SET on this car now."""
  try:
    if vw_selected(cp):
      return vw_requested(params)
    return tesla_set_speed.active(params, cp)
  except (AttributeError, TypeError, ValueError, OSError):
    return False
