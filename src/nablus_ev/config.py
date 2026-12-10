"""Paths, coordinate systems and the study communities."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
GPKG = PROCESSED / "nablus.gpkg"

CRS_METRIC = 32636  # UTM 36N, metres: all analysis is done in this CRS
CRS_GEO = 4326  # lat/lon: only for web maps

# Roads and POIs just outside the plans still matter to sites near the edge.
CONTEXT_BUFFER_M = 2000

CATEGORIES = {
    "commercial", "public", "residential", "industrial",
    "parking", "parks", "road", "excluded",
}

COMMUNITIES = [
    "نابلس", "صرة", "بيت وزن", "زواتا", "اجنسنيا", "بيت ايبا",
    "عصيرة الشمالية", "عزموط", "سالم", "دير الحطب", "روجيب",
    "بيت فوريك", "عراق بورين", "بورين", "تل",
    # combined names used by GeoMOLG for a few polygons
    "صرة وبيت وزن", "اجنسنيا و زواتا",
]


def load_config():
    """Read config.yaml (weights and analysis settings)."""
    import yaml

    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)
