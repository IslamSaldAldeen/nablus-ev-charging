"""Score every 100 m cell of the study area and pick the best charger sites.

Run:  .venv\\Scripts\\python src\\nablus_ev\\mcda.py   (after prep.py)
"""

import sys
from pathlib import Path

import branca
import folium
import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import STRtree, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nablus_ev.config import CRS_GEO, CRS_METRIC, GPKG, load_config, path  # noqa: E402

CRITERIA = [
    "road_access", "attractors", "landuse", "population", "coverage_gap", "grid_power",
]


def read(layer):
    return gpd.read_file(GPKG, layer=layer)


def default_weights(cfg):
    return {name: cfg["weights"][name]["value"] for name in CRITERIA}


def distance_to(points, layer):
    """Distance in metres from each point to the nearest feature of a layer."""
    tree = STRtree(layer.geometry.values)
    nearest = tree.nearest(points.values)
    return points.distance(gpd.GeoSeries(layer.geometry.values[nearest], points.index, crs=points.crs))


def make_grid(study_area, cell):
    """All cells that touch the study area, aligned to round coordinates."""
    area = study_area.geometry.iloc[0]
    xmin, ymin, xmax, ymax = area.bounds
    xs = np.arange(np.floor(xmin / cell) * cell, xmax, cell)
    ys = np.arange(np.floor(ymin / cell) * cell, ymax, cell)
    cells = [box(x, y, x + cell, y + cell) for x in xs for y in ys]
    grid = gpd.GeoDataFrame(geometry=cells, crs=study_area.crs)
    return grid[grid.intersects(area)].reset_index(drop=True)


def add_landuse(grid, landuse, m):
    """Main land use of each cell. Streets are ignored unless they fill almost all of it."""
    parts = gpd.overlay(
        grid.reset_index(names="cell")[["cell", "geometry"]],
        landuse[["landuse", "category", "community", "geometry"]],
        keep_geom_type=True,
    )
    parts["area"] = parts.area
    grid["inside_share"] = (parts.groupby("cell")["area"].sum() / m["cell_m"] ** 2).reindex(grid.index).fillna(0)

    def largest(df, columns):
        sums = df.groupby(["cell"] + columns, as_index=False)["area"].sum()
        return sums.sort_values("area", ascending=False).drop_duplicates("cell").set_index("cell")

    grid["community"] = largest(parts, ["community"])["community"]

    other = parts[parts["category"] != "road"]
    share = (other.groupby("cell")["area"].sum() / m["cell_m"] ** 2).reindex(grid.index).fillna(0)
    grid["category"] = largest(other, ["category"])["category"]
    # the largest single land use inside the winning category
    best = largest(other[other["category"] == other["cell"].map(grid["category"])], ["landuse"])
    grid["landuse"] = best["landuse"]
    is_road = share < m["min_non_road_share"]
    grid.loc[is_road, ["category", "landuse"]] = ["road", "شارع"]


def add_population(grid, population, m):
    """People per km² within a radius around each cell."""
    parts = gpd.overlay(
        grid.reset_index(names="cell")[["cell", "geometry"]],
        population[["people_per_km2", "geometry"]],
        keep_geom_type=True,
    )
    parts["people"] = parts["people_per_km2"] * parts.area / 1e6
    people = parts.groupby("cell")["people"].sum().reindex(grid.index).fillna(0).to_numpy()

    centres = grid.centroid.values
    radius = m["population_radius_m"]
    here, near = STRtree(centres).query(centres, predicate="dwithin", distance=radius)
    total = np.bincount(here, weights=people[near], minlength=len(grid))
    grid["people_per_km2"] = total / (np.pi * radius**2 / 1e6)


def compute_criteria(cfg):
    """Build the grid and each criterion (0-1, higher is better). Does not depend on weights."""
    m = cfg["mcda"]
    grid = make_grid(read("study_area"), m["cell_m"])
    add_landuse(grid, read("landuse"), m)
    add_population(grid, read("population"), m)
    grid = grid[grid["inside_share"] >= m["min_inside_share"]].reset_index(drop=True)

    centres = grid.centroid
    roads, pois = read("roads"), read("pois")
    main_roads = roads[roads["highway"].isin(m["road_classes"])]
    attractors = pois[
        pois["shop"].isin(m["attractor_shops"]) | pois["amenity"].isin(m["attractor_amenities"])
    ]

    grid["dist_road_m"] = distance_to(centres, main_roads)
    grid["dist_charger_m"] = distance_to(centres, read("chargers"))
    grid["dist_substation_m"] = distance_to(centres, read("substations"))
    grid["dist_fuel_m"] = distance_to(centres, pois[pois["amenity"] == "fuel"])
    here, _ = STRtree(attractors.geometry.values).query(
        centres.values, predicate="dwithin", distance=m["attractor_radius_m"]
    )
    grid["n_attractors"] = np.bincount(here, minlength=len(grid))

    grid["c_road_access"] = (1 - grid["dist_road_m"] / m["road_max_m"]).clip(0, 1)
    grid["c_attractors"] = (grid["n_attractors"] / m["attractor_full_count"]).clip(0, 1)
    grid["c_landuse"] = grid["category"].map(cfg["landuse_scores"]).astype(float)
    grid["c_population"] = (grid["people_per_km2"] / m["population_cap_per_km2"]).clip(0, 1)
    grid["c_coverage_gap"] = (grid["dist_charger_m"] / m["coverage_full_m"]).clip(0, 1)
    grid["c_grid_power"] = (1 - grid["dist_substation_m"] / m["substation_max_m"]).clip(0, 1)
    grid["excluded"] = (grid["category"] == "excluded") | (grid["dist_fuel_m"] < m["hazard_zone_m"])

    # Not excluded, but the site visit must keep the hazard zone (regulation 7/2022).
    grid["fuel_nearby"] = grid["dist_fuel_m"] < m["cell_m"]

    geo = centres.to_crs(CRS_GEO)
    grid["lat"], grid["lon"] = geo.y.round(6), geo.x.round(6)
    grid.insert(0, "cell_id", range(1, len(grid) + 1))
    return grid


def score(grid, weights):
    """Weighted sum of the criteria. Weights are rescaled to sum to 1; excluded cells get 0."""
    if set(weights) != set(CRITERIA):
        raise ValueError(f"Weights must be given for exactly: {CRITERIA}")
    if min(weights.values()) < 0 or sum(weights.values()) <= 0:
        raise ValueError("Weights must not be negative, and at least one must be above 0")
    total = sum(weights.values())
    result = sum(grid[f"c_{name}"] * weight / total for name, weight in weights.items())
    return result.where(~grid["excluded"], 0.0)


def top_sites(grid, n, min_spacing_m):
    """Pick the highest cells one by one, each at least min_spacing_m from those already picked."""
    ranked = grid[grid["score"] > 0].sort_values(["score", "cell_id"], ascending=[False, True])
    centres = ranked.geometry.centroid
    chosen = []
    for idx, point in centres.items():
        if len(chosen) == n:
            break
        if all(point.distance(centres[other]) >= min_spacing_m for other in chosen):
            chosen.append(idx)
    sites = ranked.loc[chosen].copy()
    sites.insert(0, "rank", range(1, len(sites) + 1))
    sites["geometry"] = centres.loc[chosen]
    return sites.reset_index(drop=True)


def run_mcda(cfg, weights=None, grid=None):
    """Full analysis. Pass `grid` from an earlier run to try new weights quickly."""
    grid = compute_criteria(cfg) if grid is None else grid.copy()
    grid["score"] = score(grid, weights or default_weights(cfg))
    return grid, top_sites(grid, cfg["mcda"]["top_n"], cfg["mcda"]["min_spacing_m"])


def sensitivity(cfg, grid, sites):
    """How many of the top sites stay (within the spacing distance) under other weights?"""
    base, change = default_weights(cfg), cfg["mcda"]["sensitivity_change"]
    cases = {"equal weights": dict.fromkeys(CRITERIA, 1.0)}
    for name in CRITERIA:
        cases[f"{name} +{change:.0%}"] = {**base, name: base[name] * (1 + change)}
        cases[f"{name} -{change:.0%}"] = {**base, name: base[name] * (1 - change)}
        cases[f"without {name}"] = {**base, name: 0.0}
    rows = []
    for case, weights in cases.items():
        _, other = run_mcda(cfg, weights, grid)
        kept = sites.distance(other.geometry.union_all()) < cfg["mcda"]["min_spacing_m"]
        rows.append({"case": case, "sites_kept": int(kept.sum()), "of": len(sites)})
    return pd.DataFrame(rows)


def save_map(grid, sites, file):
    """Quick web map to look at the result."""
    shown = grid[["score", "landuse", "community", "geometry"]].round(3).to_crs(CRS_GEO)
    colors = branca.colormap.linear.YlGn_09.scale(0, round(float(grid["score"].max()), 2))
    colors.caption = "Suitability score"
    xmin, ymin, xmax, ymax = shown.total_bounds
    fmap = folium.Map(tiles="Esri.WorldStreetMap", prefer_canvas=True)
    fmap.fit_bounds([[ymin, xmin], [ymax, xmax]])
    folium.GeoJson(
        shown,
        style_function=lambda f: {
            "stroke": False, "fillOpacity": 0.65,
            "fillColor": colors(f["properties"]["score"]) if f["properties"]["score"] > 0 else "#bbbbbb",
        },
        tooltip=folium.GeoJsonTooltip(["score", "landuse", "community"]),
    ).add_to(fmap)
    colors.add_to(fmap)
    chargers = read("chargers").to_crs(CRS_GEO)
    for row in chargers.itertuples():
        folium.CircleMarker(
            [row.geometry.y, row.geometry.x], radius=7, color="black", fill=True,
            fill_color="dodgerblue", fill_opacity=1, tooltip=f"شاحن موجود: {row.name_ar}",
        ).add_to(fmap)
    for row in sites.itertuples():
        folium.Marker(
            [row.lat, row.lon], tooltip=f"#{row.rank} – {row.score:.2f} – {row.landuse} – {row.community}",
            icon=folium.DivIcon(html=(
                '<div style="background:#c0392b;color:#fff;border-radius:50%;width:24px;'
                f'height:24px;line-height:24px;text-align:center;font-weight:bold">{row.rank}</div>'
            ), icon_size=(24, 24), icon_anchor=(12, 12)),
        ).add_to(fmap)
    fmap.save(file)


def main():
    cfg = load_config()
    grid, sites = run_mcda(cfg)
    assert grid.crs.to_epsg() == CRS_METRIC
    checks = sensitivity(cfg, grid, sites)

    try:
        grid.to_file(GPKG, layer="mcda_grid", driver="GPKG")
        sites.to_file(GPKG, layer="top_sites", driver="GPKG")
    except Exception as err:
        sys.exit(f"Cannot write to {GPKG}; if it is open in QGIS, close it and run again.\n{err}")
    checks.to_csv(path("sensitivity"), index=False)
    sites.drop(columns="geometry").to_csv(path("top_sites"), index=False, encoding="utf-8-sig")
    save_map(grid, sites, path("quick_map"))

    print(f"{len(grid)} cells, {grid['excluded'].sum()} excluded, best score {grid['score'].max():.3f}\n")
    print(sites[["rank", "score", "community", "landuse", "lat", "lon"]].round(3).to_string(index=False))
    print("\nSensitivity:\n" + checks.to_string(index=False))


if __name__ == "__main__":
    main()
