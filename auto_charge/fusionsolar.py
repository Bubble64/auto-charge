"""Minimal client for the Huawei FusionSolar Northbound (OpenAPI) interface.

You need a Northbound API account ("API account" / "OpenAPI user"), which your
installer or Huawei can create for your plant in the FusionSolar web portal.
It is not the same as your normal app login.

Huawei limits how often each endpoint may be called (roughly once a minute per
endpoint, and live device data only refreshes every 5 minutes), and allows only
one session per account. This client logs in once and reuses the session.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

import requests

LOG = logging.getLogger(__name__)

DEV_TYPE_POWER_SENSOR = 47  # Huawei Smart Power Sensor (DTSU666-H etc.), active_power in W
DEV_TYPE_GRID_METER = 17  # Grid meter, active_power in kW
DEV_TYPE_STRING_INVERTER = 1  # active_power in kW
DEV_TYPE_RESIDENTIAL_INVERTER = 38  # active_power in kW

SESSION_EXPIRED_CODES = {305, 306}
RATE_LIMIT_CODE = 407


class FusionSolarError(Exception):
    def __init__(self, message: str, fail_code: Optional[int] = None):
        super().__init__(message)
        self.fail_code = fail_code


@dataclass
class Device:
    id: int
    dev_type_id: int
    name: str


@dataclass
class PowerReading:
    grid_power_w: float  # positive = feeding into grid
    pv_power_w: Optional[float]

    @property
    def house_load_w(self) -> Optional[float]:
        if self.pv_power_w is None:
            return None
        return self.pv_power_w - self.grid_power_w


class FusionSolarClient:
    def __init__(self, base_url: str, username: str, system_code: str,
                 station_code: Optional[str] = None, read_pv: bool = False, timeout: float = 30.0,
                 session: Optional[requests.Session] = None):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.system_code = system_code
        self.station_code = station_code
        # Reading inverter output is a second getDevRealKpi call per poll, which can
        # trip the per-endpoint rate limit. Off by default; only used for logging.
        self.read_pv = read_pv
        self.timeout = timeout
        self.session = session or requests.Session()
        self._token: Optional[str] = None
        self._meter: Optional[Device] = None
        self._inverters: Optional[list[Device]] = None

    # -- HTTP -----------------------------------------------------------------

    def login(self) -> None:
        resp = self.session.post(f"{self.base_url}/thirdData/login",
                                 json={"userName": self.username, "systemCode": self.system_code},
                                 timeout=self.timeout)
        resp.raise_for_status()
        body = resp.json()
        if not body.get("success"):
            raise FusionSolarError(f"FusionSolar login failed: {body.get('message') or body.get('failCode')}",
                                   body.get("failCode"))
        token = resp.headers.get("xsrf-token") or resp.cookies.get("XSRF-TOKEN")
        if not token:
            raise FusionSolarError("FusionSolar login succeeded but returned no xsrf-token")
        self._token = token
        LOG.info("Logged in to FusionSolar")

    def _call(self, path: str, payload: dict[str, Any], retry: bool = True) -> Any:
        if self._token is None:
            self.login()
        resp = self.session.post(f"{self.base_url}/thirdData/{path}", json=payload,
                                 headers={"xsrf-token": self._token or ""}, timeout=self.timeout)
        resp.raise_for_status()
        body = resp.json()
        if body.get("success"):
            return body.get("data")
        code = body.get("failCode")
        if code in SESSION_EXPIRED_CODES and retry:
            LOG.info("FusionSolar session expired, logging in again")
            self._token = None
            return self._call(path, payload, retry=False)
        if code == RATE_LIMIT_CODE:
            raise FusionSolarError("FusionSolar rate limit hit; increase poll_interval", code)
        raise FusionSolarError(f"FusionSolar {path} failed: {body.get('message') or code}", code)

    # -- discovery --------------------------------------------------------------

    def get_station_code(self) -> str:
        if self.station_code:
            return self.station_code
        try:
            data = self._call("stations", {"pageNo": 1})
            plants = (data or {}).get("list") or []
        except FusionSolarError:
            # Older systems only offer the deprecated interface.
            plants = self._call("getStationList", {}) or []
        if not plants:
            raise FusionSolarError("No plants found for this FusionSolar account")
        p = plants[0]
        self.station_code = p.get("plantCode") or p.get("stationCode")
        if len(plants) > 1:
            LOG.warning("Account has %d plants, using %s. Set fusionsolar.station_code to pick another.",
                        len(plants), self.station_code)
        return self.station_code

    def get_devices(self) -> list[Device]:
        data = self._call("getDevList", {"stationCodes": self.get_station_code()}) or []
        return [Device(int(d["id"]), int(d["devTypeId"]), d.get("devName", "")) for d in data]

    def _discover(self) -> None:
        if self._meter is not None:
            return
        devices = self.get_devices()
        meters = [d for d in devices if d.dev_type_id in (DEV_TYPE_POWER_SENSOR, DEV_TYPE_GRID_METER)]
        if not meters:
            raise FusionSolarError(
                "No power meter found in this plant. Surplus charging needs a Huawei power meter "
                f"(devices found: {[(d.name, d.dev_type_id) for d in devices]})")
        # Prefer the Smart Power Sensor if both exist.
        meters.sort(key=lambda d: d.dev_type_id != DEV_TYPE_POWER_SENSOR)
        self._meter = meters[0]
        self._inverters = [d for d in devices
                           if d.dev_type_id in (DEV_TYPE_STRING_INVERTER, DEV_TYPE_RESIDENTIAL_INVERTER)]
        LOG.info("Using meter %s (type %d), %d inverter(s)", self._meter.name, self._meter.dev_type_id,
                 len(self._inverters))

    # -- live data ------------------------------------------------------------

    def _real_kpi(self, devices: list[Device]) -> list[dict[str, Any]]:
        data = self._call("getDevRealKpi", {"devIds": ",".join(str(d.id) for d in devices),
                                            "devTypeId": devices[0].dev_type_id}) or []
        return [item.get("dataItemMap") or {} for item in data]

    def read_power(self) -> PowerReading:
        self._discover()
        assert self._meter is not None and self._inverters is not None

        meter = self._real_kpi([self._meter])
        if not meter or meter[0].get("active_power") is None:
            raise FusionSolarError("Meter returned no active_power")
        grid = float(meter[0]["active_power"])
        if self._meter.dev_type_id == DEV_TYPE_GRID_METER:
            grid *= 1000.0  # kW -> W

        pv: Optional[float] = None
        if not self.read_pv or not self._inverters:
            return PowerReading(grid_power_w=grid, pv_power_w=None)
        try:
            total = 0.0
            for dev_type in {d.dev_type_id for d in self._inverters}:
                group = [d for d in self._inverters if d.dev_type_id == dev_type]
                for item in self._real_kpi(group):
                    if item.get("active_power") is not None:
                        total += float(item["active_power"]) * 1000.0
            pv = total
        except FusionSolarError as err:
            # PV output is only for the logs; the meter reading is what matters.
            LOG.debug("Could not read inverter power: %s", err)

        return PowerReading(grid_power_w=grid, pv_power_w=pv)
