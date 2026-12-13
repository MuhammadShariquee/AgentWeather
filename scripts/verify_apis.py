"""Phase 2: verify the three data sources against the LIVE APIs and record what actually happens.

Usage:
    python scripts/verify_apis.py                     # run everything
    python scripts/verify_apis.py --only openmeteo    # openweather | aqicn | openmeteo
    python scripts/verify_apis.py --set-station 11765 # write a verified station UID to config.yaml

Outputs (secret-free): reports/api_verification.json and reports/api_verification.md.
Exit code 0 only if every required probe passed. Probes that cannot run (missing key) are
recorded as "skipped" and count as not passed.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ingestion.aqicn import AqicnClient  # noqa: E402
from src.ingestion.coverage import find_first_available  # noqa: E402
from src.ingestion.http import ApiAuthError, HttpClient  # noqa: E402
from src.ingestion.openmeteo import OpenMeteoClient  # noqa: E402
from src.ingestion.openweather import OpenWeatherClient  # noqa: E402
from src.utils.config import ConfigError, Settings, load_config  # noqa: E402
from src.utils.logging_utils import Redactor, setup_logging  # noqa: E402

DEFAULT_CANDIDATE_STATION = "11765"  # "Lahore US Embassy" per aqicn.org; must be confirmed live
FRESH_MINUTES = 180


@dataclass
class Probe:
    name: str
    required: bool
    status: str = "not_run"  # pass | fail | info | skipped
    details: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    seconds: float = 0.0


class ProbeNote(Exception):  # noqa: N818 - not an error: a finding worth recording
    """Raised by a probe that worked technically but whose result needs a caveat."""

    def __init__(self, message: str, details: dict[str, Any]) -> None:
        super().__init__(message)
        self.details = details


class Runner:
    def __init__(self, redactor: Redactor) -> None:
        self.probes: list[Probe] = []
        self._redactor = redactor

    def run(self, name: str, fn: Callable[[], dict[str, Any]], required: bool = True,
            info_on_auth_error: str | None = None) -> dict[str, Any] | None:
        probe = Probe(name, required)
        started = time.perf_counter()
        result: dict[str, Any] | None = None
        try:
            result = fn()
            probe.status, probe.details = "pass", result
        except ApiAuthError as exc:
            if info_on_auth_error:
                probe.status = "info"
                probe.details = {"interpretation": info_on_auth_error}
            else:
                probe.status = "fail"
            probe.error = self._redactor.scrub(f"{type(exc).__name__}: {exc}")
        except ProbeNote as exc:
            probe.status, probe.details = "info", exc.details
            probe.error = self._redactor.scrub(str(exc))
        except Exception as exc:  # noqa: BLE001 - a probe must never crash the whole run
            probe.status = "fail"
            probe.error = self._redactor.scrub(f"{type(exc).__name__}: {exc}")
        probe.seconds = round(time.perf_counter() - started, 2)
        self.probes.append(probe)
        print(f"  [{probe.status.upper():7}] {name} ({probe.seconds}s)"
              + (f" - {probe.error}" if probe.error else ""))
        return result

    def skip(self, name: str, reason: str, required: bool = True) -> None:
        self.probes.append(Probe(name, required, "skipped", {"reason": reason}))
        print(f"  [SKIPPED] {name} - {reason}")


def minutes_ago(moment: datetime | None) -> float | None:
    return None if moment is None else round((datetime.now(UTC) - moment).total_seconds() / 60, 1)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(a))


def null_report(frame: Any, columns: list[str]) -> dict[str, Any]:
    return {c: {"non_null": int(frame[c].notna().sum()), "total": int(len(frame))}
            for c in columns if c in frame}


# ----------------------------------------------------------------------------- OpenWeather
def verify_openweather(runner: Runner, settings: Settings, http: HttpClient) -> None:
    key = settings.secrets.openweather_api_key
    if not key:
        for name in ("openweather_current", "openweather_forecast"):
            runner.skip(name, "OPENWEATHER_API_KEY not set")
        runner.skip("openweather_one_call_uv", "OPENWEATHER_API_KEY not set", required=False)
        return
    loc = settings.location
    client = OpenWeatherClient(key, loc.latitude, loc.longitude, http)

    def current() -> dict[str, Any]:
        row = client.current()
        return {"age_minutes": minutes_ago(row["timestamp_utc"]),
                "fields": {k: v for k, v in row.items() if k != "timestamp_utc"},
                "timestamp_utc": row["timestamp_utc"].isoformat()}

    def forecast() -> dict[str, Any]:
        rows = client.forecast()
        steps = sorted({int((b["timestamp_utc"] - a["timestamp_utc"]).total_seconds() // 3600)
                        for a, b in zip(rows, rows[1:], strict=False)})
        return {"entries": len(rows), "step_hours": steps,
                "first_utc": rows[0]["timestamp_utc"].isoformat(),
                "last_utc": rows[-1]["timestamp_utc"].isoformat(),
                "rain_probability_present": any(r["rain_probability"] is not None for r in rows),
                "entries_with_rain_key": sum(not r["precip_assumed_zero"] for r in rows)}

    runner.run("openweather_current", current)
    runner.run("openweather_forecast", forecast)
    runner.run("openweather_air_pollution", lambda: {
        k: (v.isoformat() if isinstance(v, datetime) else v)
        for k, v in client.air_pollution().items()}, required=False)
    runner.run(
        "openweather_one_call_uv",
        lambda: {k: (v.isoformat() if isinstance(v, datetime) else v)
                 for k, v in client.one_call_uv().items()},
        required=False,
        info_on_auth_error=("One Call 3.0 rejected this key. If the other OpenWeather probes "
                            "passed, the key is valid but not subscribed to One Call 3.0, so "
                            "live UV index is unavailable from OpenWeather."),
    )


# ----------------------------------------------------------------------------- AQICN
KEYWORDS = ("Lahore", "Pakistan", "Punjab")
WIDE_BOX_DEGREES = 1.0  # about 110 km each way


def verify_aqicn(runner: Runner, settings: Settings, http: HttpClient, candidate: str) -> None:
    token = settings.secrets.aqicn_token
    if not token:
        for name, required in (
            ("aqicn_search", True), ("aqicn_stations_in_bounds", False),
            ("aqicn_geo_feed", False), ("aqicn_city_feed", False),
            ("aqicn_candidate_feed", False), ("aqicn_station_comparison", False),
            ("aqicn_fresh_station_available", True),
        ):
            runner.skip(name, "AQICN_TOKEN not set", required=required)
        return
    loc = settings.location
    client = AqicnClient(token, http)
    pool: dict[str, dict[str, Any]] = {}
    state: dict[str, Any] = {}

    def remember(uid: Any, name: Any, lat: Any = None, lon: Any = None,
                 updated: datetime | None = None) -> None:
        entry = pool.setdefault(str(uid), {"name": name})
        try:
            entry["distance_km"] = round(
                haversine_km(loc.latitude, loc.longitude, float(lat), float(lon)), 1)
        except (TypeError, ValueError):
            pass
        if updated is not None:
            entry["listed_age_minutes"] = minutes_ago(updated)

    def feed_summary(row: dict[str, Any]) -> dict[str, Any]:
        age = minutes_ago(row["timestamp_utc"])
        return {"uid": row["station_uid"], "name": row["station_name"], "aqi": row["aqi"],
                "last_update_utc": row["timestamp_utc"].isoformat(), "age_minutes": age,
                "age_days": None if age is None else round(age / 1440, 1),
                "fresh": age is not None and age <= FRESH_MINUTES,
                "pollutants_reported": [k for k in row if k.startswith("iaqi_")
                                        and row[k] is not None],
                "attributions": row["attributions"]}

    def fresh_or_note(row: dict[str, Any], what: str) -> dict[str, Any]:
        remember(row["station_uid"], row["station_name"], row["station_lat"],
                 row["station_lon"], row["timestamp_utc"])
        summary = feed_summary(row)
        if not summary["fresh"]:
            raise ProbeNote(
                f"{what}: station '{summary['name']}' last updated {summary['age_days']} days "
                f"ago; its aqi={summary['aqi']} is NOT a current reading", summary)
        return summary

    def search() -> dict[str, Any]:
        per_keyword = {}
        for keyword in KEYWORDS:
            hits = client.search(keyword)
            per_keyword[keyword] = len(hits)
            for h in hits:
                geo = h["geo"] or [None, None]
                remember(h["uid"], h["name"], geo[0] if len(geo) > 0 else None,
                         geo[1] if len(geo) > 1 else None, h["last_update_utc"])
        return {"hits_per_keyword": per_keyword, "stations_known": len(pool)}

    def bounds() -> dict[str, Any]:
        d = WIDE_BOX_DEGREES
        items = client.stations_in_bounds(loc.latitude - d, loc.longitude - d,
                                          loc.latitude + d, loc.longitude + d)
        fresh = 0
        for s in items:
            remember(s["uid"], s["name"], s["lat"], s["lon"], s["station_time_utc"])
            age = minutes_ago(s["station_time_utc"])
            fresh += age is not None and age <= FRESH_MINUTES
        return {"box_degrees": d, "stations": len(items), "fresh_within_3h": fresh}

    def candidate_feed() -> dict[str, Any]:
        return fresh_or_note(client.feed_station(candidate), f"candidate @{candidate}")

    def compare() -> dict[str, Any]:
        ranked = sorted(pool.items(), key=lambda kv: kv[1].get("distance_km", 999))[:10]
        table = []
        for uid, meta in ranked:
            try:
                row = client.feed_station(uid)
            except Exception as exc:  # noqa: BLE001
                table.append({"uid": uid, "name": meta["name"], "error": type(exc).__name__})
                continue
            summary = feed_summary(row)
            table.append({**summary, "distance_km": meta.get("distance_km"),
                          "has_pm25": row["iaqi_pm25"] is not None,
                          "n_pollutants": len(summary["pollutants_reported"])})
        usable = [t for t in table if t.get("fresh") and t.get("has_pm25")]
        usable.sort(key=lambda t: (-t["n_pollutants"], t.get("distance_km") or 999))
        state["recommendation"] = usable[0] if usable else None
        state["checked"] = len(table)
        return {"stations_checked": len(table), "table": table,
                "recommendation": state["recommendation"]}

    def fresh_available() -> dict[str, Any]:
        if state.get("recommendation") is None:
            raise RuntimeError(
                f"No AQICN station with a fresh (<= {FRESH_MINUTES} min) PM2.5 reading was found "
                f"among {state.get('checked', 0)} checked. Live AQICN data is not usable for "
                f"{loc.city} with this token/search.")
        return {"station": state["recommendation"]}

    runner.run("aqicn_search", search)
    runner.run("aqicn_stations_in_bounds", bounds, required=False)
    runner.run("aqicn_geo_feed", lambda: fresh_or_note(
        client.feed_geo(loc.latitude, loc.longitude), "nearest station to city centre"),
        required=False)
    runner.run("aqicn_city_feed", lambda: fresh_or_note(
        client.feed_city(loc.city), f"city feed '{loc.city.lower()}'"), required=False)
    pool.setdefault(candidate, {"name": "(configured candidate)"})
    runner.run("aqicn_candidate_feed", candidate_feed, required=False)
    runner.run("aqicn_station_comparison", compare, required=False)
    runner.run("aqicn_fresh_station_available", fresh_available)


# ----------------------------------------------------------------------------- Open-Meteo
def verify_openmeteo(runner: Runner, settings: Settings, http: HttpClient) -> None:
    loc = settings.location
    client = OpenMeteoClient(loc.latitude, loc.longitude, http, chunk_days=3650)
    today = datetime.now(UTC).date()

    def archive() -> dict[str, Any]:
        frame = client.historical_weather(date(2024, 1, 1), date(2024, 1, 3))
        return {"rows": len(frame), "expected": 72,
                "columns": null_report(frame, [c for c in frame.columns
                                               if c not in ("timestamp_utc", "source")])}

    def archive_latest() -> dict[str, Any]:
        frame = client.historical_weather(today - timedelta(days=14), today)
        last = frame.dropna(subset=["temperature_c"])["timestamp_utc"].max()
        now = datetime.now(UTC)
        hours_ahead = round((last - now).total_seconds() / 3600, 1)
        details = {"last_non_null_utc": last.isoformat(), "hours_after_now": hours_ahead}
        if hours_ahead > 0:
            raise ProbeNote(
                "archive returned non-null values for hours that have not happened yet, so its "
                "most recent days are not observation/reanalysis data. End backfills several "
                "days before today", details)
        return {**details, "lag_days": round(-hours_ahead / 24, 1)}

    def archive_uv() -> dict[str, Any]:
        frame = client.historical_weather(date(2024, 6, 1), date(2024, 6, 2), ["uv_index"])
        non_null = int(frame["uv_index"].notna().sum())
        details = {"non_null": non_null, "total": len(frame)}
        if non_null == 0:
            raise ProbeNote("archive accepted uv_index but returned only nulls: no UV history "
                            "here; use the air-quality API's uv_index", details)
        return details

    def air_recent() -> dict[str, Any]:
        frame = client.air_quality(today - timedelta(days=6), today)
        return {"rows": len(frame), "columns": null_report(
            frame, [c for c in frame.columns if c not in ("timestamp_utc", "source")])}

    def aq_coverage() -> dict[str, Any]:
        def has_data(day: date) -> bool:
            return bool(client.air_quality(day, day, ["us_aqi"])["us_aqi"].notna().any())
        first, probes = find_first_available(has_data, date(2013, 1, 1), date(2024, 1, 1))
        out: dict[str, Any] = {
            "first_date_with_us_aqi": first.isoformat() if first else None,
            "requests_used": probes,
            "caveat": "Bisection assumes availability is continuous after the first date; "
                      "Phase 4 must still check for gaps."}
        if first:
            day = client.air_quality(first, first, ["us_aqi", "pm2_5", "uv_index"])
            out["first_day_non_null"] = null_report(day, ["us_aqi", "pm2_5", "uv_index"])
            out["approx_hours_of_history"] = (today - first).days * 24
        return out

    def long_range() -> dict[str, Any]:
        out: dict[str, Any] = {}
        for label, fn in (("archive_365d", lambda: client.historical_weather(
                date(2023, 1, 1), date(2023, 12, 31))),
                          ("air_quality_365d", lambda: client.air_quality(
                              date(2023, 1, 1), date(2023, 12, 31), ["us_aqi"]))):
            started = time.perf_counter()
            try:
                out[label] = {"ok": True, "rows": len(fn()),
                              "seconds": round(time.perf_counter() - started, 1)}
            except Exception as exc:  # noqa: BLE001
                out[label] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return out

    runner.run("openmeteo_archive_weather", archive)
    runner.run("openmeteo_archive_latest_available", archive_latest, required=False)
    runner.run("openmeteo_archive_uv_index", archive_uv, required=False)
    runner.run("openmeteo_air_quality_recent", air_recent)
    runner.run("openmeteo_air_quality_first_available_date", aq_coverage, required=False)
    runner.run("openmeteo_long_range_requests", long_range, required=False)


# ----------------------------------------------------------------------------- output
def write_reports(runner: Runner, settings: Settings) -> None:
    out_dir = settings.path("reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {"run_at_utc": datetime.now(UTC).isoformat(), "city": settings.location.city,
               "probes": [asdict(p) for p in runner.probes]}
    (out_dir / "api_verification.json").write_text(
        json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [f"# API verification - {settings.location.city}", "",
             f"Run at {payload['run_at_utc']} UTC. Generated by `scripts/verify_apis.py`.", "",
             "| Probe | Required | Status | Seconds |", "|---|---|---|---|"]
    lines += [f"| {p.name} | {'yes' if p.required else 'no'} | {p.status} | {p.seconds} |"
              for p in runner.probes]
    for p in runner.probes:
        lines += ["", f"## {p.name} ({p.status})"]
        if p.error:
            lines.append(f"Error: `{p.error}`")
        if p.details:
            lines += ["```json", json.dumps(p.details, indent=2, default=str), "```"]
    (out_dir / "api_verification.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def set_station(settings: Settings, uid: str) -> None:
    path = settings.root / "config.yaml"
    text = path.read_text(encoding="utf-8")
    new_text, count = re.subn(r"^(\s*aqicn_station:\s*)\S+", rf'\g<1>"{uid}"', text, count=1,
                              flags=re.MULTILINE)
    if count != 1:
        raise SystemExit("Could not find 'aqicn_station:' in config.yaml")
    path.write_text(new_text, encoding="utf-8")
    print(f"config.yaml: location.aqicn_station set to {uid}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--only", choices=["openweather", "aqicn", "openmeteo"])
    parser.add_argument("--candidate", default=DEFAULT_CANDIDATE_STATION,
                        help="AQICN station UID to test (default: %(default)s)")
    parser.add_argument("--set-station", metavar="UID",
                        help="write a verified AQICN station UID to config.yaml and exit")
    args = parser.parse_args()

    try:
        settings = load_config()
    except ConfigError as exc:
        print(f"Config error: {exc}")
        return 1
    setup_logging(level="WARNING", secrets=settings.secrets.values())
    if args.set_station:
        set_station(settings, args.set_station)
        return 0

    http = HttpClient.from_settings(settings, max_retries=1)
    runner = Runner(Redactor(settings.secrets.values()))
    print(f"Verifying APIs for {settings.location.city} "
          f"({settings.location.latitude}, {settings.location.longitude})")
    if args.only in (None, "openweather"):
        print("\nOpenWeather"); verify_openweather(runner, settings, http)  # noqa: E702
    if args.only in (None, "aqicn"):
        print("\nAQICN"); verify_aqicn(runner, settings, http, args.candidate)  # noqa: E702
    if args.only in (None, "openmeteo"):
        print("\nOpen-Meteo"); verify_openmeteo(runner, settings, http)  # noqa: E702

    write_reports(runner, settings)
    failed = [p.name for p in runner.probes if p.required and p.status != "pass"]
    print("\nWrote reports/api_verification.json and .md")
    print("ALL REQUIRED PROBES PASSED" if not failed else f"NOT PASSED: {', '.join(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
