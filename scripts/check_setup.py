"""Phase 1 sanity check: config loads, folders exist, data dir is writable.

Usage:  python scripts/check_setup.py
Exit code is non-zero if a required check fails. Missing API keys are reported but are
not failures in Phase 1 (they are needed from Phase 2 onward).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.utils.config import ConfigError, load_config  # noqa: E402
from src.utils.logging_utils import get_logger, setup_logging  # noqa: E402

REQUIRED_DIRS = [
    "app/dashboard", "src/ingestion", "src/features", "src/backfill", "src/eda",
    "src/models", "src/forecasting", "src/agents", "src/storage", "src/monitoring",
    "src/utils", "configs", "data/raw", "data/processed", "data/synthetic", "models",
    "notebooks", "reports", "scripts", "tests", ".github/workflows",
]


def main() -> int:
    if sys.version_info < (3, 11):  # noqa: UP036 (friendly message on older Pythons)
        print(f"FAIL  Python 3.11+ required, found {sys.version.split()[0]}")
        return 1
    print(f"OK    Python {sys.version.split()[0]}")

    try:
        settings = load_config()
    except ConfigError as exc:
        print(f"FAIL  config: {exc}")
        return 1
    loc = settings.location
    print(f"OK    config loaded | mode={settings.mode} | {loc.city}, {loc.country} "
          f"({loc.latitude}, {loc.longitude}) tz={loc.timezone}")

    setup_logging(
        level=settings.get("logging.level", "INFO"),
        json_logs=bool(settings.get("logging.json", False)),
        secrets=settings.secrets.values(),
    )
    get_logger("check_setup").info("logging initialised")

    ok = True
    for rel in REQUIRED_DIRS:
        if not (settings.root / rel).is_dir():
            print(f"FAIL  missing directory: {rel}")
            ok = False
    if ok:
        print(f"OK    all {len(REQUIRED_DIRS)} project directories exist")

    probe = settings.path("data_raw") / ".write_test"
    try:
        probe.write_text("ok")
        probe.unlink()
        print("OK    data/raw is writable")
    except OSError as exc:
        print(f"FAIL  data/raw not writable: {exc}")
        ok = False

    print("\nCredentials (needed from Phase 2 onward):")
    for name, present in settings.secrets.available().items():
        print(f"  {'set    ' if present else 'MISSING'}  {name}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
