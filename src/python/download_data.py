"""Download the raw data used in the project into data/raw/.

Sources
-------
* Bluebikes monthly trip histories (public S3 bucket behind https://bluebikes.com/system-data).
  We use September 2026 (training) and October 2026 (testing).
* Bluebikes GBFS live feed: station_information (capacity, coordinates, region),
  station_status (bikes currently docked, used to estimate the fleet size) and system_regions.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
S3 = "https://s3.amazonaws.com/hubway-data"
GBFS = "https://gbfs.lyft.com/gbfs/1.1/bos/en"
MONTHS = ["202609", "202610"]


def fetch_month(month: str) -> None:
    target = RAW / f"{month}-bluebikes-tripdata.csv"
    if target.exists():
        print(f"{target.name} already present")
        return
    # The bucket stores most months as .zip, but some months are a bare .csv.
    for suffix in (".zip", ".csv.zip", ".csv"):
        url = f"{S3}/{month}-bluebikes-tripdata{suffix}"
        r = requests.get(url, timeout=300)
        if r.status_code != 200:
            continue
        if suffix.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                name = [n for n in z.namelist() if n.endswith(".csv") and not n.startswith("__MACOSX")][0]
                target.write_bytes(z.read(name))
        else:
            target.write_bytes(r.content)
        print(f"downloaded {url}")
        return
    raise RuntimeError(f"could not download trips for {month}")


def fetch_gbfs() -> None:
    for feed in ("station_information", "station_status", "system_regions"):
        r = requests.get(f"{GBFS}/{feed}.json", timeout=60)
        r.raise_for_status()
        (RAW / f"gbfs_{feed}.json").write_bytes(r.content)
        print(f"downloaded GBFS {feed}")


def fetch_archived_station_information() -> None:
    """GBFS has no history, and about 35 seasonal stations are removed every winter.
    The Internet Archive kept a copy of station_information from 18 Aug 2026, which lists the
    stations (and capacities) that were operating during our September-October study period."""
    target = RAW / "gbfs_station_information_20260818.json"
    if target.exists():
        return
    url = ("http://web.archive.org/web/20260818012227id_/"
           "https://gbfs.lyft.com/gbfs/1.1/bos/en/station_information.json")
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    target.write_bytes(r.content)
    print("downloaded archived station_information (2026-08-18)")


if __name__ == "__main__":
    RAW.mkdir(parents=True, exist_ok=True)
    for m in MONTHS:
        fetch_month(m)
    # The station_status snapshot is used to estimate the fleet size. Keep the first snapshot
    # (taken around midnight, when nearly every bike is docked) unless it is missing.
    if not (RAW / "gbfs_station_status.json").exists():
        fetch_gbfs()
    else:
        print("GBFS snapshot already present (delete data/raw/gbfs_*.json to refresh)")
    fetch_archived_station_information()
