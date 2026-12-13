"""Streamlit interface: map, chat, tables and sources.

Run:  .venv\\Scripts\\streamlit run app.py
"""

import base64
import sys
from html import escape
from pathlib import Path

import branca
import folium
import ollama
import pandas as pd
import streamlit as st
import yaml
from streamlit_folium import st_folium

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from nablus_ev import mcda  # noqa: E402
from nablus_ev.agent import ask  # noqa: E402
from nablus_ev.config import CRS_GEO, GPKG, load_config, path  # noqa: E402
from nablus_ev.mcp_server import best_name, describe_sites  # noqa: E402

CFG = load_config()
APP = CFG["app"]
DEFAULTS = {name: round(CFG["weights"][name]["value"] * 100) for name in mcda.CRITERIA}
SCORE_COLORS = ["#DBEAFE", "#93C5FD", "#3B82F6", "#1D4ED8", "#1E3A8A"]  # light to dark
SITE_COLOR, CHARGER_COLOR, EXCLUDED_COLOR, INK = "#E8590C", "#2F9E44", "#9c9c9c", "#0F172A"

# A white lightning bolt for the charger markers
BOLT = ('<svg viewBox="0 0 24 24" width="14" height="14" fill="#fff" style="vertical-align:middle">'
        '<path d="M13 2 4 14h6l-1 8 9-12h-6z"/></svg>')

BLANK_TILE = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

# Three colour groups at most, so that they stay easy to tell apart.
LANDUSE_GROUPS = {
    "commercial": (["commercial", "parking"], "#E8590C"),
    "public": (["public", "industrial"], "#FFD166"),
    "excluded": (["excluded"], "#2F9E44"),
}
PAGES = {"map": "map", "chat": "chat_bubble", "tables": "table_chart", "sources": "book_2"}  # page -> icon
RATING_COLORS = {"excellent": "#2F9E44", "very_good": "#1D6FD8", "good": "#E8590C", "weak": "#5B6576"}
RATINGS = [(limit, name, RATING_COLORS[name]) for name, limit in APP["ratings"].items()]

# Look of the background switch, which lives inside the map's own frame
MAP_STYLE = """<style>
  .leaflet-control-layers { direction: %s; border: 0 !important; border-radius: 12px; padding: 4px !important;
    font: 600 13px "Segoe UI", sans-serif; box-shadow: 0 1px 6px rgba(15, 23, 42, .25); }
  .leaflet-control-layers-list, .leaflet-control-layers-base, .leaflet-control-layers-overlays { display: flex !important; margin: 0; white-space: nowrap; }
  .leaflet-control-layers-separator { display: none !important; }
  .leaflet-control-layers label { margin: 0; padding: 6px 12px; border-radius: 9px; cursor: pointer; color: #334155; }
  .leaflet-control-layers label:has(:checked) { background: #0F1E2E; color: #fff; }
  .leaflet-control-layers label:has(:focus-visible) { outline: 2px solid #3B82F6; }
  .leaflet-control-layers-selector { position: absolute; opacity: 0; }
</style>"""


# ---------- language ----------

LANGUAGES = {"ar": "rtl", "en": "ltr"}  # language -> reading direction
TRANSLATIONS = yaml.safe_load(path("translations").read_text("utf-8"))
lang = st.session_state.setdefault("lang", APP["language"])
direction = LANGUAGES[lang]
start, end = ("right", "left") if direction == "rtl" else ("left", "right")


def t(key, **values):
    """A text of the interface in the chosen language."""
    return TRANSLATIONS[key][lang].format(**values)


st.set_page_config(t("tab_title"), "⚡", layout="wide", initial_sidebar_state="expanded")
st.html(path("style"))
st.html(f"<style>.stApp {{ direction: {direction}; --end: to {end}; }}</style>")


# ---------- data ----------

@st.cache_resource
def load(layer):
    return mcda.read(layer)


@st.cache_data
def landuse_groups():
    """Land use dissolved into the three groups and simplified: the full layer is too big for a web map."""
    landuse = load("landuse")
    groups = {}
    for name, (categories, _) in LANDUSE_GROUPS.items():
        shape = landuse[landuse["category"].isin(categories)].dissolve()[["geometry"]]
        groups[name] = shape.simplify(APP["landuse_simplify_m"]).to_crs(CRS_GEO).to_json()
    return groups


@st.cache_data
def main_roads():
    roads = load("roads")
    roads = roads[roads["highway"].isin(CFG["mcda"]["road_classes"])]
    return roads[["geometry"]].to_crs(CRS_GEO).to_json()


@st.cache_data
def attractors():
    m, pois = CFG["mcda"], load("pois")
    keep = pois["shop"].isin(m["attractor_shops"]) | pois["amenity"].isin(m["attractor_amenities"])
    points = pois[keep].to_crs(CRS_GEO)
    return [(g.y, g.x, best_name(row)) for g, (_, row) in zip(points.geometry, points.iterrows())]


@st.cache_data
def town_names():
    towns = pd.read_csv(path("population"), encoding="utf-8-sig")
    names = dict(zip(towns["name_ar"], towns["name_en"]))
    # combined names used by GeoMOLG for a few polygons
    return names | {"صرة وبيت وزن": "Sarra and Beit Wazan", "اجنسنيا و زواتا": "Ijnisinya and Zawata"}


def localise(df, categories):
    """Town and land-use names in the chosen language."""
    if lang == "ar":
        return df
    df = df.assign(community=df["community"].replace(town_names()),
                   landuse=[t(f"category_{c}") for c in categories])
    if "street" in df:  # some names end with a side, in brackets
        sides = {f"({TRANSLATIONS[f'side_{s}']['ar']})": f"({t(f'side_{s}')})" for s in ("north", "south", "east", "west")}
        for arabic, english in sides.items():
            df["street"] = df["street"].str.replace(arabic, english, regex=False)
    return df


@st.cache_data
def analyse(weights, n):
    """Score the grid with these weights (a tuple, so that Streamlit can cache it)."""
    grid = load("mcda_grid").copy()
    grid["score"] = mcda.score(grid, dict(weights))
    # Named among the ten best, so that a site has the same name whatever the number shown.
    sites = mcda.top_sites(grid, max(n, CFG["mcda"]["top_n"]), CFG["mcda"]["min_spacing_m"])
    rows = pd.DataFrame(describe_sites(sites))
    return grid, sites.head(n), rows.head(n)


@st.cache_data(ttl=APP["models_refresh_s"])
def chat_models():
    names = [m.model for m in ollama.list().models]
    names = [n for n in names if not n.startswith(CFG["rag"]["embedding_model"])]
    default = CFG["llm"]["default_model"]
    return sorted(names, key=lambda n: (n != default, n))


# ---------- map ----------

@st.cache_data
def local_leaflet():
    """The Leaflet map library from assets/ instead of the internet, as (js, css) links."""
    folder = path("leaflet")

    def link(name, mime):
        return f"data:{mime};base64,{base64.b64encode((folder / name).read_bytes()).decode()}"

    return link("leaflet.js", "text/javascript"), link("leaflet.css", "text/css")


def number_icon(text, color, ink):
    return folium.DivIcon(
        icon_size=(26, 26), icon_anchor=(13, 13),
        html=f'<div style="background:{color};color:{ink};border:2px solid #fff;border-radius:50%;'
             f'width:26px;height:26px;line-height:22px;text-align:center;font-weight:bold;'
             f'box-sizing:border-box;direction:ltr">{text}</div>',
    )


@st.cache_data
def city_centre():
    """The map opens on Nablus city; the towns around it are a little zoom-out away."""
    landuse = load("landuse")
    city = pd.concat([landuse[landuse["community"] == CFG["study_area"]["main_city"]].geometry, load("chargers").geometry])
    xmin, ymin, xmax, ymax = city.to_crs(CRS_GEO).total_bounds
    return (ymin + ymax) / 2, (xmin + xmax) / 2


def build_map(grid, rows, shown, opacity):
    """The map with its backgrounds, and a group with everything else on it.

    Only the group changes with the settings, so that Streamlit can replace it
    without sending the user back to the first view.
    """
    fmap = folium.Map(city_centre(), zoom_start=APP["map_zoom"], max_zoom=APP["map_max_zoom"], tiles=None, prefer_canvas=True)
    js, css = local_leaflet()
    fmap.default_js, fmap.default_css = [("leaflet", js)], [("leaflet_css", css)]
    fmap.get_root().header.add_child(folium.Element(MAP_STYLE % direction))

    # The backgrounds are the only thing that needs the internet. Everything else on the map must
    # stay local (no folium.Icon, no colormap.add_to: they download files), or it fails offline.
    for name, options in [("base_map", {"show": False}), ("base_satellite", {}), ("base_names", {"overlay": True})]:
        tiles = APP["backgrounds"][name]
        folium.TileLayer(
            APP["tiles"].format(service=tiles["service"]), attr=APP["tiles_credit"], name=t(name),
            max_native_zoom=tiles["native_zoom"], max_zoom=tiles["max_zoom"], error_tile_url=BLANK_TILE, **options,
        ).add_to(fmap)
    folium.LayerControl("topright", collapsed=False).add_to(fmap)

    group = folium.FeatureGroup(control=False)
    if "score" in shown:
        cells = localise(grid, grid["category"])[["score", "excluded", "landuse", "community", "geometry"]].to_crs(CRS_GEO)
        cells["percent"] = cells["score"].mul(100).round().astype(int)
        colors = branca.colormap.LinearColormap(SCORE_COLORS, vmin=0, vmax=100)
        folium.GeoJson(
            cells.drop(columns="score"),
            style_function=lambda f: {
                "stroke": False, "fillOpacity": opacity,
                "fillColor": EXCLUDED_COLOR if f["properties"]["excluded"]
                else colors(f["properties"]["percent"]),
            },
            tooltip=folium.GeoJsonTooltip(
                ["percent", "landuse", "community"], [t("tip_score"), t("col_landuse"), t("col_town")],
                style=f"direction:{direction}",
            ),
        ).add_to(group)

    if "landuse" in shown:
        for name, shape in landuse_groups().items():
            color = LANDUSE_GROUPS[name][1]
            folium.GeoJson(
                shape, tooltip=t(f"group_{name}"),
                style_function=lambda _, c=color: {"color": c, "weight": 1, "fillColor": c, "fillOpacity": 0.5},
            ).add_to(group)

    if "roads" in shown:
        folium.GeoJson(main_roads(), style_function=lambda _: {"color": "#94A3B8", "weight": 2, "opacity": 0.8}).add_to(group)

    if "attractors" in shown:
        for lat, lon, name in attractors():
            folium.CircleMarker([lat, lon], radius=4, color="#fff", weight=1, fill_color=INK,
                                fill_opacity=0.8, tooltip=name).add_to(group)

    if "chargers" in shown:
        for c in load("chargers").itertuples():
            folium.Marker([c.lat, c.lon], icon=number_icon(BOLT, CHARGER_COLOR, "#fff"),
                          tooltip=t("tip_charger", name=t(f"charger_{c.charger_id}"))).add_to(group)

    if "sites" in shown:
        for row in rows.itertuples():
            folium.Marker(
                [row.lat, row.lon], icon=number_icon(row.rank, SITE_COLOR, "#fff"),
                tooltip=t("tip_site", rank=row.rank, score=row.score_percent, place=row.place, landuse=row.landuse),
            ).add_to(group)

    for lat, lon, name in st.session_state.get("chat_points", []):
        folium.Marker([lat, lon], tooltip=name, icon=number_icon("★", INK, "#fff")).add_to(group)
    return fmap, group


# ---------- sidebar ----------

def reset_weights():
    for name, value in DEFAULTS.items():
        st.session_state[f"w_{name}"] = value


try:
    load("mcda_grid")
except Exception:  # no gpkg yet, or mcda.py has not been run
    st.error(t("not_ready", file=GPKG.name))
    st.stop()

def icon(name, background="", color=""):
    style = f' style="background:{background};color:{color}"' if background else ""
    return f'<span class="icon"{style}>{name}</span>'


with st.sidebar:
    st.html(f'<div class="brand">{icon("bolt")}<div><b>{t("brand")}</b>'
            f'<small>{t("brand_sub")}</small></div></div>')

    try:
        models = chat_models()
    except Exception:
        models = []
    status = f'<span class="dot">{t("model_connected")}</span>' if models else ""
    st.html(f'<div class="side-title">{t("model")}{status}</div>')
    if models:
        model = st.selectbox(t("model"), models, key="model", label_visibility="collapsed")
    else:
        model = None
        st.warning(t("no_model"))

    # What the assistant changed in its last answer. A slider can only be moved before it is drawn.
    for key, value in st.session_state.pop("from_chat", {}).items():
        st.session_state[key] = value

    st.html(f'<div class="side-title">{t("layers")}</div>')
    for key, on in APP["layers"].items():
        st.session_state.setdefault(f"layer_{key}", on)
    shown = {
        key for key in APP["layers"]
        if st.toggle(t(f"layer_{key}"), key=f"layer_{key}")
    }
    st.session_state.setdefault("transparency", APP["transparency"])
    st.html(f'<div class="weight">{t("transparency")}<b>{st.session_state["transparency"]}%</b></div>')
    transparency = st.slider(t("transparency"), 0, 100, step=APP["transparency_step"], key="transparency",
                             disabled="score" not in shown, label_visibility="collapsed")

    for name in mcda.CRITERIA:
        st.session_state.setdefault(f"w_{name}", DEFAULTS[name])
    total = sum(st.session_state[f"w_{name}"] for name in mcda.CRITERIA)
    st.html(f'<div class="side-title">{t("weights")}'
            f'<span class="{"ok" if total == 100 else "warn"}">{t("weights_total", total=total)}</span></div>')
    for name in mcda.CRITERIA:
        st.html(f'<div class="weight" title="{escape(t(f"why_{name}"))}">{t(f"criterion_{name}")}'
                f'<b>{st.session_state[f"w_{name}"]}%</b></div>')
        st.slider(t(f"criterion_{name}"), 0, 100, step=APP["weight_step"], key=f"w_{name}", label_visibility="collapsed")
    st.button(t("weights_reset"), key="reset", on_click=reset_weights, width="stretch")

    st.html(f'<div class="side-title">{t("n_sites")}</div>')
    st.session_state.setdefault("n_sites", CFG["mcda"]["top_n"])
    n_sites = st.number_input(t("n_sites"), 1, APP["max_sites"], key="n_sites", label_visibility="collapsed")
    st.button(t("update"), key="update", type="primary", width="stretch")
    debug = st.toggle(t("debug"), key="debug")

weights = {name: st.session_state[f"w_{name}"] for name in mcda.CRITERIA}
if not sum(weights.values()):
    st.error(t("weights_zero"))
    st.stop()
grid, sites, rows = analyse(tuple(weights.items()), n_sites)
rows = localise(rows, sites["category"])
rows["place"] = rows["street"].fillna(rows["community"])

# ---------- page ----------


def go_to(page):
    st.session_state["page"] = page


def show_site(lat, lon):
    st.session_state["focus"] = (lat, lon)


def rating(score):
    return t("rating_" + next(name for limit, name, _ in RATINGS if score >= limit))


st.session_state.setdefault("page", "map")
title, nav = st.columns(2, vertical_alignment="center")
title.html(f'<div class="page-title">{t("title")}</div><div class="page-sub">{t("subtitle")}</div>')
with nav.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
    st.segmented_control(t("language"), list(LANGUAGES), required=True, format_func=str.upper, key="lang",
                         label_visibility="collapsed")
    page = st.segmented_control(t("navigation"), list(PAGES), required=True, key="page", label_visibility="collapsed",
                                format_func=lambda name: f":material/{PAGES[name]}: {t(f'page_{name}')}")

people = pd.read_csv(path("population"), encoding="utf-8-sig")
st.html('<div class="kpis">' + "".join(
    f'<div class="kpi">{icon(symbol, background, color)}<div><small>{label}</small><b>{value}</b></div></div>'
    for symbol, background, color, label, value in [
        ("bolt", "#E6F6EA", "#2F9E44", t("kpi_chargers"), len(load("chargers"))),
        ("location_on", "#FFEFE3", "#E8590C", t("kpi_sites"), len(rows)),
        ("group", "#E4EFFD", "#1D6FD8", t("kpi_people"), f"{people['population_2017'].sum():,}"),
        ("bar_chart", "#EEE9FD", "#6941C6", t("kpi_best"), f"{rows['score_percent'].max()}%"),
    ]) + "</div>")


def map_legend():
    scale, marks = "", []
    if "score" in shown:
        scale = f'<div class="bar"></div><div class="ends"><span>{t("legend_low")}</span><span>{t("legend_high")}</span></div>'
        marks.append((EXCLUDED_COLOR, t("legend_excluded")))
    if "sites" in shown:
        marks.append((SITE_COLOR, t("legend_site")))
    if "chargers" in shown:
        marks.append((CHARGER_COLOR, t("legend_charger")))
    if "landuse" in shown:
        marks += [(color, t(f"group_{name}")) for name, (_, color) in LANDUSE_GROUPS.items()]
    if st.session_state.get("chat_points"):
        marks.append((INK, t("legend_chat")))
    marks = "".join(f'<div class="row"><i style="background:{color}"></i>{text}</div>' for color, text in marks)
    st.html(f'<div class="legend"><b>{t("legend")}</b>{scale}{marks}</div>')


if page == "map":
    if weights != DEFAULTS:
        total = sum(weights.values())
        changed = ", ".join(f"{t(f'criterion_{k}')} {v / total:.0%}" for k, v in weights.items())
        st.info(t("weights_changed", weights=changed))
    map_column, list_column = st.columns([3, 1])
    focus = st.session_state.get("focus")
    with list_column, st.container(key="site_list", height=APP["map_height"] + 2):
        st.subheader(t("best_sites"), anchor=False)
        st.html(f'<div class="hint">{t("best_sites_hint")}</div>')
        for row, score in zip(rows.itertuples(), sites["score"]):
            with st.container(key=f"pick_{row.rank}"):
                st.html(f'<div class="site{" on" if focus == (row.lat, row.lon) else ""}"><div class="top">'
                        f'<span class="num">{row.rank}</span>{escape(row.place)}'
                        f'<span class="val">{score:.2f}</span></div>'
                        f'<div class="track"><div style="width:{score:.0%}"></div></div></div>')
                st.button(t("zoom_to", rank=row.rank), key=f"zoom_{row.rank}",
                          on_click=show_site, args=(row.lat, row.lon))
    with map_column, st.container(key="map_card"):
        fmap, group = build_map(grid, rows, shown, 1 - transparency / 100)
        st_folium(fmap, feature_group_to_add=group, center=focus, zoom=APP["site_zoom"] if focus else None,
                  height=APP["map_height"], use_container_width=True, returned_objects=[])
        with st.container(key="map_legend"):
            map_legend()


def points_in(tools):
    """Every location mentioned in the tool results, to show on the map."""
    points = []
    for tool in tools:
        result = tool["result"]
        for item in [result, *result.get("sites", []), *result.get("chargers", [])]:
            if "lat" in item and "lon" in item:
                name = item.get("name") or item.get("place") or item.get("street") or item.get("community")
                points.append((item["lat"], item["lon"], name or ""))
    return points


def chips(message):
    """What the answer is based on, as small labels. Hovering over a regulation shows its text."""
    labels = [(s["citation"], s["text"]) for s in message.get("sources", [])]
    used = {tool["name"] for tool in message.get("tools", [])}
    if used & {"run_mcda", "top_sites", "score_location"}:
        labels.append((t("chip_changed" if message.get("weights") != DEFAULTS else "chip_analysis"), ""))
    if message.get("updated"):
        labels.append((t("chip_updated"), ""))
    if labels:
        st.html('<div class="chips">' + "".join(
            f'<span class="chip" title="{escape(text)}">{icon("book_2")}{escape(label)}</span>'
            for label, text in labels) + "</div>")


def show_message(message, number):
    role = "user" if message["role"] == "user" else "bot"
    with (st.container(key=f"msg_{role}_{number}"),
          st.chat_message(message["role"], avatar=":material/bolt:" if role == "bot" else None)):
        st.markdown(message["content"])
        chips(message)
        points = points_in(message.get("tools", []))
        if points and st.button(t("show_on_map"), icon=":material/map:", type="primary", key=f"show_{number}",
                                on_click=go_to, args=("map",)):
            st.session_state["chat_points"] = points
            st.rerun(scope="app")
        if debug:
            for tool in message.get("tools", []):
                st.json({"tool": tool["name"], "arguments": tool["arguments"], "result": tool["result"]}, expanded=False)


def setting_changes(settings):
    """Sidebar values that the assistant changed: {widget key: new value}."""
    new = {f"w_{name}": int(value) for name, value in settings["weights"].items()}
    new |= {f"layer_{key}": key in settings["visible"] for key in APP["layers"]}
    return {key: value for key, value in new.items() if st.session_state[key] != value}


@st.fragment  # so that chatting does not redraw the page
def chat():
    messages = st.session_state.setdefault("messages", [])
    box = st.container()
    question = None
    with st.container(key="examples", horizontal=True):
        for number in (1, 2, 3):
            example = t(f"example_{number}")
            if st.button(example, key=f"example_{number}", disabled=model is None):
                question = example
    with st.container():  # inside a container the box stays in the card, not at the bottom of the window
        question = st.chat_input(t("ask_here"), disabled=model is None) or question
    st.html(f'<div class="hint">{t("chat_hint")}</div>')
    with box:
        for number, message in enumerate(messages):
            show_message(message, number)
        if question:
            show_message({"role": "user", "content": question}, len(messages))
            with (st.container(key="msg_bot_new"), st.chat_message("assistant", avatar=":material/bolt:"),
                  st.spinner(t("thinking"))):
                changes = {}
                try:
                    answer = ask(question, model, messages, weights, [key for key in APP["layers"] if key in shown])
                    changes = setting_changes(answer.settings)
                    reply = {"role": "assistant", "content": answer.text, "tools": answer.tools, "sources": answer.sources,
                             "weights": answer.settings["weights"], "updated": bool(changes)}
                except Exception as err:  # keep the page alive if Ollama stops (it was already tried twice)
                    text = t("chat_memory" if "memory" in str(err).lower() else "chat_error")
                    reply = {"role": "assistant", "content": f"{text}\n\n`{err}`"}
            messages += [{"role": "user", "content": question}, reply]
            if changes:  # the sidebar and the map are outside this fragment
                st.session_state["from_chat"] = changes
                st.rerun(scope="app")
            st.rerun(scope="fragment")


if page == "chat":
    with st.container(key="card_chat"):
        chat()


def show_table(df, **config):
    """A table that reads in the direction of the language. config is given by column name."""
    columns = {c: st.column_config.Column(alignment=start) for c in df.columns} | config
    order = list(df.columns) if direction == "ltr" else list(df.columns)[::-1]
    st.dataframe(df, hide_index=True, column_order=order, column_config=columns)


def case_name(case):
    """A row of sensitivity.csv, e.g. "road_access +25%" or "without road_access"."""
    if case == "equal weights":
        return t("case_equal")
    for name in mcda.CRITERIA:
        if case == f"without {name}":
            return t("case_without", criterion=t(f"criterion_{name}"))
        case = case.replace(f"{name} ", t(f"criterion_{name}") + " ")
    return case


if page == "tables":
    with st.container(key="card_sites"):
        left, right = st.columns([5, 1], vertical_alignment="center")
        left.subheader(t("table_sites"), anchor=False)
        table = rows.drop(columns="place").fillna({"street": "–"}).rename(columns={
            "rank": t("col_rank"), "score_percent": t("col_score"), "street": t("col_street"),
            "community": t("col_town"), "landuse": t("col_landuse"), "meters_to_nearest_charger": t("col_distance"),
        })
        right.download_button(t("download_csv"), table.to_csv(index=False).encode("utf-8-sig"), "top_sites.csv", "text/csv",
                              icon=":material/download:", width="stretch")
        view = table[[t("col_rank"), t("col_street"), t("col_town")]].copy()
        view[t("col_suitability")] = sites["score"].to_numpy()
        view[t("col_rating")] = [[rating(score)] for score in sites["score"]]
        view[[t("col_landuse"), t("col_distance")]] = table[[t("col_landuse"), t("col_distance")]]
        show_table(view, **{
            t("col_street"): st.column_config.Column(alignment="right"),  # Arabic in both languages
            t("col_suitability"): st.column_config.ProgressColumn(format="%.2f", min_value=0, max_value=1),
            t("col_rating"): st.column_config.MultiselectColumn(
                options=[t(f"rating_{name}") for _, name, _ in RATINGS], color=[color for *_, color in RATINGS]),
        })

    with st.container(key="card_chargers"):
        st.subheader(t("table_chargers"), anchor=False)
        chargers = load("chargers")
        show_table(pd.DataFrame({
            "#": chargers["charger_id"], t("col_site"): [t(f"charger_{i}") for i in chargers["charger_id"]],
            t("col_lat"): chargers["lat"], t("col_lon"): chargers["lon"],
        }))

    with st.container(key="card_detail"):
        st.subheader(t("table_detail"), anchor=False)
        detail = (sites[[f"c_{name}" for name in mcda.CRITERIA]] * 100).round().astype(int)
        detail.columns = [t(f"criterion_{name}") for name in mcda.CRITERIA]
        detail.insert(0, t("col_rank"), sites["rank"])
        show_table(detail)

    left, right = st.columns(2)
    with left, st.container(key="card_people"):
        st.subheader(t("table_people"), anchor=False)
        show_table(pd.DataFrame({t("col_community"): people[f"name_{lang}"], t("col_people"): people["population_2017"]}))
    checks = path("sensitivity")
    if checks.exists():
        with right, st.container(key="card_stability"):
            st.subheader(t("table_stability"), anchor=False)
            st.html(f'<div class="hint">{t("stability_hint")}</div>')
            checks = pd.read_csv(checks)
            show_table(pd.DataFrame({t("col_change"): checks["case"].map(case_name),
                                     t("col_kept"): checks["sites_kept"], t("col_of"): checks["of"]}))

if page == "sources":
    documents = {filename: t("doc_" + Path(filename).stem) for filename in CFG["rag"]["documents"]}
    cards = [  # kind, its colours, year, title, what it is used for, link
        ("plans", "#E4EFFD", "#1D4ED8", t("source_plans_year"), t("source_plans"), t("source_plans_use"),
         '<a href="https://geomolg.ps">geomolg.ps</a>'),
        ("people", "#E6F6EA", "#2F7D3B", "2017", t("source_people"), t("source_people_use"),
         f'<a href="https://www.pcbs.gov.ps/Downloads/book2364.pdf">{t("source_people_link")}</a>'),
        ("osm", "#FFEFE3", "#B8460A", "HOT Export", t("source_osm"), t("source_osm_use"),
         f'<a href="https://www.openstreetmap.org/copyright">{t("source_osm_link")}</a>'),
        ("field", "#EEF2F7", "#334155", "2026", t("source_field"), t("source_field_use"), ""),
    ] + [
        ("law", "#EEE9FD", "#6941C6", title.split()[-1], title, t("source_law_use"), "")
        for title in documents.values()
    ]
    st.html('<div class="sources">' + "".join(
        f'<div class="source"><div class="head"><span class="badge" style="background:{back};color:{color}">'
        f'{t(f"kind_{kind}")}</span>{year}</div><b>{title}</b><p>{use} {link}</p></div>'
        for kind, back, color, year, title, use, link in cards) + "</div>")

    with st.container(key="card_documents"):
        st.subheader(t("documents"), anchor=False)
        for filename, title in documents.items():
            st.download_button(title, (path("regulations") / filename).read_bytes(), filename, "application/pdf", key=filename,
                               icon=":material/picture_as_pdf:")

    with st.container(key="card_weights"):
        st.subheader(t("weights_reasons"), anchor=False)
        for name in mcda.CRITERIA:
            w = CFG["weights"][name]
            studies = ", ".join(f"{s} = {v:.0%}" for s, v in w["literature"].items())
            st.markdown(f"**{t(f'criterion_{name}')} ({w['value']:.0%}):** {t(f'why_{name}')}  \n"
                        + t("from_studies", studies=studies))
        st.markdown(f"**{t('studies')}**")
        for key, text in CFG["sources"].items():
            st.markdown(f"- `{key}`: {text}")
