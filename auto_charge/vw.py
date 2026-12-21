"""Volkswagen car access through the CarConnectivity library.

Volkswagen has no official public API. CarConnectivity
(https://github.com/tillsteinbach/CarConnectivity) talks to the same backend as
the Volkswagen app, using your Volkswagen ID. It can stop working when
Volkswagen changes its backend; updating the library usually fixes that.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Protocol

LOG = logging.getLogger(__name__)


@dataclass
class CarState:
    plugged_in: bool
    charging: bool
    soc: Optional[float]
    charging_power_w: Optional[float]


class Car(Protocol):
    def read_state(self) -> CarState: ...
    def start_charging(self) -> None: ...
    def stop_charging(self) -> None: ...


class VolkswagenCar:
    def __init__(self, username: str, password: str, vin: Optional[str] = None,
                 spin: Optional[str] = None, tokenstore_file: Optional[str] = None,
                 interval: int = 300):
        config: dict[str, Any] = {
            "carConnectivity": {
                "log_level": "warning",
                "connectors": [{
                    "type": "volkswagen",
                    "config": {"username": username, "password": password, "interval": max(interval, 180)},
                }],
            }
        }
        if spin:
            config["carConnectivity"]["connectors"][0]["config"]["spin"] = spin
        self._config = config
        self._tokenstore_file = tokenstore_file
        self._cc: Any = None
        self._vin = vin
        self._vehicle: Any = None

    def _connect(self) -> Any:
        # Logs in on first use, so a Volkswagen outage at startup doesn't stop the app;
        # the next poll simply tries again.
        if self._cc is None:
            # Imported here so the rest of the app (and the tests) work without it.
            from carconnectivity import carconnectivity

            self._cc = carconnectivity.CarConnectivity(config=self._config, tokenstore_file=self._tokenstore_file)
        return self._cc

    def _refresh(self) -> Any:
        self._connect().fetch_all()
        self._cc.persist()  # keep the login tokens, so a restart doesn't log in again
        garage = self._cc.get_garage()
        if garage is None:
            raise RuntimeError("CarConnectivity returned no garage")
        if self._vin:
            vehicle = garage.get_vehicle(self._vin)
            if vehicle is None:
                raise RuntimeError(f"Vehicle {self._vin} not found in your Volkswagen account")
        else:
            vehicles = [v for v in garage.list_vehicles() if hasattr(v, "charging")]
            if not vehicles:
                raise RuntimeError("No electric vehicle found in your Volkswagen account")
            vehicle = vehicles[0]
            if len(vehicles) > 1:
                LOG.warning("Several electric vehicles found, using %s. Set volkswagen.vin to pick another.",
                            vehicle.vin.value)
        self._vehicle = vehicle
        return vehicle

    def read_state(self) -> CarState:
        from carconnectivity.charging import Charging
        from carconnectivity.charging_connector import ChargingConnector
        from carconnectivity.units import Power

        v = self._refresh()
        ch = v.charging
        plugged = ch.connector.connection_state.value == ChargingConnector.ChargingConnectorConnectionState.CONNECTED
        charging = ch.state.value == Charging.ChargingState.CHARGING

        soc = None
        drive = v.get_electric_drive() if hasattr(v, "get_electric_drive") else None
        if drive is not None and drive.level.enabled:
            soc = drive.level.value

        power_w = None
        if ch.power.enabled and ch.power.value is not None:
            power_w = float(ch.power.value)
            if ch.power.unit == Power.KW:
                power_w *= 1000.0
        return CarState(plugged_in=plugged, charging=charging, soc=soc, charging_power_w=power_w)

    def _send(self, command: str) -> None:
        if self._vehicle is None:
            self._refresh()
        commands = self._vehicle.charging.commands
        if not commands.contains_command("start-stop"):
            raise RuntimeError("This car does not offer remote start/stop of charging")
        commands.commands["start-stop"].value = command

    def start_charging(self) -> None:
        self._send("start")

    def stop_charging(self) -> None:
        self._send("stop")

    def close(self) -> None:
        if self._cc is None:
            return
        try:
            self._cc.persist()
            self._cc.shutdown()
        except Exception:  # noqa: BLE001 - best effort on exit
            LOG.debug("CarConnectivity shutdown failed", exc_info=True)
