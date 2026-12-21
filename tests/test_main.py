from datetime import timedelta

from auto_charge.__main__ import run_once
from auto_charge.controller import ControllerSettings, SurplusController
from auto_charge.fusionsolar import FusionSolarError, PowerReading
from auto_charge.vw import CarState


class FakeSolar:
    def __init__(self, grid):
        self.grid = grid

    def read_power(self):
        if self.grid is None:
            raise FusionSolarError("down")
        return PowerReading(self.grid, None)


class FakeCar:
    def __init__(self, state):
        self.state = state
        self.reads = 0
        self.commands = []

    def read_state(self):
        self.reads += 1
        return self.state

    def start_charging(self):
        self.commands.append("start")

    def stop_charging(self):
        self.commands.append("stop")


def controller():
    return SurplusController(ControllerSettings(start_delay=timedelta(0), stop_delay=timedelta(0)))


def test_starts_charging_on_surplus():
    car = FakeCar(CarState(True, False, 50, None))
    run_once(controller(), FakeSolar(3000), car, dry_run=False)
    assert car.commands == ["start"]


def test_dry_run_sends_nothing():
    car = FakeCar(CarState(True, False, 50, None))
    run_once(controller(), FakeSolar(3000), car, dry_run=True)
    assert car.commands == []


def test_car_not_polled_without_surplus():
    car = FakeCar(CarState(True, False, 50, None))
    run_once(controller(), FakeSolar(200), car, dry_run=False)
    run_once(controller(), FakeSolar(None), car, dry_run=False)
    assert car.reads == 0


def test_car_error_is_survived():
    class Broken(FakeCar):
        def read_state(self):
            raise RuntimeError("vw down")

    car = Broken(None)
    run_once(controller(), FakeSolar(3000), car, dry_run=False)
    assert car.commands == []
