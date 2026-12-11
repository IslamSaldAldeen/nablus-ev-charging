"""The MCP tools, called the same way an AI model calls them."""

import asyncio

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from nablus_ev.mcp_server import mcp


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
        "run_mcda", "search_regulations", "study_area_info",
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
    assert sum(result["weights_percent"].values()) == pytest.approx(100, abs=3)  # rounded
    assert result["weights_percent"]["عدد السكان"] == 54  # 100 of 185
    assert result["sites_also_in_original_result"] < 10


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
])
def test_bad_requests_give_an_error(tool, arguments):
    with pytest.raises(ToolError):
        call(tool, **arguments)
