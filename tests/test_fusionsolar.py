import pytest

from auto_charge.fusionsolar import FusionSolarClient, FusionSolarError


class FakeResponse:
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}
        self.cookies = {}

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class FakeSession:
    """Answers FusionSolar endpoints from a dict of path -> list of bodies."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):
        path = url.split("/thirdData/")[1]
        self.calls.append((path, json, headers))
        if path == "login":
            return FakeResponse({"success": True}, {"xsrf-token": "tok"})
        bodies = self.routes[path]
        body = bodies.pop(0) if len(bodies) > 1 else bodies[0]
        if callable(body):
            body = body(json)
        return FakeResponse(body)


def ok(data):
    return {"success": True, "failCode": 0, "data": data}


DEVICES = ok([
    {"id": 11, "devTypeId": 38, "devName": "Inverter"},
    {"id": 22, "devTypeId": 47, "devName": "Meter"},
])


def kpi(json):
    if json["devTypeId"] == 47:
        return ok([{"devId": 22, "dataItemMap": {"active_power": 1850.0}}])
    return ok([{"devId": 11, "dataItemMap": {"active_power": 4.2}}])


def client(session, **kw):
    return FusionSolarClient("https://eu5.fusionsolar.huawei.com/", "user", "code", session=session, **kw)


def test_reads_meter_power_in_watts():
    s = FakeSession({"stations": [ok({"list": [{"plantCode": "NE=1"}]})],
                     "getDevList": [DEVICES], "getDevRealKpi": [kpi]})
    p = client(s).read_power()
    assert p.grid_power_w == 1850.0
    assert p.pv_power_w is None
    # one live-data call per poll by default (rate limit)
    assert [c[0] for c in s.calls].count("getDevRealKpi") == 1
    assert s.calls[-1][2] == {"xsrf-token": "tok"}


def test_reads_pv_and_house_load_when_enabled():
    s = FakeSession({"stations": [ok({"list": [{"plantCode": "NE=1"}]})],
                     "getDevList": [DEVICES], "getDevRealKpi": [kpi]})
    p = client(s, read_pv=True).read_power()
    assert p.pv_power_w == pytest.approx(4200.0)
    assert p.house_load_w == pytest.approx(2350.0)


def test_grid_meter_kw_is_converted():
    s = FakeSession({"getDevList": [ok([{"id": 5, "devTypeId": 17, "devName": "Grid meter"}])],
                     "getDevRealKpi": [ok([{"devId": 5, "dataItemMap": {"active_power": -0.75}}])]})
    p = client(s, station_code="NE=1").read_power()
    assert p.grid_power_w == pytest.approx(-750.0)


def test_relogin_on_expired_session():
    s = FakeSession({"getDevList": [DEVICES],
                     "getDevRealKpi": [{"success": False, "failCode": 305}, kpi]})
    p = client(s, station_code="NE=1").read_power()
    assert p.grid_power_w == 1850.0
    assert [c[0] for c in s.calls].count("login") == 2


def test_no_meter_is_a_clear_error():
    s = FakeSession({"getDevList": [ok([{"id": 11, "devTypeId": 38, "devName": "Inverter"}])]})
    with pytest.raises(FusionSolarError, match="power meter"):
        client(s, station_code="NE=1").read_power()


def test_falls_back_to_old_station_list():
    s = FakeSession({"stations": [{"success": False, "failCode": 401}],
                     "getStationList": [ok([{"stationCode": "NE=9"}])]})
    assert client(s).get_station_code() == "NE=9"
