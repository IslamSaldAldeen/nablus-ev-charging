"""Download OpenStreetMap layers (roads, points of interest) for Palestine from the
Humanitarian OpenStreetMap Team (HOT) exports on HDX (weekly updates, ODbL licence).

We use HOT/HDX instead of the Overpass API because Overpass is often slow or refuses
connections; HOT files are plain GeoParquet downloads.
"""
from __future__ import annotations
import sys
from pathlib import Path
import io
import geopandas as gpd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from nablus_ev.config import CFG, path  # noqa: E402

SETTINGS = CFG["downloads"]["osm"]
BBOX = tuple(SETTINGS["box"])


def main() -> None:
    for name, ds in SETTINGS["datasets"].items():
        meta = requests.get(SETTINGS["url"], params={"id": ds}, timeout=60).json()["result"]
        res = next(r for r in meta["resources"] if r.get("format") == "GeoParquet")
        print(f"{name}: {res['name']} (updated {meta['metadata_modified'][:10]})")
        content = requests.get(res["url"], timeout=900).content
        gdf = gpd.read_parquet(io.BytesIO(content), bbox=BBOX)
        path(name).parent.mkdir(parents=True, exist_ok=True)
        gdf.to_parquet(path(name))
        print(f"  {len(gdf)} features inside {BBOX}")
        path(name).with_suffix(".meta.txt").write_text(
            f"source: https://data.humdata.org/dataset/{ds}\nupdated: {meta['metadata_modified']}\nlicence: ODbL\n",
            encoding="utf-8")
        


if __name__ == "__main__":
    main()
