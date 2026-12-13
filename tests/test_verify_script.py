"""Offline smoke test: drives scripts/verify_apis.py end to end through a FAKE network.

This proves the script's own logic (probe wiring, reporting, station recommendation) works.
It does NOT prove the real APIs behave like these fakes; only running the script with real
credentials does that.
"""
import importlib.util
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from src.ingestion.http import HttpClient
from src.utils.config import load_config
from src.utils.logging_utils import Redactor
from tests.fakes import FakeResponse

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify_apis.py"
spec = importlib.util.spec_from_file_location("verify_apis", SCRIPT)
verify = importlib.util.module_from_spec(spec)
sys.modules["verify_apis"] = verify  # dataclasses need the module registered
spec.loader.exec_module(verify)

AQ_START = date(2022, 8, 3)  # fake "model archive start" used only inside this test


def hourly(params, null_before=None):
    start = date.fromisoformat(params["start_date"])
    end = date.fromisoformat(params["end_date"])
    names = params["hourly"].split(",")
    times, cols = [], {n: [] for n in names}
    day = start
    while day <= end:
        for h in range(24):
            times.append(f"{day.isoformat()}T{h:02d}:00")
            for n in names:
                missing = null_before is not None and day < null_before
                cols[n].append(None if missing else 1.0)
        day += timedelta(days=1)
    return {"hourly": {"time": times, **cols}}


class RoutingSession:
    def __init__(self, stale=False):
        self.now = int(datetime.now(UTC).timestamp())
        self.data_time = self.now - (600 * 86400 if stale else 0)  # stale = ~600 days old
        self.iso = datetime.fromtimestamp(self.data_time, UTC).isoformat(timespec="seconds")

    def get(self, url, params=None, timeout=None):
        if "archive-api" in url:
            if "uv_index" in params["hourly"]:  # observed live: HTTP 200 but every value null
                return FakeResponse(200, hourly(params, null_before=date(2100, 1, 1)))
            return FakeResponse(200, hourly(params))
        if "air-quality-api" in url:
            return FakeResponse(200, hourly(params, null_before=AQ_START))
        if url.endswith("/data/2.5/weather"):
            return FakeResponse(200, {"dt": self.now, "main": {"temp": 20, "humidity": 50},
                                      "wind": {"speed": 2, "deg": 90}})
        if url.endswith("/data/2.5/forecast"):
            return FakeResponse(200, {"list": [
                {"dt": self.now + 10800 * i, "main": {"temp": 20, "humidity": 50},
                 "wind": {"speed": 2}, "pop": 0.1} for i in range(40)]})
        if url.endswith("/data/2.5/air_pollution"):
            return FakeResponse(200, {"list": [{"dt": self.now, "main": {"aqi": 4},
                                                "components": {"pm2_5": 50}}]})
        if url.endswith("/data/3.0/onecall"):
            return FakeResponse(401, {"cod": 401, "message": "Please note that using One Call 3.0"})
        if "/search/" in url:
            return FakeResponse(200, {"status": "ok", "data": [
                {"uid": 11765, "aqi": "170", "time": {"vtime": self.data_time},
                 "station": {"name": "Lahore US Embassy", "geo": [31.55, 74.33]}}]})
        if "/map/bounds/" in url:
            return FakeResponse(200, {"status": "ok", "data": [
                {"uid": 11765, "lat": 31.55, "lon": 74.33, "aqi": "170",
                 "station": {"name": "Lahore US Embassy", "time": self.iso}}]})
        if "/feed/" in url:
            iso = self.iso
            return FakeResponse(200, {"status": "ok", "data": {
                "aqi": 170, "idx": 11765,
                "city": {"name": "Lahore US Embassy", "geo": [31.55, 74.33]},
                "iaqi": {"pm25": {"v": 170}, "pm10": {"v": 80}}, "time": {"iso": iso}}})
        raise AssertionError(f"unexpected URL {url}")


def run_all(stale):
    settings = load_config(env={"OPENWEATHER_API_KEY": "k1234", "AQICN_TOKEN": "t1234"})
    http = HttpClient(session=RoutingSession(stale), sleep=lambda s: None, max_retries=0)
    runner = verify.Runner(Redactor(settings.secrets.values()))
    verify.verify_openweather(runner, settings, http)
    verify.verify_aqicn(runner, settings, http, "11765")
    verify.verify_openmeteo(runner, settings, http)
    return settings, runner, {p.name: p for p in runner.probes}


def test_full_run_with_fresh_station(tmp_path):
    settings, runner, by_name = run_all(stale=False)

    assert all(p.status == "pass" for p in runner.probes if p.required), {
        p.name: (p.status, p.error) for p in runner.probes}
    assert by_name["openweather_one_call_uv"].status == "info"
    # All-null UV must be reported as a finding, not a pass.
    assert by_name["openmeteo_archive_uv_index"].status == "info"
    assert by_name["openmeteo_archive_uv_index"].details["non_null"] == 0
    assert by_name["openmeteo_archive_latest_available"].status in ("info", "pass")
    assert by_name["openmeteo_archive_weather"].details["rows"] == 72
    first = by_name["openmeteo_air_quality_first_available_date"].details
    assert first["first_date_with_us_aqi"] == AQ_START.isoformat()
    assert first["first_day_non_null"]["uv_index"]["non_null"] > 0
    rec = by_name["aqicn_fresh_station_available"].details["station"]
    assert rec["uid"] == 11765 and rec["has_pm25"]
    assert by_name["aqicn_geo_feed"].status == "pass"

    verify.write_reports(runner, settings.__class__(
        mode=settings.mode, location=settings.location, secrets=settings.secrets,
        raw={**settings.raw, "paths": {**settings.raw["paths"], "reports": str(tmp_path)}},
        root=Path("/")))
    saved = (tmp_path / "api_verification.json").read_text()
    assert "k1234" not in saved and "t1234" not in saved
    assert json.loads(saved)["probes"]


def test_stale_station_is_never_reported_as_a_pass():
    """Regression test for the live finding: the only Lahore station was ~600+ days stale."""
    _, _, by_name = run_all(stale=True)

    assert by_name["aqicn_candidate_feed"].status == "info"
    assert "NOT a current reading" in by_name["aqicn_candidate_feed"].error
    assert by_name["aqicn_geo_feed"].status == "info"
    assert by_name["aqicn_fresh_station_available"].status == "fail"
    assert "not usable" in by_name["aqicn_fresh_station_available"].error
