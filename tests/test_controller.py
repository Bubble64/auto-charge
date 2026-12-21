from datetime import datetime, timedelta

from auto_charge.controller import Action, ControllerSettings, Reading, SurplusController

T0 = datetime(2026, 6, 1, 12, 0, 0)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def make(**kw):
    return SurplusController(ControllerSettings(**kw))


def idle(minute, grid, soc=None):
    return Reading(at(minute), grid, plugged_in=True, charging=False, soc=soc)


def charging(minute, grid):
    return Reading(at(minute), grid, plugged_in=True, charging=True)


def test_starts_after_surplus_held():
    c = make()
    assert c.step(idle(0, 2000)).action is Action.NONE
    assert c.step(idle(5, 2000)).action is Action.START


def test_surplus_dip_resets_timer():
    c = make()
    c.step(idle(0, 2000))
    c.step(idle(3, 800))
    assert c.step(idle(5, 2000)).action is Action.NONE
    assert c.step(idle(10, 2000)).action is Action.START


def test_no_start_below_threshold():
    c = make(start_surplus_w=1400)
    for m in range(0, 60, 5):
        assert c.step(idle(m, 1300)).action is Action.NONE


def test_zero_threshold_starts_on_any_export():
    c = make(start_surplus_w=0, start_delay=timedelta(0))
    assert c.step(idle(0, 50)).action is Action.START


def test_no_start_when_unplugged():
    c = make(start_delay=timedelta(0))
    assert c.step(Reading(at(0), 5000, plugged_in=False, charging=False)).action is Action.NONE


def test_respects_max_soc():
    c = make(start_delay=timedelta(0), max_soc=80)
    assert c.step(idle(0, 5000, soc=80)).action is Action.NONE
    assert c.step(idle(1, 5000, soc=79)).action is Action.START


def test_stops_after_import_held():
    c = make()
    c.step(idle(0, 3000))
    assert c.step(idle(5, 3000)).action is Action.START
    assert c.step(charging(10, 200)).action is Action.NONE
    assert c.step(charging(15, -1500)).action is Action.NONE
    assert c.step(charging(20, -1500)).action is Action.NONE
    assert c.step(charging(25, -1500)).action is Action.STOP


def test_short_cloud_does_not_stop():
    c = make()
    c.step(idle(0, 3000))
    c.step(idle(5, 3000))
    c.step(charging(10, -2000))
    c.step(charging(15, -2000))
    assert c.step(charging(18, 100)).action is Action.NONE
    assert c.step(charging(25, -2000)).action is Action.NONE  # timer restarted


def test_small_import_is_tolerated():
    c = make(stop_import_w=500)
    c.step(idle(0, 3000))
    c.step(idle(5, 3000))
    for m in range(10, 60, 5):
        assert c.step(charging(m, -400)).action is Action.NONE


def test_leaves_manual_session_alone():
    c = make()
    for m in range(0, 60, 5):
        assert c.step(charging(m, -5000)).action is Action.NONE


def test_can_stop_manual_session_when_configured():
    c = make(only_stop_own_sessions=False, stop_delay=timedelta(0))
    assert c.step(charging(0, -5000)).action is Action.STOP


def test_cooldown_after_command():
    c = make(start_delay=timedelta(0), stop_delay=timedelta(0))
    assert c.step(idle(0, 3000)).action is Action.START
    # car hasn't reported charging yet; don't send start again
    assert c.step(idle(2, 3000)).action is Action.NONE
    assert c.step(charging(6, -3000)).action is Action.STOP


def test_missing_reading_does_nothing_and_resets_timer():
    c = make()
    c.step(idle(0, 3000))
    assert c.step(Reading(at(3), None, True, False)).action is Action.NONE
    assert c.step(idle(5, 3000)).action is Action.NONE
    assert c.step(idle(10, 3000)).action is Action.START


def test_unplug_forgets_own_session():
    c = make(start_delay=timedelta(0), stop_delay=timedelta(0), command_cooldown=timedelta(0))
    assert c.step(idle(0, 3000)).action is Action.START
    c.step(Reading(at(5), 3000, plugged_in=False, charging=False))
    # replugged and charging started by hand: not ours
    assert c.step(charging(10, -5000)).action is Action.NONE


def test_needs_car_state():
    c = make(start_delay=timedelta(0))
    assert not c.needs_car_state(100)
    assert not c.needs_car_state(None)
    assert c.needs_car_state(2000)
    c.step(idle(0, 2000))  # starts
    assert c.needs_car_state(-3000)  # our session: must watch it
