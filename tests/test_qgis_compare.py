"""The GeoPandas results must match the same calculations done in QGIS."""

import geopandas as gpd
import pandas as pd
import pytest

from nablus_ev.config import GPKG, path

QGIS_CSV = path("qgis_check")


@pytest.fixture(scope="module")
def both():
    if not GPKG.exists():
        pytest.skip("run prep.py and mcda.py first")
    if not QGIS_CSV.exists():
        pytest.skip("run qgis/validate_in_qgis.py first")
    columns = ["cell_id", "dist_road_m", "dist_charger_m", "excluded"]
    python = gpd.read_file(GPKG, layer="mcda_grid", ignore_geometry=True)[columns]
    qgis = pd.read_csv(QGIS_CSV)
    assert set(python["cell_id"]) == set(qgis["cell_id"])
    return python.merge(qgis, on="cell_id", suffixes=("_py", "_qgis"), validate="one_to_one")


@pytest.mark.parametrize("column", ["dist_road_m", "dist_charger_m"])
def test_distances_match(both, column):
    diff = (both[f"{column}_py"] - both[f"{column}_qgis"]).abs()
    print(f"\n{column}: largest difference {diff.max():.4f} m over {len(diff)} cells")
    assert diff.max() < 1


def test_exclusions_match(both):
    different = both[both["excluded_py"].astype(bool) != both["excluded_qgis"].astype(bool)]
    print(f"\nexcluded: {both['excluded_py'].sum()} Python, {both['excluded_qgis'].sum()} QGIS")
    assert different.empty
