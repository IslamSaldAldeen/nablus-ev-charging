"""MCP server: the analysis and the regulations search as tools for an AI model.

Run alone (for any MCP client):  .venv\\Scripts\\python src\\nablus_ev\\mcp_server.py
The agent (agent.py) starts it by itself.
"""

import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import geopandas as gpd
import pandas as pd
import yaml
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BeforeValidator
from shapely.geometry import MultiPoint, Point

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nablus_ev import mcda, rag  # noqa: E402
from nablus_ev.config import CFG, COMMUNITIES, CRS_GEO, CRS_METRIC, load_config, path  # noqa: E402

mcp = FastMCP("nablus-ev")

DEFAULT_SITES, MAX_SITES = CFG["assistant"]["default_sites"], CFG["assistant"]["max_sites"]
CELL_M = CFG["mcda"]["cell_m"]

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
# Layers of the map in the app, and a list of them (a small model may send one name, or null).
Layer = Literal["score", "sites", "chargers", "roads", "landuse", "attractors"]
Layers = Annotated[list[Layer], BeforeValidator(lambda v: [v] if isinstance(v, str) else v or [])]
# Weights in percent, from the sliders of the app; None = the default ones.
Weights = dict[str, float] | None
OSM_NOTE = "من OpenStreetMap، وتغطيته في نابلس ناقصة، فالعدد الحقيقي قد يكون أكبر"
OSM_NOTE_EN = "From OpenStreetMap, which is incomplete in Nablus, so the real number may be higher"


@lru_cache
def layer(name):
    return mcda.read(name)


@lru_cache
def config():
    return load_config()


def percent_weights(weights=None):
    """All six weights in percent: the default ones, unless others are given."""
    return {k: round(v * 100) for k, v in mcda.default_weights(config()).items()} | (weights or {})


def scored_grid(weights):
    """The grid, with the suitability score for these weights."""
    grid = layer("mcda_grid")
    if weights:
        try:
            grid = grid.assign(score=mcda.score(grid, percent_weights(weights)))
        except ValueError as err:
            raise ToolError(str(err)) from err
    return grid


def with_labels(weights):
    """Weights with their Arabic names, as the sliders show them."""
    return {labels()[k]: v for k, v in weights.items()}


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


def street_near(point, limit=CFG["assistant"]["street_max_m"]):
    roads = layer("roads")
    roads = roads[roads["name"].notna() | roads["name_ar"].notna()]
    distance = roads.distance(point)
    if distance.min() > limit:
        return None
    return best_name(roads.loc[distance.idxmin()])


def place_key(name):
    """A place name without the differences that do not matter: الـ, spelling, capital letters."""
    words = re.findall(r"\w+", rag.normalise(name).lower().replace("'", ""))
    return " ".join(w.removeprefix("ال") for w in words)


def osm_place(name):
    """The point of a place, from its exact name in OpenStreetMap."""
    pois = layer("pois")
    return pois[(pois["name_ar"] == name) | (pois["name"] == name)].geometry.iloc[0]


def known_place(place):
    """Name in OpenStreetMap of a well-known place (config.yaml), or None."""
    wanted = place_key(place)
    for name, aliases in config()["places"].items():
        if wanted in {place_key(n) for n in [name, *aliases]}:
            return name
    return None


def area_of(place):
    """Shape and name of what people mean by "near X": a place, all hospitals, a whole town..."""
    wanted = place_key(place)
    for name, group in config()["place_groups"].items():
        if wanted in {place_key(w) for w in group["words"]}:
            return MultiPoint([osm_place(p) for p in group["places"]]), name
    landuse = layer("landuse")
    if wanted in {place_key(n) for n in ("البلدة القديمة", "Old City", "the Old City")}:
        return landuse[landuse["landuse"] == "منطقة البلدة القديمة"].union_all(), "البلدة القديمة"
    town = landuse[landuse["community"].map(place_key) == place_key(arabic_town(place))]
    if len(town):
        return town.union_all(), town["community"].iloc[0]
    return locate(place, None, None)


def locate(place, lat, lon):
    """A point from coordinates, or from a place name known to OpenStreetMap."""
    if lat is not None and lon is not None:
        point = gpd.GeoSeries([Point(lon, lat)], crs=CRS_GEO).to_crs(CRS_METRIC).iloc[0]
        return point, f"{lat}, {lon}"
    if not place:
        raise ToolError("أعطِ اسم مكان أو إحداثيات lat و lon")
    known = known_place(place)
    if known:
        return osm_place(known), known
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


def tell_apart(sites, names):
    """Add a direction (or a number) to sites that have the same name."""
    names = list(names)
    for name in {n for n in names if n and names.count(n) > 1}:
        same = [i for i, n in enumerate(names) if n == name]
        points = [sites.geometry.iloc[i] for i in same]
        if len(same) == 2:
            dx, dy = points[0].x - points[1].x, points[0].y - points[1].y
            if abs(dy) >= abs(dx):
                marks = ("شمال", "جنوب") if dy > 0 else ("جنوب", "شمال")
            else:
                marks = ("شرق", "غرب") if dx > 0 else ("غرب", "شرق")
        else:
            marks = range(1, len(same) + 1)
        for i, mark in zip(same, marks):
            names[i] = f"{name} ({mark})"
    return names


def describe_sites(sites):
    rows = []
    names = tell_apart(sites, [street_near(g) for g in sites.geometry])
    for site, street in zip(sites.itertuples(), names):
        rows.append({
            "rank": site.rank,
            "score_percent": round(site.score * 100),
            "street": street,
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
    towns = pd.read_csv(path("population"), encoding="utf-8-sig")
    letters = towns["name_en"].str.lower().str.replace("'", "")
    match = towns.loc[letters == name.strip().lower().replace("'", ""), "name_ar"]
    return match.iloc[0] if len(match) else name


@mcp.tool
def top_sites(n: int = DEFAULT_SITES, min_spacing_m: int = CFG["mcda"]["min_spacing_m"], near: str | None = None, within_m: int | None = None,
              weights: Weights = None) -> dict:
    """Best locations for NEW electric-vehicle chargers, ranked by the suitability analysis.
    Use for questions such as: أفضل المواقع، وين نحط شاحن، أنسب مكان.
    near: ONLY when the question names a place (قريب من، جنب، حوالين، في): copy its name as written,
    e.g. جامعة النجاح, مستشفى رفيديا, المستشفيات, بيت فوريك. within_m: distance from it, if given."""
    # The model sometimes sends 0 here, which would give ten cells of the same place.
    n, spacing = max(1, min(n, MAX_SITES)), max(config()["mcda"]["min_spacing_m"], min_spacing_m)
    grid = scored_grid(weights)
    if not near:
        # Named among the ten best, so that a site has the same name in every answer.
        rows = describe_sites(mcda.top_sites(grid, max(n, config()["mcda"]["top_n"]), spacing))[:n]
        return {"sites": rows, "note": f"كل موقع مربع {CELL_M} متر ويحتاج زيارة ميدانية",
                "note_en": f"Each site is a {CELL_M} m square and needs a field visit"}

    area, name = area_of(near)
    limit = within_m or config()["assistant"]["near_m"]
    distance = grid.geometry.centroid.distance(area)
    sites = mcda.top_sites(grid[distance <= limit], n, spacing)
    rows = describe_sites(sites)
    for row, cell in zip(rows, sites["cell_id"]):
        row["meters_from_place"] = round(distance[grid["cell_id"] == cell].iloc[0])
    result = {"near": name, "within_m": limit, "sites": rows}
    if not rows:
        result["message"] = f"لا يوجد موقع مناسب ضمن {limit} متر من {name} داخل منطقة الدراسة"
    return result | {
        "note": f"المواقع ضمن {limit} متر من {name}. كل موقع مربع {CELL_M} متر ويحتاج زيارة ميدانية",
        "note_en": f"Sites within {limit} m of {near}. Each one is a {CELL_M} m square and needs a field visit",
    }


@mcp.tool
def score_location(place: str | None = None, lat: float | None = None, lon: float | None = None,
                   weights: Weights = None) -> dict:
    """Suitability of ONE location for a charger, with the score of each criterion.
    Give a place or street name in Arabic (place), or coordinates (lat, lon)."""
    point, name = locate(place, lat, lon)
    grid = scored_grid(weights)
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
    """The nearest EXISTING place of one kind (not for suggesting new sites) (e.g. the nearest ev_charger or fuel station) to a location,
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
    coverage_gap: float | None = None, grid_power: float | None = None,
    reset: bool = False, n: int = DEFAULT_SITES, weights: Weights = None,
) -> dict:
    """CHANGE the weights (وزن، أوزان، أهمية) and repeat the analysis. Give only the weights to change, as
    percentages 0-100: road_access = الشوارع, attractors = المحلات والخدمات, landuse = نوع الأرض,
    population = السكان, coverage_gap = البعد عن الشواحن, grid_power = الكهرباء.
    reset=true: back to the original weights (رجّع الأوزان الأصلية)."""
    given = {"road_access": road_access, "attractors": attractors, "landuse": landuse,
             "population": population, "coverage_gap": coverage_gap, "grid_power": grid_power}
    given = {k: v for k, v in given.items() if v is not None}
    if not given and not reset:
        raise ToolError("أعطِ وزنًا واحدًا على الأقل لتغييره")
    if any(v < 0 or v > 100 for v in given.values()):
        raise ToolError("الوزن لازم يكون بين 0 و 100")
    # The model sometimes writes 0.4 for 40%.
    given = {k: round(v * 100 if 0 < v < 1 else v) for k, v in given.items()}
    current = percent_weights(weights)
    new = (percent_weights() if reset else current) | given
    if new == current and not reset:  # the model would say that it changed something
        raise ToolError(f"هذه نفس الأوزان الحالية ولم يتغير شيء. احسب القيمة الجديدة وأعد المحاولة: {current}")
    grid, spacing, n = scored_grid(new), config()["mcda"]["min_spacing_m"], max(1, min(n, MAX_SITES))
    old = mcda.top_sites(scored_grid(weights), n, spacing)
    # Named among the ten best, so that a site has the same name in every answer.
    sites = mcda.top_sites(grid, max(n, config()["mcda"]["top_n"]), spacing)
    return {
        "weights": new,
        "weights_percent": with_labels(new),
        "sites": describe_sites(sites)[:n],
        "sites_also_in_previous_result": len(set(sites.head(n)["cell_id"]) & set(old["cell_id"])),
    }


@mcp.tool
def map_layers(show: Layers = [], hide: Layers = [], visible: Layers | None = None) -> dict:
    """Show or hide LAYERS of the map in the app (طبقة، طبقات): اعرض/أظهر/شغّل = show, اخفي/شيل/طفّي = hide;
    both empty = which layers are shown now. score = درجة الملاءمة, sites = المواقع المقترحة,
    chargers = الشواحن القائمة, roads = الطرق الرئيسية, landuse = استعمالات الأراضي, attractors = نقاط الاهتمام."""
    on = [k for k, v in config()["app"]["layers"].items() if v] if visible is None else visible
    names = yaml.safe_load(path("translations").read_text("utf-8"))
    result = {"visible": [], "shown_layers": [], "hidden_layers": []}
    for key in config()["app"]["layers"]:
        is_on = (key in on or key in show) and key not in hide
        if is_on:
            result["visible"].append(key)
        label = names[f"layer_{key}"]
        result["shown_layers" if is_on else "hidden_layers"].append(f"{label['ar']} ({label['en']})")
    return result


@mcp.tool
def search_regulations(question: str, earlier: list[str] = []) -> dict:
    """Search Palestinian LAWS and REGULATIONS: permits and licences (ترخيص، تصريح), safety distances,
    the hazard zone (منطقة الخطورة), required documents, penalties, powers of municipalities.
    Use for every "is it allowed / required" question: بقدر، مسموح، ممنوع، هل يجوز، لازم، شو الشروط."""
    result = rag.search(question, config(), earlier)
    result["passages"] = [
        {"number": i, "citation": p["citation"], "text": p["text"], "score": p["score"]}
        for i, p in enumerate(result["passages"], 1)
    ]
    return result


@lru_cache
def regulation_articles():
    """The articles of the charging regulation, as sources: {article: {citation, text}}."""
    steps = yaml.safe_load(path("licensing_steps").read_text("utf-8"))
    chunks = [c for c in rag.make_chunks(config(), steps["document"])]
    articles = {}
    for number in dict.fromkeys(c["article"] for c in chunks):
        parts = [c for c in chunks if c["article"] == number]
        whole = parts[0] | {"page_end": parts[-1]["page_end"]}
        articles[int(number)] = {"citation": rag.citation(whole), "text": "\n".join(c["text"] for c in parts)}
    return articles


@mcp.tool
def licensing_steps(language: Literal["ar", "en"] = "ar") -> dict:
    """All the steps and documents to set up a PUBLIC charging station, from regulation 7/2022:
    شو بلزم أعمل عشان أركب شاحن عام، خطوات التصريح والترخيص."""
    guide = yaml.safe_load(path("licensing_steps").read_text("utf-8"))
    used = sorted({a for step in [*guide["steps"], guide["note"]] for a in step["articles"]})
    number = {article: i for i, article in enumerate(used, 1)}

    def line(step):
        return step[language] + " " + "".join(f"[{number[a]}]" for a in step["articles"])

    return {
        "intro": guide["intro"][language],
        "steps": [line(step) for step in guide["steps"]],
        "note_home_charger": line(guide["note"]),
        "passages": [{"number": number[a], **regulation_articles()[a]} for a in used],
    }


@mcp.tool
def study_area_info(weights: Weights = None) -> dict:
    """General facts about the study: area, towns, population, and the criteria weights used now
    (what are the weights? شو الأوزان، كم وزن السكان، أهم معيار)."""
    people = pd.read_csv(path("population"), encoding="utf-8-sig")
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
        "weights_percent": with_labels(percent_weights(weights)),
    }


if __name__ == "__main__":
    mcp.run(show_banner=False, log_level="ERROR")
