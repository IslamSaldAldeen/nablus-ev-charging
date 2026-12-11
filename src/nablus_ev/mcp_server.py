"""MCP server: the analysis and the regulations search as tools for an AI model.

Run alone (for any MCP client):  .venv\\Scripts\\python src\\nablus_ev\\mcp_server.py
The agent (agent.py) starts it by itself.
"""

import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

import geopandas as gpd
import pandas as pd
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from shapely.geometry import Point

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nablus_ev import mcda, rag  # noqa: E402
from nablus_ev.config import COMMUNITIES, CRS_GEO, CRS_METRIC, RAW, load_config  # noqa: E402

mcp = FastMCP("nablus-ev")

# kind -> (OSM column, value); chargers have their own layer
KINDS = {
    "fuel": ("amenity", "fuel"),
    "parking": ("amenity", "parking"),
    "mall": ("shop", "mall"),
    "supermarket": ("shop", "supermarket"),
    "university": ("amenity", "university"),
    "hospital": ("amenity", "hospital"),
    "school": ("amenity", "school"),
    "mosque_or_church": ("amenity", "place_of_worship"),
    "restaurant": ("amenity", "restaurant"),
    "pharmacy": ("amenity", "pharmacy"),
    "bank": ("amenity", "bank"),
    "bus_station": ("amenity", "bus_station"),
}
Kind = Literal[
    "ev_charger", "fuel", "parking", "mall", "supermarket", "university", "hospital",
    "school", "mosque_or_church", "restaurant", "pharmacy", "bank", "bus_station",
]
OSM_NOTE = "من OpenStreetMap، وتغطيته في نابلس ناقصة، فالعدد الحقيقي قد يكون أكبر"
OSM_NOTE_EN = "From OpenStreetMap, which is incomplete in Nablus, so the real number may be higher"


@lru_cache
def layer(name):
    return mcda.read(name)


@lru_cache
def config():
    return load_config()


def places(kind):
    if kind == "ev_charger":
        return layer("chargers")
    column, value = KINDS[kind]
    pois = layer("pois")
    return pois[pois[column] == value]


def best_name(row):
    for column in ("name_ar", "name", "name_en"):
        value = row.get(column)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "بدون اسم"


def lat_lon(point):
    p = gpd.GeoSeries([point], crs=CRS_METRIC).to_crs(CRS_GEO).iloc[0]
    return round(p.y, 5), round(p.x, 5)


def street_near(point, limit=100):
    roads = layer("roads")
    roads = roads[roads["name"].notna() | roads["name_ar"].notna()]
    distance = roads.distance(point)
    if distance.min() > limit:
        return None
    return best_name(roads.loc[distance.idxmin()])


def locate(place, lat, lon):
    """A point from coordinates, or from a place name known to OpenStreetMap."""
    if lat is not None and lon is not None:
        point = gpd.GeoSeries([Point(lon, lat)], crs=CRS_GEO).to_crs(CRS_METRIC).iloc[0]
        return point, f"{lat}, {lon}"
    if not place:
        raise ToolError("أعطِ اسم مكان أو إحداثيات lat و lon")
    wanted = rag.normalise(place).split()
    for name in ("pois", "roads", "chargers"):
        table = layer(name)
        names = table.reindex(columns=["name_ar", "name", "name_en"]).astype(object)
        text = names.where(names.notna(), "").agg(" ".join, axis=1).map(rag.normalise).str.lower()
        hits = table[text.map(lambda t: all(w.lower() in t for w in wanted))]
        if len(hits):
            # The shortest name is the closest to what was asked. A street has many
            # segments with the same name: take the one nearest to the middle.
            length = text[hits.index].str.len()
            hits = hits[length == length.min()]
            middle = hits.geometry.union_all().centroid
            row = hits.loc[hits.distance(middle).idxmin()]
            return row.geometry.centroid, best_name(row)
    raise ToolError(f"لم أجد مكانًا باسم '{place}'. جرّب اسمًا آخر أو أعطِ الإحداثيات")


def describe_sites(sites):
    rows = []
    for site in sites.itertuples():
        rows.append({
            "rank": site.rank,
            "score_percent": round(site.score * 100),
            "street": street_near(site.geometry),
            "community": site.community,
            "landuse": site.landuse,
            "meters_to_nearest_charger": round(site.dist_charger_m),
            "lat": site.lat,
            "lon": site.lon,
        })
    return rows


def labels():
    return {name: config()["weights"][name]["label"] for name in mcda.CRITERIA}


def arabic_town(name):
    """Arabic name of a study town, also when it was given in English."""
    towns = pd.read_csv(RAW / "pcbs_population_2017.csv", encoding="utf-8-sig")
    letters = towns["name_en"].str.lower().str.replace("'", "")
    match = towns.loc[letters == name.strip().lower().replace("'", ""), "name_ar"]
    return match.iloc[0] if len(match) else name


@mcp.tool
def top_sites(n: int = 5, min_spacing_m: int = 500) -> dict:
    """Best locations for NEW electric-vehicle chargers, ranked by the suitability analysis.
    Use for questions such as: أفضل المواقع، وين نحط شاحن، أنسب مكان."""
    n = max(1, min(n, 20))
    sites = mcda.top_sites(layer("mcda_grid"), n, max(0, min_spacing_m))
    return {"sites": describe_sites(sites), "note": "كل موقع مربع 100 متر ويحتاج زيارة ميدانية",
            "note_en": "Each site is a 100 m square and needs a field visit"}


@mcp.tool
def score_location(place: str | None = None, lat: float | None = None, lon: float | None = None) -> dict:
    """Suitability of ONE location for a charger, with the score of each criterion.
    Give a place or street name in Arabic (place), or coordinates (lat, lon)."""
    point, name = locate(place, lat, lon)
    grid = layer("mcda_grid")
    distance = grid.distance(point)
    if distance.min() > config()["mcda"]["cell_m"]:
        return {"place": name, "inside_study_area": False,
                "message": "الموقع خارج حدود المخططات الهيكلية المدروسة"}
    cell = grid.loc[distance.idxmin()]
    return {
        "place": name,
        "inside_study_area": True,
        "score_percent": round(cell["score"] * 100),
        "better_than_percent_of_area": round(float((grid["score"] < cell["score"]).mean()) * 100),
        "excluded": bool(cell["excluded"]),
        "community": cell["community"],
        "landuse": cell["landuse"],
        "criteria_scores": {label: f"{cell[f'c_{c}'] * 100:.0f}%" for c, label in labels().items()},
        "meters_to_main_road": round(cell["dist_road_m"]),
        "meters_to_nearest_charger": round(cell["dist_charger_m"]),
        "fuel_station_nearby": bool(cell["fuel_nearby"]),
        "lat": cell["lat"],
        "lon": cell["lon"],
    }


@mcp.tool
def count_features(kind: Kind, community: str | None = None) -> dict:
    """COUNT places: only for "how many" questions (كم، عدد). kind: ev_charger = existing charging stations,
    fuel = كازيات, parking = مواقف, mall, hospital, ... Optional community, e.g. نابلس or بيت فوريك."""
    landuse = layer("landuse")
    if community:
        community = arabic_town(community)
        landuse = landuse[landuse["community"].map(rag.normalise) == rag.normalise(community)]
        if landuse.empty:
            raise ToolError(f"'{community}' ليست من البلدات المدروسة: {'، '.join(COMMUNITIES)}. "
                            "أو اترك community فارغًا لكل المنطقة")
    found = gpd.sjoin(places(kind), landuse[["geometry"]], predicate="intersects")
    result = {"kind": kind, "where": community or "كل منطقة الدراسة", "count": int(found.index.nunique())}
    if kind != "ev_charger":
        result |= {"note": OSM_NOTE, "note_en": OSM_NOTE_EN}
    return result


@mcp.tool
def nearest(kind: Kind, place: str | None = None, lat: float | None = None, lon: float | None = None) -> dict:
    """The nearest place of one kind (e.g. the nearest ev_charger or fuel station) to a location,
    given by place name in Arabic or by coordinates. Straight-line distance."""
    point, name = locate(place, lat, lon)
    candidates = places(kind)
    distance = candidates.distance(point)
    if place and kind != "ev_charger":  # "the nearest hospital to this hospital" is another one
        distance = distance[distance > 1]
    found = candidates.loc[distance.idxmin()]
    found_lat, found_lon = lat_lon(found.geometry)
    return {"from": name, "kind": kind, "name": best_name(found),
            "meters": round(distance.min()), "lat": found_lat, "lon": found_lon}


@mcp.tool
def list_existing_chargers() -> dict:
    """The public EV chargers that ALREADY exist in Nablus today, with their locations."""
    rows = [{"name": c.name_ar, "lat": c.lat, "lon": c.lon} for c in layer("chargers").itertuples()]
    return {"count": len(rows), "chargers": rows}


@mcp.tool
def run_mcda(
    road_access: float | None = None, attractors: float | None = None,
    landuse: float | None = None, population: float | None = None,
    coverage_gap: float | None = None, grid_power: float | None = None, n: int = 5,
) -> dict:
    """Repeat the analysis with DIFFERENT weights (what if?). Give only the weights to change, as
    percentages 0-100: road_access = الشوارع, attractors = المحلات والخدمات, landuse = نوع الأرض,
    population = السكان, coverage_gap = البعد عن الشواحن, grid_power = الكهرباء."""
    weights = {k: v * 100 for k, v in mcda.default_weights(config()).items()}
    given = {"road_access": road_access, "attractors": attractors, "landuse": landuse,
             "population": population, "coverage_gap": coverage_gap, "grid_power": grid_power}
    given = {k: v for k, v in given.items() if v is not None}
    if not given:
        raise ToolError("أعطِ وزنًا واحدًا على الأقل لتغييره")
    weights |= given
    old = mcda.top_sites(layer("mcda_grid"), max(1, min(n, 20)), config()["mcda"]["min_spacing_m"])
    grid = layer("mcda_grid").copy()
    try:
        grid["score"] = mcda.score(grid, weights)
    except ValueError as err:
        raise ToolError(str(err)) from err
    sites = mcda.top_sites(grid, max(1, min(n, 20)), config()["mcda"]["min_spacing_m"])
    total = sum(weights.values())
    return {
        "weights_percent": {labels()[k]: round(v / total * 100) for k, v in weights.items()},
        "sites": describe_sites(sites),
        "sites_also_in_original_result": len(set(sites["cell_id"]) & set(old["cell_id"])),
    }


@mcp.tool
def search_regulations(question: str) -> dict:
    """Search Palestinian LAWS and REGULATIONS: permits and licences (ترخيص، تصريح), safety distances,
    the hazard zone (منطقة الخطورة), required documents, penalties, powers of municipalities.
    Use for every "is it allowed / required" question: بقدر، مسموح، ممنوع، هل يجوز، لازم، شو الشروط."""
    result = rag.search(question, config())
    result["passages"] = [
        {"number": i, "citation": p["citation"], "text": p["text"], "score": p["score"]}
        for i, p in enumerate(result["passages"], 1)
    ]
    return result


@mcp.tool
def study_area_info() -> dict:
    """General facts about the study: area, towns, population, and the criteria weights used."""
    people = pd.read_csv(RAW / "pcbs_population_2017.csv", encoding="utf-8-sig")
    towns = people[people["type"] == "community"]
    grid = layer("mcda_grid")
    return {
        "area_km2": round(float(layer("study_area").area.sum()) / 1e6, 1),
        "total_population_2017": int(people["population_2017"].sum()),
        "population_2017_by_town": dict(zip(towns["name_ar"], towns["population_2017"].tolist())),
        "refugee_camps_population_2017": int(people.loc[people["type"] == "camp", "population_2017"].sum()),
        "existing_chargers": len(layer("chargers")),
        "cells_100m": len(grid),
        "excluded_cells": int(grid["excluded"].sum()),
        "weights_percent": {v["label"]: round(v["value"] * 100) for v in config()["weights"].values()},
    }


if __name__ == "__main__":
    mcp.run(show_banner=False, log_level="ERROR")
