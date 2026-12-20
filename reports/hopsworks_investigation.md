# Hopsworks hourly-ingestion failures: evidence and plan

Status labels: **CONFIRMED** (seen in logs, public GitHub pages or the installed client source),
**HYPOTHESIS** (plausible, not proven), **UNKNOWN**.

## 1. What the public GitHub Actions page shows (25 most recent runs, #5 to #29)

| Result | Runs | Duration |
|---|---|---|
| success | 8, 17, 20, 22, 25, 29 | 13m10s to 14m43s |
| failed | 6, 9-15, 18, 19, 21, 23, 24, 26-28 | 2m09s to 8m33s (mostly 2m26s or about 4m15s to 4m40s) |
| cancelled | 5, 7, 16 | 15m18s to 15m55s |

- **CONFIRMED** (annotation on run 16): "The job has exceeded the maximum execution time of 15m0s".
  The 3 cancelled runs are timeouts, not Hopsworks errors.
- **CONFIRMED** (annotation on run 28): "Process completed with exit code 1".
- **CONFIRMED**: 6 of these 25 runs succeeded (not 1). Runs 1 to 4 are not visible on that page.
- Successful runs take 13 to 14.7 minutes: **very close to the 15-minute limit**. The pipeline writes
  about 6 tables one after another and every HUDI write is a separate remote job of about 110 s
  (measured: 108.9 s in `check_hopsworks.py`). **HYPOTHESIS**: that sum explains the duration.
- Failed runs end after about one or two job durations, so the failure is in the **first or second
  Hopsworks job** of a run (the two Open-Meteo raw tables). **HYPOTHESIS** from timing only.

## 2. Hudi failure (from the Hopsworks driver log, execution 329118)

`HoodieUpsertException ... bucketType UPDATE ... ArrayIndexOutOfBoundsException: Index 9 out of bounds
for length 7 at HoodieMetadataPayload.getInsertValue()`, while committing to the `column_stats` metadata
partition of `aw_raw_openmeteo_air_quality_2` (and similarly the weather group).

- **CONFIRMED**: the failure is inside Hopsworks' remote Hudi job, not in Python code, API keys or Actions.
- **CONFIRMED**: the same feature groups succeeded in 6 full runs, so the failure is **intermittent**.
  The earlier guess "every second commit fails" is **contradicted** by this.
- **HYPOTHESIS**: Hudi metadata records written by different Hudi versions or schema versions
  (a 7-field record read with a 9-field layout) inside the metadata table, for example after the
  v1 to v2 migration or a Hopsworks backend upgrade. Not provable from outside Hopsworks.
- **UNKNOWN**: Hopsworks server and Hudi versions, and whether this is a known bug. Needs Hopsworks.

## 3. Client behaviour verified in the installed `hsfs`/`hopsworks` 5.2.5 source

- **CONFIRMED**: for `time_travel_format == "DELTA"` and offline storage, `_save_dataframe` writes directly
  from Python through `DeltaEngine._save_delta_fg` (delta-rs). No remote job, no Hudi.
- **CONFIRMED**: for HUDI the client falls through to `_legacy_save_dataframe`: remote ingestion job.
- **CONFIRMED**: `hopsworks[python]==5.2.5` (already in `requirements-ingest.txt`) installs `hops-deltalake`
  (checked on Linux/Python 3.12).
- **CONFIRMED** (docstring of `_wait_until_finished`): with `wait_for_job=True` a failed execution raises
  `JobExecutionException`. So a failed remote job DOES fail the workflow today. Do **not** switch to
  `wait_for_job=False` without a separate check that the remote jobs succeeded.
- **UNKNOWN**: whether the direct DELTA write can reach your Hopsworks.ai offline storage from GitHub
  Actions (it builds credentials from the feature group's storage connector). Only a real run answers this.

## 4. Controlled plan (one change at a time; production keeps running unchanged meanwhile)

**Change 1 (this patch, no production risk):** `scripts/check_hopsworks.py` runs N commits (each = one
updated row + one new row) on a disposable `aw_connection_test_<format>` group, verifies row counts AND
updated values, prints the Hopsworks job log of a failed HUDI commit, and writes a step summary.
Workflow `hopsworks_check.yml` runs it on Linux. Two behaviour-preserving code tweaks: precombine
handling applies only to HUDI tables, and `HOPSWORKS_TIME_TRAVEL_FORMAT` / `HOPSWORKS_FG_VERSION` can
override the config. The production workflow is not modified.

**Experiments (Actions tab > Hopsworks check > Run workflow):**
- E1: DELTA, 4 commits.   E2: HUDI, 4 commits (fresh disposable group, same Linux environment).

| E1 (DELTA) | E2 (HUDI) | Meaning | Next change |
|---|---|---|---|
| pass | any | direct Delta writes work | **Change 2**: production to new version (v3) with DELTA via repository variables, copy v2 data over, keep v2 untouched |
| fail | pass | DELTA blocked (read the error); fresh HUDI group is healthy | new HUDI version (v3) to rule out stale metadata of v2 |
| fail | fail | platform-level problem | Hopsworks support ticket + decide fallback storage |

**Change 3 (independent of Hudi):** the 15-minute timeout and 6 sequential writes. Options once the
write path is chosen: raise the timeout, drop the redundant `observations_hourly` write, and read
history before writing (so no read-after-write is needed).

**Success criteria:** at least 6 consecutive hourly runs green, each with updated rows visible in
read-back, no Hudi exception, and runs finishing well under the timeout.
