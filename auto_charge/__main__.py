"""Command line entry point: ``python -m auto_charge``."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from datetime import datetime

from . import config as config_mod
from .controller import Action, Reading, SurplusController
from .fusionsolar import FusionSolarClient, FusionSolarError

LOG = logging.getLogger("auto_charge")


def build_clients(cfg: config_mod.Config):
    from .vw import VolkswagenCar

    solar = FusionSolarClient(cfg.fusionsolar.base_url, cfg.fusionsolar.username, cfg.fusionsolar.system_code,
                              station_code=cfg.fusionsolar.station_code, read_pv=cfg.fusionsolar.read_pv)
    car = VolkswagenCar(cfg.volkswagen.username, cfg.volkswagen.password, vin=cfg.volkswagen.vin,
                        spin=cfg.volkswagen.spin, tokenstore_file=cfg.volkswagen.tokenstore_file,
                        interval=int(cfg.poll_interval.total_seconds()))
    return solar, car


def run_once(controller: SurplusController, solar, car, dry_run: bool) -> None:
    now = datetime.now()
    try:
        power = solar.read_power()
        grid = power.grid_power_w
        extra = f", PV {power.pv_power_w:.0f} W, house {power.house_load_w:.0f} W" if power.pv_power_w is not None else ""
        LOG.info("Grid %+.0f W (positive = feeding in)%s", grid, extra)
    except (FusionSolarError, OSError, ValueError) as err:
        LOG.warning("Could not read solar data: %s", err)
        grid = None

    if not controller.needs_car_state(grid):
        controller.idle_without_car()
        return

    try:
        state = car.read_state()
    except Exception as err:  # noqa: BLE001 - the VW backend fails in many ways
        LOG.warning("Could not read car state: %s", err)
        return
    LOG.info("Car: plugged in=%s, charging=%s, battery=%s%%, charging power=%s W",
             state.plugged_in, state.charging, state.soc, state.charging_power_w)

    decision = controller.step(Reading(now, grid, state.plugged_in, state.charging, state.soc))
    if decision.action is Action.NONE:
        LOG.info("No action: %s", decision.reason)
        return

    verb = "Starting" if decision.action is Action.START else "Stopping"
    if dry_run:
        LOG.info("[dry run] Would be %s charging: %s", verb.lower(), decision.reason)
        return
    LOG.info("%s charging: %s", verb, decision.reason)
    try:
        if decision.action is Action.START:
            car.start_charging()
        else:
            car.stop_charging()
    except Exception as err:  # noqa: BLE001
        LOG.error("%s charging failed: %s", verb, err)


def cmd_check(cfg: config_mod.Config) -> int:
    """Read both systems once and print what the app sees. Sends no commands."""
    solar, car = build_clients(cfg)
    ok = True
    try:
        devices = solar.get_devices()
        print(f"FusionSolar plant {solar.get_station_code()}:")
        for d in devices:
            print(f"  device {d.id} type {d.dev_type_id} {d.name}")
        p = solar.read_power()
        print(f"  grid power: {p.grid_power_w:+.0f} W (positive = feeding into grid)")
        if p.pv_power_w is not None:
            print(f"  PV power: {p.pv_power_w:.0f} W, house load: {p.house_load_w:.0f} W")
    except Exception as err:  # noqa: BLE001
        print(f"FusionSolar: FAILED ({err})")
        ok = False
    try:
        s = car.read_state()
        print(f"Volkswagen: plugged in={s.plugged_in}, charging={s.charging}, battery={s.soc}%, "
              f"charging power={s.charging_power_w} W")
    except Exception as err:  # noqa: BLE001
        print(f"Volkswagen: FAILED ({err})")
        ok = False
    finally:
        car.close()
    return 0 if ok else 1


def cmd_run(cfg: config_mod.Config) -> int:
    solar, car = build_clients(cfg)
    controller = SurplusController(cfg.controller)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    s = cfg.controller
    LOG.info("Running%s: start at %.0f W surplus held %s, stop at %.0f W import held %s, poll every %s",
             " in DRY RUN mode" if cfg.dry_run else "", s.start_surplus_w, s.start_delay,
             s.stop_import_w, s.stop_delay, cfg.poll_interval)
    try:
        while not stop.is_set():
            try:
                run_once(controller, solar, car, cfg.dry_run)
            except Exception:  # noqa: BLE001 - never let one bad poll kill the service
                LOG.exception("Unexpected error in poll")
            stop.wait(cfg.poll_interval.total_seconds())
    finally:
        car.close()
    LOG.info("Stopped")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="auto-charge", description="Charge a Volkswagen EV from solar surplus.")
    ap.add_argument("command", nargs="?", default="run", choices=["run", "check"],
                    help="run: keep running (default). check: read both systems once and exit.")
    ap.add_argument("-c", "--config", default="config.yaml", help="path to config file (default: config.yaml)")
    ap.add_argument("--dry-run", action="store_true", help="log decisions but never start or stop charging")
    args = ap.parse_args(argv)

    try:
        cfg = config_mod.load(args.config)
    except config_mod.ConfigError as err:
        print(err, file=sys.stderr)
        return 2
    if args.dry_run:
        cfg.dry_run = True
    logging.basicConfig(level=cfg.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    return cmd_check(cfg) if args.command == "check" else cmd_run(cfg)


if __name__ == "__main__":
    sys.exit(main())
