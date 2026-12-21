from datetime import timedelta
from pathlib import Path

import pytest

from auto_charge import config

EXAMPLE = Path(__file__).parent.parent / "config.example.yaml"


def test_example_config_loads():
    cfg = config.load(EXAMPLE)
    assert cfg.controller.start_surplus_w == 1400
    assert cfg.controller.stop_delay == timedelta(minutes=10)
    assert cfg.controller.max_soc is None
    assert cfg.poll_interval == timedelta(minutes=5)


def test_env_overrides_secrets(monkeypatch):
    monkeypatch.setenv("VW_PASSWORD", "from-env")
    assert config.load(EXAMPLE).volkswagen.password == "from-env"


def test_missing_settings(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("fusionsolar: {}\n")
    with pytest.raises(config.ConfigError, match="fusionsolar.base_url"):
        config.load(p)
