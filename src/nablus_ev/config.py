"""Read config.yaml, where all the settings are."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load_config():
    """A fresh copy of config.yaml."""
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


CFG = load_config()


def path(name):
    """Full path of a file or folder listed under "paths" in config.yaml."""
    return ROOT / CFG["paths"][name]


GPKG = path("geopackage")
CRS_METRIC = CFG["crs"]["metric"]
CRS_GEO = CFG["crs"]["map"]
CATEGORIES = set(CFG["landuse_scores"])
COMMUNITIES = CFG["study_area"]["communities"]
