"""The prepared data must be complete, valid and in the right place."""

import pandas as pd
import pytest

from nablus_ev.config import CATEGORIES, CRS_METRIC, RAW

LAYERS = ["study_area", "landuse", "population", "communities", "roads", "pois",
          "chargers", "substations", "mcda_grid", "top_sites"]


@pytest.mark.parametrize("name", LAYERS)
def test_layer_is_in_utm_and_not_empty(layer, name):
    gdf = layer(name)
    assert len(gdf) > 0
    assert gdf.crs.to_epsg() == CRS_METRIC
    assert gdf.geometry.notna().all()


def test_study_area_size(layer):
    assert layer("study_area").area.sum() / 1e6 == pytest.approx(62.8, abs=0.1)


def test_landuse_polygons_are_valid_and_do_not_overlap(layer):
    landuse = layer("landuse")
    assert landuse.is_valid.all()
    assert set(landuse["category"]) <= CATEGORIES
    assert landuse.area.sum() == pytest.approx(landuse.union_all().area, abs=100)  # m²


def test_whole_census_population_is_on_the_map(layer):
    census = pd.read_csv(RAW / "pcbs_population_2017.csv", encoding="utf-8-sig")
    assert (census["type"] == "community").sum() == 15
    assert (census["type"] == "camp").sum() == 4
    assert layer("population")["population"].sum() == pytest.approx(census["population_2017"].sum(), abs=1)


# The chargers come from Google Maps, the land use from GeoMOLG and the fuel stations from
# OSM. If one of them was reprojected badly, these would no longer agree.

def test_four_chargers(layer):
    assert len(layer("chargers")) == 4


def test_kfc_charger_falls_on_public_parking(layer):
    charger = layer("chargers").set_index("charger_id").geometry[3]
    landuse = layer("landuse")
    assert landuse.loc[landuse.contains(charger), "landuse"].tolist() == ["مواقف عامة"]


def test_kanaan_charger_is_beside_the_kanaan_fuel_station(layer):
    charger = layer("chargers").set_index("charger_id").geometry[1]
    pois = layer("pois")
    kanaan = pois[(pois["amenity"] == "fuel") & pois["name"].str.contains("كنعان", na=False)]
    assert kanaan.distance(charger).min() < 30
