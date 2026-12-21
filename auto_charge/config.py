"""Loads settings from a YAML file, with secrets overridable by environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Optional

import yaml

from .controller import ControllerSettings

ENV_OVERRIDES = {
    ("fusionsolar", "username"): "FUSIONSOLAR_USERNAME",
    ("fusionsolar", "system_code"): "FUSIONSOLAR_SYSTEM_CODE",
    ("volkswagen", "username"): "VW_USERNAME",
    ("volkswagen", "password"): "VW_PASSWORD",
    ("volkswagen", "spin"): "VW_SPIN",
}


class ConfigError(Exception):
    pass


@dataclass
class FusionSolarConfig:
    base_url: str
    username: str
    system_code: str
    station_code: Optional[str] = None
    read_pv: bool = False


@dataclass
class VolkswagenConfig:
    username: str
    password: str
    vin: Optional[str] = None
    spin: Optional[str] = None
    tokenstore_file: Optional[str] = "vw_tokenstore.json"


@dataclass
class Config:
    fusionsolar: FusionSolarConfig
    volkswagen: VolkswagenConfig
    controller: ControllerSettings = field(default_factory=ControllerSettings)
    poll_interval: timedelta = timedelta(minutes=5)
    dry_run: bool = False
    log_level: str = "INFO"


def _minutes(raw: dict[str, Any], key: str, default: timedelta) -> timedelta:
    return timedelta(minutes=float(raw[key])) if key in raw else default


def load(path: str | os.PathLike[str]) -> Config:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"Config file {p} not found. Copy config.example.yaml to {p} and fill it in.")
    raw: dict[str, Any] = yaml.safe_load(p.read_text()) or {}

    for (section, key), env in ENV_OVERRIDES.items():
        if os.environ.get(env):
            raw.setdefault(section, {})[key] = os.environ[env]

    fs = raw.get("fusionsolar") or {}
    vw = raw.get("volkswagen") or {}
    ch = raw.get("charging") or {}

    missing = [f"fusionsolar.{k}" for k in ("base_url", "username", "system_code") if not fs.get(k)]
    missing += [f"volkswagen.{k}" for k in ("username", "password") if not vw.get(k)]
    if missing:
        raise ConfigError(f"Missing settings: {', '.join(missing)}")

    d = ControllerSettings()
    controller = ControllerSettings(
        start_surplus_w=float(ch.get("start_surplus_w", d.start_surplus_w)),
        start_delay=_minutes(ch, "start_delay_minutes", d.start_delay),
        stop_import_w=float(ch.get("stop_import_w", d.stop_import_w)),
        stop_delay=_minutes(ch, "stop_delay_minutes", d.stop_delay),
        command_cooldown=_minutes(ch, "command_cooldown_minutes", d.command_cooldown),
        max_soc=float(ch["max_soc"]) if ch.get("max_soc") is not None else None,
        only_stop_own_sessions=bool(ch.get("only_stop_own_sessions", d.only_stop_own_sessions)),
    )

    return Config(
        fusionsolar=FusionSolarConfig(
            base_url=fs["base_url"], username=str(fs["username"]), system_code=str(fs["system_code"]),
            station_code=fs.get("station_code"), read_pv=bool(fs.get("read_pv", False)),
        ),
        volkswagen=VolkswagenConfig(
            username=str(vw["username"]), password=str(vw["password"]), vin=vw.get("vin"),
            spin=str(vw["spin"]) if vw.get("spin") else None,
            tokenstore_file=vw.get("tokenstore_file", "vw_tokenstore.json"),
        ),
        controller=controller,
        poll_interval=_minutes(raw, "poll_interval_minutes", timedelta(minutes=5)),
        dry_run=bool(raw.get("dry_run", False)),
        log_level=str(raw.get("log_level", "INFO")).upper(),
    )
