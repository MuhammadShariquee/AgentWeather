from pathlib import Path

import pytest

from src.utils.config import ConfigError, load_config

VALID_YAML = """
project: {mode: local}
location:
  city: Lahore
  latitude: 31.5204
  longitude: 74.3587
  timezone: Asia/Karachi
data: {forecast_horizon_hours: 24, rain_event_threshold_mm: 0.1}
paths: {data_raw: data/raw}
drift: {psi_threshold: 0.2}
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_loads_valid_config(tmp_path):
    settings = load_config(write(tmp_path, VALID_YAML), env={})
    assert settings.mode == "local"
    assert settings.location.city == "Lahore"
    assert settings.get("drift.psi_threshold") == 0.2
    assert settings.get("drift.missing", "fallback") == "fallback"
    assert settings.path("data_raw").name == "raw"


def test_real_project_config_is_valid():
    settings = load_config(env={})
    assert settings.location.city == "Lahore"
    assert settings.get("data.forecast_horizon_hours") == 24


def test_env_overrides_mode(tmp_path):
    env = {"AGENTWEATHER_MODE": "cloud", "HOPSWORKS_API_KEY": "abcd1234"}
    assert load_config(write(tmp_path, VALID_YAML), env=env).is_cloud


def test_cloud_mode_requires_hopsworks_key(tmp_path):
    with pytest.raises(ConfigError, match="HOPSWORKS_API_KEY"):
        load_config(write(tmp_path, VALID_YAML), env={"AGENTWEATHER_MODE": "cloud"})


def test_invalid_mode(tmp_path):
    with pytest.raises(ConfigError, match="mode"):
        load_config(write(tmp_path, VALID_YAML), env={"AGENTWEATHER_MODE": "hybrid"})


@pytest.mark.parametrize(
    "old,new",
    [
        ("latitude: 31.5204", "latitude: 123"),
        ("longitude: 74.3587", "longitude: -200"),
        ("timezone: Asia/Karachi", "timezone: Mars/Olympus"),
        ("forecast_horizon_hours: 24", "forecast_horizon_hours: 0"),
    ],
)
def test_invalid_values_rejected(tmp_path, old, new):
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, VALID_YAML.replace(old, new)), env={})


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.yaml", env={})


def test_secrets_hidden_from_repr_and_reported_as_flags(tmp_path):
    env = {"OPENWEATHER_API_KEY": "super-secret-key"}
    settings = load_config(write(tmp_path, VALID_YAML), env=env)
    assert "super-secret-key" not in repr(settings)
    assert settings.secrets.available()["OPENWEATHER_API_KEY"] is True
    assert settings.secrets.available()["GROQ_API_KEY"] is False
