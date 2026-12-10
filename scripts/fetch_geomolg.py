"""Download GeoMOLG layers for the study area (run once; results go to data/raw/geomolg/).

GeoMOLG has no download button, but its public web viewer (Geocortex) proxies ArcGIS REST
MapServer queries. Notes learned the hard way:
  * only f=json works (no geojson) and at most 2000 records per request -> paginate;
  * the site's firewall blocks `where=1=1` and dotted field names (Table.Field) and can
    ban your IP for ~20 minutes -> use `OBJECTID>0`, plain field names, or an envelope;
  * send requests one by one (no parallel downloads).
"""
from __future__ import annotations
import json, sys, time
from pathlib import Path
import requests

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"
# Nablus city + 14 adjacent communities with an approved master plan on GeoMOLG
STUDY_COMMUNITIES = ["نابلس", "مدينة نابلس", "صرة", "بيت وزن", "صرة وبيت وزن", "زواتا", "اجنسنيا",
                     "اجنسنيا و زواتا", "بيت ايبا", "عصيرة الشمالية", "عزموط", "سالم", "دير الحطب",
                     "روجيب", "بيت فوريك", "عراق بورين", "بورين", "تل"]

BASE = "https://geomolg.ps/Geocortex/Essentials/REST/sites/A3/map/mapservices/{sid}/rest/services/x/MapServer/{lyr}/query"
OUT = RAW / "geomolg"
# Envelope around Nablus and its suburbs in Palestine 1923 Grid (EPSG:28191)
ENVELOPE = {"xmin": 160000, "ymin": 170000, "xmax": 190000, "ymax": 190000, "spatialReference": {"wkid": 28191}}

LAYERS = {
    # name: (service id, layer id, where, outFields)
    "master_plans": (268, 1, "OBJECTID>0", "OBJECTID,LandUse_Arabic,CommunityName_Arabic,GovernorateName_Arabic,ApprovalYear,Status_Arabic,Type_Arabic"),
    "communities": (146, 0, None, "*"),
    "substations": (151, 0, None, "*"),
}


def query_all(sid: int, lyr: int, where: str | None, out_fields: str) -> dict:
    url = BASE.format(sid=sid, lyr=lyr)
    result, offset = None, 0
    while True:
        params = {"geometry": json.dumps(ENVELOPE), "geometryType": "esriGeometryEnvelope",
                  "spatialRel": "esriSpatialRelIntersects", "outFields": out_fields, "f": "json"}
        if where:  # paginated query (needs a where + orderBy on this server)
            params.update(where=where, orderByFields="OBJECTID", resultOffset=offset, resultRecordCount=1000)
        # joined layers (e.g. 146) return 0 rows when resultOffset is sent -> plain envelope query
        for attempt in range(5):
            try:
                r = requests.get(url, params=params, timeout=240)
                if not r.text.startswith("{"):
                    raise RuntimeError("GeoMOLG firewall/HTML response (wait ~20 min and retry)")
                data = r.json()
                break
            except Exception as e:  # noqa: BLE001
                print(f"  retry {attempt + 1}: {e}")
                time.sleep(5 * (attempt + 1))
        else:
            raise SystemExit(f"Failed to download service {sid}/{lyr}")
        if "error" in data:
            raise SystemExit(f"GeoMOLG error: {data['error']}")
        if result is None:
            result = data
        else:
            result["features"] += data["features"]
        print(f"  {sid}/{lyr}: +{len(data['features'])} (total {len(result['features'])})")
        if not data.get("exceededTransferLimit"):
            return result
        offset += len(data["features"])
        time.sleep(1)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    only = sys.argv[1:]  # optional: names of layers to download
    for name, (sid, lyr, where, fields) in LAYERS.items():
        if only and name not in only:
            continue
        print(f"Downloading {name} ...")
        data = query_all(sid, lyr, where, fields)
        if name == "master_plans":
            data["features"] = [f for f in data["features"]
                                if f["attributes"].get("CommunityName_Arabic") in STUDY_COMMUNITIES]
        (OUT / f"{name}.esrijson").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print(f"  saved {len(data['features'])} features -> {OUT / (name + '.esrijson')}")


if __name__ == "__main__":
    main()
