"""Recompute part of the analysis with QGIS tools, to check the GeoPandas results.

For the same 100 m cells it recalculates, using QGIS algorithms only:
  - distance to the nearest main road          (native:joinbynearest)
  - distance to the nearest existing charger   (native:joinbynearest)
  - which cells are excluded                   (native:intersection, native:buffer)
and saves them to qgis/qgis_validation.csv. tests/test_qgis_compare.py does the comparison.

In QGIS: open data/processed/nablus.gpkg, then Plugins > Python Console > Show Editor,
open this file and press Run.
"""

import csv
import sys
from collections import defaultdict
from pathlib import Path

import yaml
from qgis.core import QgsApplication, QgsProject, QgsVectorLayer


def find_root():
    """Project folder: from this file, or from a layer of nablus.gpkg open in QGIS."""
    candidates = []
    if "__file__" in globals():
        candidates.append(Path(__file__).resolve().parents[1])
    for lyr in QgsProject.instance().mapLayers().values():
        source = lyr.source().split("|")[0]
        if source.endswith("nablus.gpkg"):
            candidates.append(Path(source).resolve().parents[2])
    for folder in candidates:
        if (folder / "config.yaml").exists():
            return folder
    raise RuntimeError("Project folder not found: open data/processed/nablus.gpkg in QGIS first")


def validate():
    import processing

    root = find_root()
    with open(root / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    m, paths = cfg["mcda"], cfg["paths"]

    def layer(name):
        lyr = QgsVectorLayer(f"{root / paths['geopackage']}|layername={name}", name, "ogr")
        if not lyr.isValid():
            raise RuntimeError(f"Cannot open layer {name}: run prep.py and mcda.py first")
        return lyr

    def run(algorithm, **params):
        params["OUTPUT"] = "memory:"
        return processing.run(algorithm, params)["OUTPUT"]

    def select(lyr, expression):
        return run("native:extractbyexpression", INPUT=lyr, EXPRESSION=expression)

    grid = layer("mcda_grid")
    cells = run("native:retainfields", INPUT=grid, FIELDS=["cell_id"])
    centres = run("native:centroids", INPUT=cells, ALL_PARTS=False)

    def nearest_distance(target):
        joined = run(
            "native:joinbynearest", INPUT=centres, INPUT_2=target, FIELDS_TO_COPY=[],
            DISCARD_NONMATCHING=False, PREFIX="", NEIGHBORS=1,
        )
        # equal distances give more than one row per cell; the distance is the same
        return {f["cell_id"]: f["distance"] for f in joined.getFeatures()}

    classes = ", ".join(f"'{c}'" for c in m["road_classes"])
    road = nearest_distance(select(layer("roads"), f'"highway" IN ({classes})'))
    charger = nearest_distance(layer("chargers"))

    # Cut the land use into small pieces: its long street polygons take 9 minutes otherwise.
    landuse = run("native:subdivide", INPUT=layer("landuse"), MAX_NODES=100)
    landuse = run("native:fixgeometries", INPUT=landuse)
    before, after = (
        sum(f.geometry().area() for f in lyr.getFeatures()) for lyr in (layer("landuse"), landuse)
    )
    if abs(before - after) > 1:
        raise RuntimeError(f"Cutting the land use changed its area by {after - before:.1f} m²")
    processing.run("native:createspatialindex", {"INPUT": landuse})

    # Area of each land-use category inside each cell
    parts = run(
        "native:intersection", INPUT=cells, OVERLAY=landuse,
        INPUT_FIELDS=["cell_id"], OVERLAY_FIELDS=["category"],
    )
    areas = defaultdict(lambda: defaultdict(float))
    for f in parts.getFeatures():
        areas[f["cell_id"]][f["category"]] += f.geometry().area()

    # Cells whose centre is in the hazard zone of a fuel station
    fuel = select(layer("pois"), "\"amenity\" = 'fuel'")
    zones = run("native:buffer", INPUT=fuel, DISTANCE=m["hazard_zone_m"], SEGMENTS=90, DISSOLVE=True)
    in_hazard = run("native:extractbylocation", INPUT=centres, PREDICATE=[0], INTERSECT=zones)
    hazard = {f["cell_id"] for f in in_hazard.getFeatures()}

    def is_excluded(cell_id):
        other = {c: a for c, a in areas[cell_id].items() if c != "road"}
        if sum(other.values()) < m["min_non_road_share"] * m["cell_m"] ** 2:
            main = "road"
        else:
            main = max(other, key=other.get)
        return main == "excluded" or cell_id in hazard

    out = root / paths["qgis_check"]
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["cell_id", "dist_road_m", "dist_charger_m", "excluded"])
        for cell_id in sorted(c["cell_id"] for c in cells.getFeatures()):
            writer.writerow([
                cell_id, f"{road[cell_id]:.3f}", f"{charger[cell_id]:.3f}", int(is_excluded(cell_id)),
            ])
    print(f"Saved {len(road)} cells to {out}")


if QgsApplication.instance() is None:  # started from the command line, not inside QGIS
    app = QgsApplication([], False)
    app.initQgis()
    sys.path.append(str(Path(QgsApplication.pkgDataPath()) / "python" / "plugins"))
    from processing.core.Processing import Processing

    Processing.initialize()
    validate()
    app.exitQgis()
else:
    validate()
