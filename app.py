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
from streamlit_folium import st_folium

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from nablus_ev import mcda  # noqa: E402
from nablus_ev.agent import ask  # noqa: E402
from nablus_ev.config import CRS_GEO, GPKG, PROCESSED, RAW, load_config  # noqa: E402
from nablus_ev.mcp_server import best_name, describe_sites  # noqa: E402

CFG = load_config()
DEFAULTS = {name: round(CFG["weights"][name]["value"] * 100) for name in mcda.CRITERIA}
LABELS = {name: CFG["weights"][name]["label"] for name in mcda.CRITERIA}

# Shorter names for the sidebar (config.yaml keeps the full ones)
SHORT_LABELS = {
    "road_access": "القرب من الطرق", "attractors": "نقاط الاهتمام", "landuse": "استعمال الأرض",
    "population": "الكثافة السكانية", "coverage_gap": "البعد عن الشواحن", "grid_power": "القرب من محطة الكهرباء",
}

SCORE_COLORS = ["#DBEAFE", "#93C5FD", "#3B82F6", "#1D4ED8", "#1E3A8A"]  # light to dark
SITE_COLOR, CHARGER_COLOR, EXCLUDED_COLOR, INK = "#E8590C", "#2F9E44", "#9c9c9c", "#0F172A"

# A white lightning bolt for the charger markers
BOLT = ('<svg viewBox="0 0 24 24" width="14" height="14" fill="#fff" style="vertical-align:middle">'
        '<path d="M13 2 4 14h6l-1 8 9-12h-6z"/></svg>')

BLANK_TILE = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

# Three colour groups at most, so that they stay easy to tell apart.
LANDUSE_GROUPS = {
    "تجاري ومواقف سيارات": (["commercial", "parking"], "#E8590C"),
    "مباني عامة وصناعي": (["public", "industrial"], "#FFD166"),
    "مستثنى (مقابر، آثار، وديان، زراعي...)": (["excluded"], "#2F9E44"),
}
EXAMPLES = [
    "شو أفضل 3 مواقع لشواحن جديدة؟",
    "قيّم موقع جامعة النجاح لشاحن",
    "قديش مدة ترخيص محطة الشحن؟",
    "لو خلينا وزن السكان 50 شو بتصير أفضل المواقع؟",
]
PAGES = {
    "map": ":material/map: الخريطة",
    "chat": ":material/chat_bubble: المساعد",
    "tables": ":material/table_chart: الجداول",
    "sources": ":material/book_2: المصادر",
}
RATINGS = [(0.82, "ممتاز", "#2F9E44"), (0.70, "جيد جدًا", "#1D6FD8"), (0.50, "جيد", "#E8590C"), (0, "ضعيف", "#5B6576")]

# Look of the background switch, which lives inside the map's own frame
MAP_STYLE = """<style>
  .leaflet-control-layers { direction: rtl; border: 0 !important; border-radius: 12px; padding: 4px !important;
    font: 600 13px "Segoe UI", sans-serif; box-shadow: 0 1px 6px rgba(15, 23, 42, .25); }
  .leaflet-control-layers-list, .leaflet-control-layers-base, .leaflet-control-layers-overlays { display: flex !important; margin: 0; white-space: nowrap; }
  .leaflet-control-layers-separator { display: none !important; }
  .leaflet-control-layers label { margin: 0; padding: 6px 12px; border-radius: 9px; cursor: pointer; color: #334155; }
  .leaflet-control-layers label:has(:checked) { background: #0F1E2E; color: #fff; }
  .leaflet-control-layers label:has(:focus-visible) { outline: 2px solid #3B82F6; }
  .leaflet-control-layers-selector { position: absolute; opacity: 0; }
</style>"""

st.set_page_config("شواحن السيارات الكهربائية في نابلس", "⚡", layout="wide", initial_sidebar_state="expanded")
st.html(Path(__file__).resolve().parent / "assets" / "style.css")
st.html("<style>.stApp { direction: rtl; --end: to left; }</style>")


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
        groups[name] = shape.simplify(5).to_crs(CRS_GEO).to_json()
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
def analyse(weights, n):
    """Score the grid with these weights (a tuple, so that Streamlit can cache it)."""
    grid = load("mcda_grid").copy()
    grid["score"] = mcda.score(grid, dict(weights))
    sites = mcda.top_sites(grid, n, CFG["mcda"]["min_spacing_m"])
    return grid, sites, pd.DataFrame(describe_sites(sites))


@st.cache_data(ttl=60)
def chat_models():
    names = [m.model for m in ollama.list().models]
    names = [n for n in names if not n.startswith(CFG["rag"]["embedding_model"])]
    default = CFG["llm"]["default_model"]
    return sorted(names, key=lambda n: (n != default, n))


# ---------- map ----------

@st.cache_data
def local_leaflet():
    """The Leaflet map library from assets/ instead of the internet, as (js, css) links."""
    folder = Path(__file__).resolve().parent / "assets" / "leaflet"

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
    city = pd.concat([landuse[landuse["community"] == "نابلس"].geometry, load("chargers").geometry])
    xmin, ymin, xmax, ymax = city.to_crs(CRS_GEO).total_bounds
    return (ymin + ymax) / 2, (xmin + xmax) / 2


def build_map(grid, rows, shown, opacity):
    """The map with its backgrounds, and a group with everything else on it.

    Only the group changes with the settings, so that Streamlit can replace it
    without sending the user back to the first view.
    """
    fmap = folium.Map(city_centre(), zoom_start=14, max_zoom=19, tiles=None, prefer_canvas=True)
    js, css = local_leaflet()
    fmap.default_js, fmap.default_css = [("leaflet", js)], [("leaflet_css", css)]
    fmap.get_root().header.add_child(folium.Element(MAP_STYLE))

    # The backgrounds are the only thing that needs the internet. Everything else on the map must
    # stay local (no folium.Icon, no colormap.add_to: they download files), or it fails offline.
    # Beyond max_native_zoom Esri has no picture of Nablus, so the last one is enlarged.
    # Street names are hidden after zoom 16, where they would only be a blur.
    for path, name, native_zoom, options in [
        ("Canvas/World_Light_Gray_Base", "خريطة", 16, {"show": False, "max_zoom": 19}),
        ("World_Imagery", "قمر صناعي", 18, {"max_zoom": 19}),
        ("Reference/World_Transportation", "أسماء الشوارع", 15, {"overlay": True, "max_zoom": 16}),
    ]:
        folium.TileLayer(
            f"https://server.arcgisonline.com/ArcGIS/rest/services/{path}/MapServer/tile/{{z}}/{{y}}/{{x}}",
            attr="Esri, Maxar, Earthstar Geographics", name=name, max_native_zoom=native_zoom,
            error_tile_url=BLANK_TILE, **options,
        ).add_to(fmap)
    folium.LayerControl("topright", collapsed=False).add_to(fmap)

    group = folium.FeatureGroup(control=False)
    if "score" in shown:
        cells = grid[["score", "excluded", "landuse", "community", "geometry"]].to_crs(CRS_GEO)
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
                ["percent", "landuse", "community"], ["العلامة %", "نوع الأرض", "البلدة"],
                style="direction:rtl",
            ),
        ).add_to(group)

    if "landuse" in shown:
        for name, shape in landuse_groups().items():
            color = LANDUSE_GROUPS[name][1]
            folium.GeoJson(
                shape, tooltip=name,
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
                          tooltip=f"شاحن موجود: {c.name_ar}").add_to(group)

    if "sites" in shown:
        for row in rows.itertuples():
            folium.Marker(
                [row.lat, row.lon], icon=number_icon(row.rank, SITE_COLOR, "#fff"),
                tooltip=f"موقع مقترح {row.rank}: {row.score_percent}% – {row.street or row.community} – {row.landuse}",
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
    st.error(f"البيانات مش جاهزة ({GPKG.name}). شغّل prep.py وبعده mcda.py.")
    st.stop()

def icon(name, background="", color=""):
    style = f' style="background:{background};color:{color}"' if background else ""
    return f'<span class="icon"{style}>{name}</span>'


with st.sidebar:
    st.html(f'<div class="brand">{icon("bolt")}<div><b>شواحن نابلس</b>'
            '<small>تحليل ملاءمة المواقع · GIS + AI</small></div></div>')

    try:
        models = chat_models()
    except Exception:
        models = []
    status = '<span class="dot">متصل محليًا</span>' if models else ""
    st.html(f'<div class="side-title">النموذج اللغوي{status}</div>')
    if models:
        model = st.selectbox("النموذج اللغوي", models, label_visibility="collapsed")
    else:
        model = None
        st.warning("Ollama مش شغّال أو ما فيه موديلات. الخريطة والجداول شغّالة، بس المحادثة لا.")

    st.html('<div class="side-title">طبقات الخريطة</div>')
    shown = {
        key for key, label, on in [
            ("score", "درجة الملاءمة", True),
            ("sites", "المواقع المقترحة", True),
            ("chargers", "الشواحن القائمة", True),
            ("roads", "الطرق الرئيسية", True),
            ("landuse", "استعمالات الأراضي", False),
            ("attractors", "نقاط الاهتمام", False),
        ] if st.toggle(label, on, key=f"layer_{key}")
    }
    st.session_state.setdefault("transparency", 45)
    st.html(f'<div class="weight">شفافية الملاءمة<b>{st.session_state["transparency"]}%</b></div>')
    transparency = st.slider("شفافية طبقة الملاءمة %", 0, 100, step=5, key="transparency",
                             disabled="score" not in shown, label_visibility="collapsed")

    for name in mcda.CRITERIA:
        st.session_state.setdefault(f"w_{name}", DEFAULTS[name])
    total = sum(st.session_state[f"w_{name}"] for name in mcda.CRITERIA)
    st.html(f'<div class="side-title">أوزان المعايير'
            f'<span class="{"ok" if total == 100 else "warn"}">المجموع {total}%</span></div>')
    for name in mcda.CRITERIA:
        st.html(f'<div class="weight" title="{escape(CFG["weights"][name]["why"])}">{SHORT_LABELS[name]}'
                f'<b>{st.session_state[f"w_{name}"]}%</b></div>')
        st.slider(LABELS[name], 0, 100, step=5, key=f"w_{name}", label_visibility="collapsed")
    st.button("إعادة الأوزان الافتراضية", on_click=reset_weights, width="stretch")

    st.html('<div class="side-title">عدد المواقع المقترحة</div>')
    n_sites = st.number_input("عدد المواقع المقترحة", 1, 20, CFG["mcda"]["top_n"], label_visibility="collapsed")
    st.button("تحديث التحليل", type="primary", width="stretch")
    debug = st.toggle("عرض تفاصيل الأدوات (debug)", key="debug")

weights = {name: st.session_state[f"w_{name}"] for name in mcda.CRITERIA}
if not sum(weights.values()):
    st.error("لازم يكون وزن واحد على الأقل أكبر من صفر.")
    st.stop()
grid, sites, rows = analyse(tuple(weights.items()), n_sites)

# ---------- page ----------


def go_to(page):
    st.session_state["page"] = page


def show_site(lat, lon):
    st.session_state["focus"] = (lat, lon)


def rating(score):
    return next(label for limit, label, _ in RATINGS if score >= limit)


st.session_state.setdefault("page", "map")
title, nav = st.columns([3, 2], vertical_alignment="center")
title.html('<div class="page-title">أنسب مواقع شواحن السيارات الكهربائية في نابلس</div>'
           '<div class="page-sub">مخطط نابلس الهيكلي + 14 تجمعًا مجاورًا · 62.8 كم² · تحليل متعدد المعايير (MCDA)</div>')
with nav.container(horizontal=True, horizontal_alignment="right"):
    page = st.segmented_control("التنقل", list(PAGES), required=True, format_func=PAGES.get, key="page",
                                label_visibility="collapsed")

people = pd.read_csv(RAW / "pcbs_population_2017.csv", encoding="utf-8-sig")
st.html('<div class="kpis">' + "".join(
    f'<div class="kpi">{icon(symbol, background, color)}<div><small>{label}</small><b>{value}</b></div></div>'
    for symbol, background, color, label, value in [
        ("bolt", "#E6F6EA", "#2F9E44", "شواحن قائمة", len(load("chargers"))),
        ("location_on", "#FFEFE3", "#E8590C", "مواقع مقترحة", len(rows)),
        ("group", "#E4EFFD", "#1D6FD8", "سكان منطقة الدراسة (2017)", f"{people['population_2017'].sum():,}"),
        ("bar_chart", "#EEE9FD", "#6941C6", "أعلى درجة ملاءمة", f"{rows['score_percent'].max()}%"),
    ]) + "</div>")


def map_legend():
    scale, marks = "", []
    if "score" in shown:
        scale = '<div class="bar"></div><div class="ends"><span>ملاءمة منخفضة</span><span>عالية</span></div>'
        marks.append((EXCLUDED_COLOR, "أرض مستثناة"))
    if "sites" in shown:
        marks.append((SITE_COLOR, "موقع مقترح (مرقّم حسب الترتيب)"))
    if "chargers" in shown:
        marks.append((CHARGER_COLOR, "شاحن قائم"))
    if "landuse" in shown:
        marks += [(color, f"أرض: {name}") for name, (_, color) in LANDUSE_GROUPS.items()]
    if st.session_state.get("chat_points"):
        marks.append((INK, "★ نتيجة آخر سؤال بالمحادثة"))
    marks = "".join(f'<div class="row"><i style="background:{color}"></i>{text}</div>' for color, text in marks)
    st.html(f'<div class="legend"><b>مفتاح الخريطة</b>{scale}{marks}</div>')


if page == "map":
    if weights != DEFAULTS:
        total = sum(weights.values())
        st.info("هاي النتيجة بأوزان معدّلة: " + "، ".join(f"{LABELS[k]} {v / total:.0%}" for k, v in weights.items()))
    map_column, list_column = st.columns([3, 1])
    focus = st.session_state.get("focus")
    with list_column, st.container(key="site_list", height=602):
        st.subheader("أفضل المواقع", anchor=False)
        st.html('<div class="hint">اضغط على موقع لتكبير الخريطة عليه. الدرجات بتتغيّر مع الأوزان.</div>')
        for row, score in zip(rows.itertuples(), sites["score"]):
            with st.container(key=f"pick_{row.rank}"):
                st.html(f'<div class="site{" on" if focus == (row.lat, row.lon) else ""}"><div class="top">'
                        f'<span class="num">{row.rank}</span>{escape(row.street if isinstance(row.street, str) else row.community)}'
                        f'<span class="val">{score:.2f}</span></div>'
                        f'<div class="track"><div style="width:{score:.0%}"></div></div></div>')
                st.button(f"كبّر الخريطة على الموقع {row.rank}", key=f"zoom_{row.rank}",
                          on_click=show_site, args=(row.lat, row.lon))
    with map_column, st.container(key="map_card"):
        fmap, group = build_map(grid, rows, shown, 1 - transparency / 100)
        st_folium(fmap, feature_group_to_add=group, center=focus, zoom=17 if focus else None,
                  height=600, use_container_width=True, returned_objects=[])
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
    if "run_mcda" in used:
        labels.append(("تحليل الملاءمة · أوزان معدّلة", ""))
    elif used & {"top_sites", "score_location"}:
        labels.append(("تحليل الملاءمة · الأوزان الأصلية", ""))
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
        if points and st.button("اعرض على الخريطة", icon=":material/map:", type="primary", key=f"show_{number}",
                                on_click=go_to, args=("map",)):
            st.session_state["chat_points"] = points
            st.rerun(scope="app")
        if debug:
            for tool in message.get("tools", []):
                st.json({"tool": tool["name"], "arguments": tool["arguments"], "result": tool["result"]}, expanded=False)


@st.fragment  # so that chatting does not redraw the page
def chat():
    messages = st.session_state.setdefault("messages", [])
    box = st.container()
    question = None
    with st.container(key="examples", horizontal=True):
        for example in EXAMPLES:
            if st.button(example, disabled=model is None):
                question = example
    with st.container():  # inside a container the box stays in the card, not at the bottom of the window
        question = st.chat_input("اسأل عن المواقع أو أنظمة الترخيص...", disabled=model is None) or question
    st.html('<div class="hint">المساعد بيستخدم الأوزان الأصلية، إلا إذا طلبت منه يغيّرها. الجواب بياخد 10 لـ 35 ثانية.</div>')
    with box:
        for number, message in enumerate(messages):
            show_message(message, number)
        if question:
            show_message({"role": "user", "content": question}, len(messages))
            with (st.container(key="msg_bot_new"), st.chat_message("assistant", avatar=":material/bolt:"),
                  st.spinner("بفكّر...")):
                try:
                    answer = ask(question, model, messages)
                    reply = {"role": "assistant", "content": answer.text, "tools": answer.tools, "sources": answer.sources}
                except Exception as err:  # keep the page alive if Ollama stops
                    reply = {"role": "assistant", "content": f"صار خطأ، تأكد إن Ollama شغّال وجرّب مرة ثانية.\n\n`{err}`"}
            messages += [{"role": "user", "content": question}, reply]
            st.rerun(scope="fragment")


if page == "chat":
    with st.container(key="card_chat"):
        chat()


def show_table(df, **config):
    """A table that reads from right to left."""
    columns = {c: st.column_config.Column(alignment="right") for c in df.columns} | config
    st.dataframe(df, hide_index=True, column_order=list(df.columns)[::-1], column_config=columns)


if page == "tables":
    with st.container(key="card_sites"):
        left, right = st.columns([5, 1], vertical_alignment="center")
        left.subheader("المواقع المقترحة حسب الترتيب", anchor=False)
        table = rows.fillna({"street": "–"}).rename(columns={
            "rank": "الترتيب", "score_percent": "العلامة %", "street": "أقرب شارع", "community": "البلدة",
            "landuse": "نوع الأرض", "meters_to_nearest_charger": "متر لأقرب شاحن",
        })
        right.download_button("تنزيل CSV", table.to_csv(index=False).encode("utf-8-sig"), "top_sites.csv", "text/csv",
                              icon=":material/download:", width="stretch")
        view = table[["الترتيب", "أقرب شارع", "البلدة"]].copy()
        view["درجة الملاءمة"] = sites["score"].to_numpy()
        view["التقييم"] = [[rating(score)] for score in sites["score"]]
        view[["نوع الأرض", "متر لأقرب شاحن"]] = table[["نوع الأرض", "متر لأقرب شاحن"]]
        show_table(view, **{
            "درجة الملاءمة": st.column_config.ProgressColumn(format="%.2f", min_value=0, max_value=1),
            "التقييم": st.column_config.MultiselectColumn(
                options=[label for _, label, _ in RATINGS], color=[color for *_, color in RATINGS]),
        })

    with st.container(key="card_chargers"):
        st.subheader("الشواحن القائمة", anchor=False)
        chargers = pd.DataFrame(load("chargers")[["charger_id", "name_ar", "lat", "lon"]])
        show_table(chargers.rename(columns={
            "charger_id": "#", "name_ar": "الموقع", "lat": "خط العرض", "lon": "خط الطول"}))

    with st.container(key="card_detail"):
        st.subheader("علامة كل معيار (%)", anchor=False)
        detail = (sites[[f"c_{name}" for name in mcda.CRITERIA]] * 100).round().astype(int)
        detail.columns = [SHORT_LABELS[name] for name in mcda.CRITERIA]
        detail.insert(0, "الترتيب", sites["rank"])
        show_table(detail)

    left, right = st.columns(2)
    with left, st.container(key="card_people"):
        st.subheader("عدد السكان (تعداد 2017)", anchor=False)
        show_table(people[["name_ar", "population_2017"]].rename(
            columns={"name_ar": "التجمع", "population_2017": "السكان"}))
    checks = PROCESSED / "sensitivity.csv"
    if checks.exists():
        with right, st.container(key="card_stability"):
            st.subheader("ثبات النتيجة", anchor=False)
            st.html('<div class="hint">كم موقع من العشرة بيضل لما نغيّر الأوزان الأصلية؟</div>')
            show_table(pd.read_csv(checks).rename(columns={
                "case": "التغيير", "sites_kept": "المواقع اللي ضلت", "of": "من"}))

if page == "sources":
    documents = CFG["rag"]["documents"]
    cards = [  # type, its colours, year, title, what it is used for
        ("مخططات", "#E4EFFD", "#1D4ED8", "2013 + مخططات التجمعات", "GeoMOLG – وزارة الحكم المحلي",
         'المخططات الهيكلية واستعمالات الأراضي، حدود البلدات، ومحطة الكهرباء. الترخيص غير منشور، استخدام جامعي غير تجاري. '
         '<a href="https://geomolg.ps">geomolg.ps</a>'),
        ("سكان", "#E6F6EA", "#2F7D3B", "2017", "الجهاز المركزي للإحصاء الفلسطيني – تعداد 2017",
         'عدد السكان لكل تجمع (جدول 25)، لحساب معيار الكثافة السكانية. '
         '<a href="https://www.pcbs.gov.ps/Downloads/book2364.pdf">الكتاب</a>'),
        ("OSM", "#FFEFE3", "#B8460A", "HOT Export", "OpenStreetMap (عبر HDX)",
         'الطرق ونقاط الاهتمام (محلات، جامعات، مستشفيات، كازيات). '
         '<a href="https://www.openstreetmap.org/copyright">ترخيص ODbL</a>'),
        ("ميداني", "#EEF2F7", "#334155", "2026", "الشواحن القائمة (تحقق يدوي من Google Maps)",
         "4 شواحن، لحساب معيار البعد عن الشواحن."),
    ] + [
        ("قانوني", "#EEE9FD", "#6941C6", title.split()[-1], title, "من الوثائق اللي بيجاوب منها المساعد عن الأنظمة.")
        for title in documents.values()
    ]
    st.html('<div class="sources">' + "".join(
        f'<div class="source"><div class="head"><span class="badge" style="background:{back};color:{color}">{kind}</span>'
        f'{year}</div><b>{title}</b><p>{use}</p></div>'
        for kind, back, color, year, title, use in cards) + "</div>")

    with st.container(key="card_documents"):
        st.subheader("الأنظمة والقوانين", anchor=False)
        for filename, title in documents.items():
            path = RAW / "docs" / filename
            st.download_button(title, path.read_bytes(), filename, "application/pdf", key=filename,
                               icon=":material/picture_as_pdf:")

    with st.container(key="card_weights"):
        st.subheader("تبرير الأوزان", anchor=False)
        for name in mcda.CRITERIA:
            w = CFG["weights"][name]
            studies = "، ".join(f"{s} = {v:.0%}" for s, v in w["literature"].items())
            st.markdown(f"**{w['label']} ({w['value']:.0%}):** {w['why']}  \nمن الدراسات: {studies}")
        st.markdown("**الدراسات:**")
        for key, text in CFG["sources"].items():
            st.markdown(f"- `{key}`: {text}")
