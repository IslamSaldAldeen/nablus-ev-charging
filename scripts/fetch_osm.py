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

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"
# lon/lat box around Nablus + suburbs (keeps the files small)
BBOX = (35.15, 32.15, 35.35, 32.30)

HDX_API = "https://data.humdata.org/api/3/action/package_show"
DATASETS = {"roads": "hotosm_pse_roads", "poi": "hotosm_pse_points_of_interest"}


def main() -> None:
    out = RAW / "osm"
    out.mkdir(parents=True, exist_ok=True)
    for name, ds in DATASETS.items():
        meta = requests.get(HDX_API, params={"id": ds}, timeout=60).json()["result"]
        res = next(r for r in meta["resources"] if r.get("format") == "GeoParquet")
        print(f"{name}: {res['name']} (updated {meta['metadata_modified'][:10]})")
        content = requests.get(res["url"], timeout=900).content
        gdf = gpd.read_parquet(io.BytesIO(content), bbox=BBOX)
        gdf.to_parquet(out / f"{name}_nablus.parquet")
        print(f"  {len(gdf)} features inside {BBOX}")
        (out / f"{name}_nablus.meta.txt").write_text(
            f"source: https://data.humdata.org/dataset/{ds}\nupdated: {meta['metadata_modified']}\nlicence: ODbL\n",
            encoding="utf-8")
        


if __name__ == "__main__":
    main()
