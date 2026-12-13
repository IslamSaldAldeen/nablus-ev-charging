"""The MCP tools, called the same way an AI model calls them."""

import asyncio

import geopandas as gpd
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from shapely.geometry import Point

from nablus_ev.config import CRS_GEO, CRS_METRIC
from nablus_ev.mcp_server import mcp, tell_apart


def call(name, **arguments):
    async def run():
        async with Client(mcp) as client:
            return (await client.call_tool(name, arguments)).structured_content
    return asyncio.run(run())


def test_all_tools_are_there_and_described():
    async def run():
        async with Client(mcp) as client:
            return await client.list_tools()
    tools = asyncio.run(run())
    assert {t.name for t in tools} == {
        "top_sites", "score_location", "count_features", "nearest", "list_existing_chargers",
        "run_mcda", "search_regulations", "study_area_info", "licensing_steps", "map_layers",
    }
    assert all(t.description for t in tools)


def test_top_sites_match_the_analysis(layer):
    sites = call("top_sites", n=3)["sites"]
    saved = layer("top_sites").head(3)
    assert [(s["lat"], s["lon"]) for s in sites] == list(zip(saved["lat"], saved["lon"]))


def test_number_sent_as_text_is_accepted():
    """Small models sometimes send "3" instead of 3."""
    assert len(call("top_sites", n="3")["sites"]) == 3


def test_score_location_of_the_best_site(layer):
    best = layer("top_sites").iloc[0]
    result = call("score_location", lat=best["lat"], lon=best["lon"])
    assert result["score_percent"] == round(best["score"] * 100)
    assert len(result["criteria_scores"]) == 6


def test_score_location_outside_the_study_area():
    assert call("score_location", lat=31.9, lon=35.2)["inside_study_area"] is False  # Ramallah


def test_existing_chargers():
    assert call("list_existing_chargers")["count"] == 4
    assert call("count_features", kind="ev_charger")["count"] == 4
    # Charger 4 is in Sarra, not in the Nablus plan.
    assert call("count_features", kind="ev_charger", community="نابلس")["count"] == 3


def test_nearest_charger_to_a_known_place():
    result = call("nearest", kind="ev_charger", lat=32.2265, lon=35.2252)  # beside charger 3
    assert "KFC" in result["name"]
    assert result["meters"] < 50


def test_new_weights_change_the_result():
    result = call("run_mcda", population=100, n=10)
    assert result["weights_percent"]["عدد السكان"] == 100
    assert sum(result["weights_percent"].values()) == 185  # as on the sliders; the score rescales them
    assert result["sites_also_in_previous_result"] < 10


def test_study_area_info():
    info = call("study_area_info")
    assert info["area_km2"] == 62.8
    assert info["total_population_2017"] == 248_142
    assert len(info["population_2017_by_town"]) == 15


@pytest.mark.usefixtures("embedding_model")
def test_search_regulations():
    result = call("search_regulations", question="شو نصف قطر منطقة الخطورة حوالين محطة الشحن؟")
    assert result["enough_info"]
    assert "رقم (7) لسنة 2022" in result["passages"][0]["citation"]


@pytest.mark.parametrize("tool, arguments", [
    ("count_features", {"kind": "fuel", "community": "رام الله"}),  # not a study town
    ("count_features", {"kind": "volcano"}),
    ("score_location", {"place": "مكان مش موجود أبدا"}),
    ("run_mcda", {}),
    ("run_mcda", {"population": -5}),
    ("run_mcda", {"population": 150}),
    ("map_layers", {"show": ["volcano"]}),
])
def test_bad_requests_give_an_error(tool, arguments):
    with pytest.raises(ToolError):
        call(tool, **arguments)


# ---------- sites near a place ----------

def test_sites_near_a_place(layer):
    result = call("top_sites", near="جامعة النجاح")
    assert "الحرم الجديد" in result["near"]
    campus = gpd.GeoSeries([Point(35.22225, 32.22803)], crs=CRS_GEO).to_crs(CRS_METRIC).iloc[0]  # from OSM
    sites = gpd.GeoSeries([Point(s["lon"], s["lat"]) for s in result["sites"]], crs=CRS_GEO).to_crs(CRS_METRIC)
    assert len(sites) > 0 and (sites.distance(campus) <= 1001).all()
    for site, distance in zip(result["sites"], sites.distance(campus)):
        assert site["meters_from_place"] == pytest.approx(distance, abs=2)
    # The first one really is the best cell around.
    grid = layer("mcda_grid")
    around = grid[grid.centroid.distance(campus) <= 999]
    assert result["sites"][0]["score_percent"] == round(around["score"].max() * 100)


def test_sites_are_never_next_to_each_other():
    """Even when the model asks for no spacing."""
    sites = call("top_sites", near="جامعة النجاح", min_spacing_m=0)["sites"]
    points = gpd.GeoSeries([Point(s["lon"], s["lat"]) for s in sites], crs=CRS_GEO).to_crs(CRS_METRIC)
    assert len(points) > 1
    assert all(a.distance(b) > 499 for i, a in enumerate(points) for b in points[:i])


def test_distance_can_be_chosen():
    sites = call("top_sites", near="جامعة النجاح", within_m=2000, n=10)["sites"]
    assert 1000 < max(s["meters_from_place"] for s in sites) <= 2000


@pytest.mark.parametrize("asked, found", [
    ("النجاح", "جامعة النجاح الوطنية - الحرم الجديد"),
    ("An-Najah University", "جامعة النجاح الوطنية - الحرم الجديد"),
    ("النجاح القديمة", "جامعة النجاح الوطنية - الحرم القديم"),
    ("مستشفى رفيديا", "مستشفى رفيديا"),
    ("المستشفى الوطني", "المستشفى الوطني"),
    ("المستشفيات", "المستشفيات"),
    ("الدوار", "دوار الشهداء Downtown"),
    ("البلدة القديمة", "البلدة القديمة"),
    ("بيت فوريك", "بيت فوريك"),
    ("Beit Furik", "بيت فوريك"),
])
def test_known_places(asked, found):
    result = call("top_sites", near=asked, n=2)
    assert result["near"] == found
    assert result["sites"]


def test_every_known_place_is_in_osm(cfg, layer):
    names = set(layer("pois")["name"]) | set(layer("pois")["name_ar"])
    assert set(cfg["places"]) <= names
    assert all(set(group["places"]) <= names for group in cfg["place_groups"].values())


def test_unknown_place_gives_an_error():
    with pytest.raises(ToolError):
        call("top_sites", near="مكان مش موجود أبدا")


# ---------- sites on the same street ----------

def test_top_sites_have_different_names():
    sites = call("top_sites", n=20)["sites"]
    names = [s["street"] for s in sites if s["street"]]
    assert len(names) == len(set(names))


def test_a_site_has_the_same_name_in_every_answer():
    three, ten = call("top_sites", n=3)["sites"], call("top_sites", n=10)["sites"]
    assert [s["street"] for s in three] == [s["street"] for s in ten[:3]]


@pytest.mark.parametrize("points, names", [
    ([(0, 900), (100, 0)], ["أ (شمال)", "أ (جنوب)"]),
    ([(0, 0), (900, 100)], ["أ (غرب)", "أ (شرق)"]),
    ([(0, 0), (900, 0), (0, 900)], ["أ (1)", "أ (2)", "أ (3)"]),
])
def test_sites_on_the_same_street_are_told_apart(points, names):
    sites = gpd.GeoDataFrame(geometry=[Point(p) for p in points], crs=CRS_METRIC)
    assert tell_apart(sites, ["أ"] * len(points)) == names
