"""Clean the raw data and write it to data/processed/nablus.gpkg (EPSG:32636).

Run:  .venv\\Scripts\\python src\\nablus_ev\\prep.py
"""

import sys
import warnings
from pathlib import Path

import geopandas as gpd
import pandas as pd
from pyproj.transformer import TransformerGroup
from shapely import get_parts

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nablus_ev.config import (  # noqa: E402
    CATEGORIES, COMMUNITIES, CONTEXT_BUFFER_M, CRS_GEO, CRS_METRIC, GPKG, RAW,
)

# GDAL is only being chatty about polygons with many parts.
warnings.filterwarnings("ignore", message=".*organizePolygons.*")


def check_crs():
    """Stop if PROJ would use an inaccurate transformation from the Palestine Grid."""
    best = TransformerGroup(28191, CRS_METRIC, always_xy=True).transformers[0]
    if "ballpark" in best.description.lower():
        raise RuntimeError(f"Inaccurate CRS transformation: {best.description}")
    print(f"CRS transformation: {best.description} (accuracy {best.accuracy} m)")


def polygons_only(geom):
    """Drop the lines and points that make_valid() can leave behind."""
    if geom is None or geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom
    parts = [g for g in get_parts(geom) if g.geom_type in ("Polygon", "MultiPolygon")]
    return gpd.GeoSeries(parts).union_all() if parts else None


def clean_polygons(gdf):
    gdf = gdf.copy()
    gdf["geometry"] = gdf.geometry.make_valid().map(polygons_only)
    return gdf[~(gdf.geometry.isna() | gdf.geometry.is_empty)]


def remove_overlaps(gdf):
    """Where polygons overlap keep the newest plan (same year: the smaller, more specific one)."""
    gdf = (
        gdf.assign(_area=gdf.area)
        .sort_values(["approval_year", "_area"], ascending=[False, True], na_position="last")
        .drop(columns="_area")
        .reset_index(drop=True)
    )
    geoms = gdf.geometry.copy()
    left, right = gdf.sindex.query(gdf.geometry, predicate="intersects")
    result = []
    for i, geom in enumerate(geoms):
        above = [j for j in right[left == i] if j < i]  # rows that win over row i
        if above:
            geom = geom.difference(geoms.iloc[above].union_all())
        result.append(geom)
    gdf["geometry"] = gpd.GeoSeries(result, crs=gdf.crs)
    gdf = clean_polygons(gdf)
    return gdf[gdf.area > 1].reset_index(drop=True)  # < 1 m² is only slivers


def load_landuse():
    gdf = gpd.read_file(RAW / "geomolg" / "master_plans.esrijson").to_crs(CRS_METRIC)
    n_raw = len(gdf)
    # Plans still open for objection are not approved yet.
    gdf = gdf[~gdf["Status_Arabic"].str.contains("مودع", na=False)]
    n_approved = len(gdf)
    # The MCDA cannot score land whose use is unknown.
    no_use = gdf["LandUse_Arabic"].isna()
    print(f"Land use: skipped {no_use.sum()} polygon(s) with no land use, "
          f"{gdf[no_use].area.sum() / 1e6:.2f} km²")
    gdf = gdf[~no_use]

    gdf = gpd.GeoDataFrame(
        {
            "objectid": gdf["OBJECTID"],
            "landuse": gdf["LandUse_Arabic"].str.strip(),
            "community": gdf["CommunityName_Arabic"].str.strip(),
            "approval_year": pd.to_numeric(gdf["ApprovalYear"], errors="coerce"),
            "status": gdf["Status_Arabic"],
        },
        geometry=gdf.geometry,
        crs=gdf.crs,
    )
    unknown = set(gdf["community"].dropna()) - set(COMMUNITIES)
    if unknown or gdf["community"].isna().any():
        raise ValueError(f"Unexpected community names: {unknown or 'missing'}")

    classes = pd.read_csv(RAW / "geomolg" / "landuse_classes.csv", encoding="utf-8-sig")
    classes["landuse"] = classes["LandUse_Arabic"].str.strip()
    lookup = classes.drop_duplicates("landuse").set_index("landuse")["category"]
    gdf["category"] = gdf["landuse"].map(lookup)
    bad = gdf.loc[~gdf["category"].isin(CATEGORIES), "landuse"].unique()
    if len(bad):
        raise ValueError(f"Land uses without a valid category: {list(bad)}")

    gdf = clean_polygons(gdf)
    before = gdf.area.sum()
    gdf = remove_overlaps(gdf)
    print(
        f"Land use: {n_raw} raw, {n_approved} approved, {len(gdf)} after cleaning; "
        f"{(before - gdf.area.sum()) / 1e6:.2f} km² of overlaps removed"
    )
    return gdf


def make_study_area(landuse):
    return gpd.GeoDataFrame(
        {"name": ["study area"]}, geometry=[landuse.geometry.union_all()], crs=landuse.crs
    )


def make_population(landuse):
    """Spread the 2017 census over inhabited land: the same density inside each community.

    The refugee camps are separate localities in the census, but all of them lie
    inside the Nablus plan, so their people go to its "مخيمات" polygons.
    """
    df = pd.read_csv(RAW / "pcbs_population_2017.csv", encoding="utf-8-sig")
    df["unit"] = df["name_ar"].where(df["type"] == "community", "مخيمات")
    people = df.groupby("unit")["population_2017"].sum()

    # People live in the Old City too, even though no charger can be placed there.
    inhabited = (landuse["category"] == "residential") | (
        landuse["landuse"] == "منطقة البلدة القديمة"
    )
    gdf = landuse.loc[inhabited, ["objectid", "landuse", "community", "geometry"]].copy()
    gdf["unit"] = gdf["community"].where(gdf["landuse"] != "مخيمات", "مخيمات")
    if set(gdf["unit"]) != set(people.index):
        raise ValueError(f"Population mismatch: {set(gdf['unit']) ^ set(people.index)}")

    unit_area = gdf.area.groupby(gdf["unit"]).sum()
    gdf["people_per_km2"] = gdf["unit"].map(people / unit_area * 1e6)
    gdf["population"] = gdf["people_per_km2"] * gdf.area / 1e6
    if abs(gdf["population"].sum() - people.sum()) > 1:
        raise ValueError("Some of the population was lost")
    print(f"Population: {people.sum():,} people; per km² of inhabited land:")
    print((people / unit_area * 1e6).round(-1).astype(int).sort_values().to_string())
    return gdf.reset_index(drop=True)


def load_communities(study_area):
    gdf = gpd.read_file(RAW / "geomolg" / "communities.esrijson").to_crs(CRS_METRIC)
    land, abc = "Communities_LandBoundaries.", "PercentageofLandBoundariesinABC."
    out = gpd.GeoDataFrame(
        {
            "name_ar": gdf[land + "CommunityName_Arabic"].str.strip(),
            "name_en": gdf[land + "CommunityName_English"].str.strip(),
            "code_molg": gdf[land + "Ref_C_MOLG"],
            "pct_area_a": gdf[abc + "PercentageofAreaA"],
            "pct_area_b": gdf[abc + "PercentageofAreeB"],  # sic: typo in the source
            "pct_area_c": gdf[abc + "PercentageofAreaC"],
        },
        geometry=gdf.geometry,
        crs=gdf.crs,
    )
    out = clean_polygons(out)
    return out[out.intersects(study_area.geometry.iloc[0])].reset_index(drop=True)


def load_roads(context):
    gdf = gpd.read_parquet(RAW / "osm" / "roads_nablus.parquet").to_crs(CRS_METRIC)
    gdf = gdf.rename_geometry("geometry")
    gdf = gdf[gdf.geom_type.isin(["LineString", "MultiLineString"]) & gdf.intersects(context)]
    columns = ["id", "name", "name_ar", "name_en", "highway", "geometry"]
    return gdf[columns].rename(columns={"id": "osm_id"}).reset_index(drop=True)


def load_pois(context):
    gdf = gpd.read_parquet(RAW / "osm" / "poi_nablus.parquet").to_crs(CRS_METRIC)
    gdf = gdf.rename_geometry("geometry")
    gdf["geometry"] = gdf.geometry.representative_point()  # one point per place
    gdf = gdf[gdf.intersects(context)]
    columns = ["id", "name", "name_ar", "name_en", "amenity", "shop", "tourism", "geometry"]
    return gdf[columns].rename(columns={"id": "osm_id"}).reset_index(drop=True)


def load_chargers():
    df = pd.read_csv(RAW / "existing_chargers.csv", encoding="utf-8-sig")
    df = df.rename(columns={"id": "charger_id"})
    points = gpd.points_from_xy(df["lon"], df["lat"])
    return gpd.GeoDataFrame(df, geometry=points, crs=CRS_GEO).to_crs(CRS_METRIC)


def load_substations():
    gdf = gpd.read_file(RAW / "geomolg" / "substations.esrijson").to_crs(CRS_METRIC)
    return gdf[["LayerName_Arabic", "geometry"]].rename(columns={"LayerName_Arabic": "name"})


def main():
    check_crs()
    landuse = load_landuse()
    study_area = make_study_area(landuse)
    context = study_area.geometry.iloc[0].buffer(CONTEXT_BUFFER_M)

    layers = {
        "study_area": study_area,
        "landuse": landuse,
        "population": make_population(landuse),
        "communities": load_communities(study_area),
        "roads": load_roads(context),
        "pois": load_pois(context),
        "chargers": load_chargers(),
        "substations": load_substations(),
    }

    GPKG.parent.mkdir(parents=True, exist_ok=True)
    try:
        GPKG.unlink(missing_ok=True)
    except PermissionError:
        sys.exit(f"Cannot replace {GPKG}: close it in QGIS and run again.")
    for name, gdf in layers.items():
        gdf.to_file(GPKG, layer=name, driver="GPKG")
        print(f"  {name:12} {len(gdf):6} features")

    print(f"Study area: {study_area.area.iloc[0] / 1e6:.2f} km²")
    print((landuse.area.groupby(landuse["category"]).sum() / 1e6).round(2).to_string())
    print(f"Saved {GPKG}")


if __name__ == "__main__":
    main()
