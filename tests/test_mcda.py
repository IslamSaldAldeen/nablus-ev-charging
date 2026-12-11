"""The rules of the suitability analysis."""

import copy
from itertools import combinations

import geopandas as gpd
import pytest
from pandas.testing import assert_series_equal
from shapely.geometry import box

from nablus_ev import mcda
from nablus_ev.config import CRS_METRIC


def small_grid(xs, scores=None, **criteria):
    """100 m cells at the given x positions. Criteria that are not given are 0."""
    grid = gpd.GeoDataFrame(geometry=[box(x, 0, x + 100, 100) for x in xs], crs=CRS_METRIC)
    grid["cell_id"] = range(1, len(grid) + 1)
    grid["excluded"] = False
    for name in mcda.CRITERIA:
        grid[f"c_{name}"] = criteria.get(name, 0.0)
    if scores:
        grid["score"] = scores
    return grid


# ---------- rules, on small examples worked out by hand ----------

def test_weights_sum_to_one_and_are_explained(cfg):
    assert set(cfg["weights"]) == set(mcda.CRITERIA)
    assert sum(w["value"] for w in cfg["weights"].values()) == pytest.approx(1)
    assert all(w["why"] for w in cfg["weights"].values())


def test_score_is_the_weighted_sum(cfg):
    # 0.25 * 1 (roads) + 0.20 * 0.5 (land use) = 0.35
    grid = small_grid([0], road_access=1.0, landuse=0.5)
    assert mcda.score(grid, mcda.default_weights(cfg)).iloc[0] == pytest.approx(0.35)


def test_weights_are_rescaled(cfg):
    grid = small_grid([0], road_access=1.0, landuse=0.5)
    percent = {k: v * 100 for k, v in mcda.default_weights(cfg).items()}
    assert mcda.score(grid, percent).iloc[0] == pytest.approx(0.35)


def test_excluded_cell_scores_zero(cfg):
    grid = small_grid([0, 100], **{name: 1.0 for name in mcda.CRITERIA})
    grid.loc[0, "excluded"] = True
    assert mcda.score(grid, mcda.default_weights(cfg)).tolist() == pytest.approx([0, 1])


@pytest.mark.parametrize("change", [{"road_access": -1}, {"unknown": 1}, dict.fromkeys(mcda.CRITERIA, 0)])
def test_bad_weights_are_refused(cfg, change):
    with pytest.raises(ValueError):
        mcda.score(small_grid([0]), mcda.default_weights(cfg) | change)


def test_top_sites_keep_their_distance():
    # The second best cell is 100 m from the best one, so the third is taken instead.
    grid = small_grid([0, 100, 600], scores=[0.9, 0.8, 0.7])
    assert mcda.top_sites(grid, 2, 500)["cell_id"].tolist() == [1, 3]


# ---------- the real result ----------

def test_saved_result_is_up_to_date_and_respects_fuel_stations(cfg, layer):
    """Run the analysis again and compare it with the saved one.

    No cell centre is within 6 m of a fuel station, so the real rule excludes nothing:
    a 60 m zone is used here, to see that the rule works.
    """
    saved = layer("mcda_grid")
    wider = copy.deepcopy(cfg)
    wider["mcda"]["hazard_zone_m"] = 60
    fresh = mcda.compute_criteria(wider)

    for column in ["cell_id", "category", *(f"c_{name}" for name in mcda.CRITERIA)]:
        assert_series_equal(fresh[column], saved[column], check_dtype=False)
    near_fuel = saved["dist_fuel_m"] < 60
    assert (near_fuel & ~saved["excluded"].astype(bool)).any()
    assert (fresh["excluded"] == (saved["excluded"].astype(bool) | near_fuel)).all()


def test_saved_scores_match_config(cfg, layer):
    grid = layer("mcda_grid")
    expected = sum(grid[f"c_{name}"] * w["value"] for name, w in cfg["weights"].items())
    expected[grid["excluded"].astype(bool)] = 0
    assert_series_equal(grid["score"], expected, check_names=False)


def test_criteria_are_between_0_and_1(layer):
    values = layer("mcda_grid")[[f"c_{name}" for name in mcda.CRITERIA]]
    assert values.notna().all(axis=None)
    assert values.min(axis=None) >= 0 and values.max(axis=None) <= 1


def test_cemeteries_wadis_and_other_excluded_land_score_zero(layer):
    grid = layer("mcda_grid")
    off_limits = grid[grid["category"] == "excluded"]
    assert len(off_limits) > 0
    assert (off_limits["score"] == 0).all()


def test_top_sites(cfg, layer):
    sites, m = layer("top_sites"), cfg["mcda"]
    assert len(sites) == m["top_n"]
    assert sites["score"].is_monotonic_decreasing
    assert sites["score"].iloc[0] == layer("mcda_grid")["score"].max()
    assert sites.within(layer("study_area").geometry.iloc[0]).all()
    assert not sites["category"].eq("excluded").any()
    for a, b in combinations(sites.geometry, 2):
        assert a.distance(b) >= m["min_spacing_m"]
