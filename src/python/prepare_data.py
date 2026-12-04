"""Clean the raw Bluebikes data and write the model inputs to data/processed/.

Outputs
-------
stations.csv  one row per station used in the study (1-based idx for Julia), with capacity,
              coordinates and municipality.
trips.csv     one row per kept trip: start/end station idx and start/end time in seconds after
              2026-09-01 04:00 (the start of service day 1).
days.csv      one row per service day (04:00 to 03:59): date, day type, train/test split.
data_summary.csv  counts used in the report (trips kept and dropped, docks, fleet estimate).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed"
RESULTS = ROOT / "results"

T0 = pd.Timestamp("2026-09-01 04:00:00")          # start of service day 1
HOLIDAYS = {pd.Timestamp("2026-09-07").date(),     # Labor Day
            pd.Timestamp("2026-10-12").date()}     # Indigenous Peoples' Day
TRAIN_DAYS = range(1, 31)                          # Sep 1 - Sep 30
TEST_DAYS = range(31, 61)                          # Oct 1 - Oct 30 (Oct 31 is cut off at midnight)


def load_json(name: str) -> dict:
    with open(RAW / name, encoding="utf-8") as f:
        return json.load(f)


def build_stations() -> pd.DataFrame:
    regions = pd.DataFrame(load_json("gbfs_system_regions.json")["data"]["regions"])
    region_name = dict(zip(regions.region_id, regions.name))
    cols = ["short_name", "name", "lat", "lon", "capacity", "region_id"]
    aug = pd.DataFrame(load_json("gbfs_station_information_20260818.json")["data"]["stations"])[cols]
    dec = pd.DataFrame(load_json("gbfs_station_information.json")["data"]["stations"])[cols]
    # Use the August snapshot (closest to the study period); add stations opened after it.
    st = pd.concat([aug, dec[~dec.short_name.isin(aug.short_name)]], ignore_index=True)
    st["region"] = st.region_id.map(region_name)
    # About 40 stations have no region in the feed; give them the region of the nearest station.
    known = st[st.region.notna()]
    for i in st.index[st.region.isna()]:
        d2 = (known.lat - st.at[i, "lat"]) ** 2 + (known.lon - st.at[i, "lon"]) ** 2
        st.at[i, "region"] = known.region[d2.idxmin()]
    return st.drop(columns="region_id")


def load_trips() -> pd.DataFrame:
    frames = []
    for month in ("202609", "202610"):
        t = pd.read_csv(RAW / f"{month}-bluebikes-tripdata.csv",
                        usecols=["started_at", "ended_at", "start_station_id", "end_station_id"],
                        dtype={"start_station_id": str, "end_station_id": str})
        frames.append(t)
    t = pd.concat(frames, ignore_index=True)
    t["started_at"] = pd.to_datetime(t.started_at, format="mixed")
    t["ended_at"] = pd.to_datetime(t.ended_at, format="mixed")
    return t


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    stations = build_stations()
    trips = load_trips()
    summary = {"trips_raw": len(trips)}

    # Keep the study window: service days 1..60 (Sep 1 04:00 to Oct 31 04:00).
    t_end_window = T0 + pd.Timedelta(days=60)
    trips = trips[(trips.started_at >= T0) & (trips.started_at < t_end_window)]
    summary["trips_in_window"] = len(trips)

    dur = (trips.ended_at - trips.started_at).dt.total_seconds()
    ok_dur = (dur >= 60) & (dur <= 24 * 3600)
    summary["dropped_duration"] = int((~ok_dur).sum())
    trips = trips[ok_dur]

    missing = trips.start_station_id.isna() | trips.end_station_id.isna()
    summary["dropped_missing_station"] = int(missing.sum())
    trips = trips[~missing]

    known = set(stations.short_name)
    matched = trips.start_station_id.isin(known) & trips.end_station_id.isin(known)
    summary["dropped_unmatched_station"] = int((~matched).sum())
    trips = trips[matched].copy()
    summary["trips_kept"] = len(trips)

    # Keep only stations that are used in the study window, and number them 1..N for Julia.
    used = set(trips.start_station_id) | set(trips.end_station_id)
    stations = stations[stations.short_name.isin(used)].sort_values("short_name").reset_index(drop=True)
    stations.insert(0, "idx", np.arange(1, len(stations) + 1))
    idx = dict(zip(stations.short_name, stations.idx))

    out = pd.DataFrame({
        "start_idx": trips.start_station_id.map(idx).astype(int),
        "end_idx": trips.end_station_id.map(idx).astype(int),
        "t_start": ((trips.started_at - T0).dt.total_seconds()).round().astype(int),
        "t_end": ((trips.ended_at - T0).dt.total_seconds()).round().astype(int),
    }).sort_values("t_start").reset_index(drop=True)
    out.to_csv(OUT / "trips.csv", index=False)

    # Service-day calendar.
    days = pd.DataFrame({"day": np.arange(1, 61)})
    days["date"] = [(T0 + pd.Timedelta(days=d - 1)).date() for d in days.day]
    days["dow"] = [pd.Timestamp(d).day_name() for d in days.date]
    weekend = days.dow.isin(["Saturday", "Sunday"]) | days.date.isin(HOLIDAYS)
    days["daytype"] = np.where(weekend, 2, 1)            # 1 = weekday, 2 = weekend or holiday
    days["split"] = np.where(days.day.isin(TRAIN_DAYS), "train", "test")
    day_of_trip = out.t_start // 86400 + 1
    days["trips"] = days.day.map(day_of_trip.value_counts()).fillna(0).astype(int)
    days.to_csv(OUT / "days.csv", index=False)

    stations[["idx", "short_name", "name", "lat", "lon", "capacity", "region"]].to_csv(
        OUT / "stations.csv", index=False)

    # Fleet estimate: bikes docked (available + disabled) in the midnight GBFS snapshot.
    status = pd.DataFrame(load_json("gbfs_station_status.json")["data"]["stations"])
    summary["fleet_snapshot_bikes_docked"] = int(status.num_bikes_available.sum() + status.num_bikes_disabled.sum())
    summary["fleet_snapshot_ebikes"] = int(status.num_ebikes_available.sum())
    summary["stations"] = len(stations)
    summary["docks_total"] = int(stations.capacity.sum())
    summary["train_trips"] = int(days.loc[days.split == "train", "trips"].sum())
    summary["test_trips"] = int(days.loc[days.split == "test", "trips"].sum())
    summary["train_weekdays"] = int(((days.split == "train") & (days.daytype == 1)).sum())
    summary["train_weekend_days"] = int(((days.split == "train") & (days.daytype == 2)).sum())
    summary["test_weekdays"] = int(((days.split == "test") & (days.daytype == 1)).sum())
    summary["test_weekend_days"] = int(((days.split == "test") & (days.daytype == 2)).sum())
    pd.Series(summary).to_csv(RESULTS / "data_summary.csv", header=["value"], index_label="quantity")
    for k, v in summary.items():
        print(f"{k:32s} {v}")
    print(stations.region.value_counts().to_string())


if __name__ == "__main__":
    main()
