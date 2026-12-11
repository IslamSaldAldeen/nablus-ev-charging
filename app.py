"""Streamlit interface: map, chat, tables and sources.

Run:  .venv\\Scripts\\streamlit run app.py
"""

import base64
import sys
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

SCORE_COLORS = ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]  # light to dark
SITE_COLOR, CHARGER_COLOR, EXCLUDED_COLOR, INK = "#f47230", "#00b894", "#9c9c9c", "#191919"

BLANK_TILE = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

# Three colour groups at most, so that they stay easy to tell apart.
LANDUSE_GROUPS = {
    "تجاري ومواقف سيارات": (["commercial", "parking"], "#f47230"),
    "مباني عامة وصناعي": (["public", "industrial"], "#257de0"),
    "مستثنى (مقابر، آثار، وديان، زراعي...)": (["excluded"], "#00b894"),
}
EXAMPLES = [
    "شو أفضل 3 مواقع لشواحن جديدة؟",
    "قيّم موقع جامعة النجاح لشاحن",
    "قديش مدة ترخيص محطة الشحن؟",
    "لو خلينا وزن السكان 50 شو بتصير أفضل المواقع؟",
]

st.set_page_config("شواحن السيارات الكهربائية في نابلس", "⚡", layout="wide")
st.html("""<style>
  .stApp { direction: rtl; }
  .stApp p, .stApp li, .stApp h1, .stApp h2, .stApp h3, .stApp label { text-align: right; }
  [data-testid="stSlider"] [data-baseweb="slider"], [data-testid="stDataFrame"],
  iframe, code, pre { direction: ltr; }
</style>""")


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


def build_map(grid, rows, shown, satellite, opacity):
    """The empty map, and a group with everything on it.

    Only the group changes with the settings, so that Streamlit can replace it
    without sending the user back to the first view.
    """
    # Opens on Nablus city; the towns around it are a little zoom-out away.
    landuse = load("landuse")
    city = pd.concat([landuse[landuse["community"] == "نابلس"].geometry, load("chargers").geometry])
    xmin, ymin, xmax, ymax = city.to_crs(CRS_GEO).total_bounds
    fmap = folium.Map([(ymin + ymax) / 2, (xmin + xmax) / 2], zoom_start=13, tiles=None, prefer_canvas=True)
    js, css = local_leaflet()
    fmap.default_js, fmap.default_css = [("leaflet", js)], [("leaflet_css", css)]
    group = folium.FeatureGroup()
    # The background is the only thing that needs the internet. Everything else on the map must
    # stay local (no folium.Icon, no colormap.add_to: they download files), or it fails offline.
    # Beyond max_native_zoom Esri has no picture of Nablus, so the last one is enlarged.
    folium.TileLayer(
        "Esri.WorldImagery" if satellite else "Esri.WorldGrayCanvas",
        max_native_zoom=18 if satellite else 16, max_zoom=19, error_tile_url=BLANK_TILE,
    ).add_to(group)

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
        folium.GeoJson(main_roads(), style_function=lambda _: {"color": INK, "weight": 2, "opacity": 0.6}).add_to(group)

    if "attractors" in shown:
        for lat, lon, name in attractors():
            folium.CircleMarker([lat, lon], radius=4, color="#fff", weight=1, fill_color=INK,
                                fill_opacity=0.8, tooltip=name).add_to(group)

    if "chargers" in shown:
        for c in load("chargers").itertuples():
            folium.Marker([c.lat, c.lon], icon=number_icon("⚡", CHARGER_COLOR, INK),
                          tooltip=f"شاحن موجود: {c.name_ar}").add_to(group)

    if "sites" in shown:
        for row in rows.itertuples():
            folium.Marker(
                [row.lat, row.lon], icon=number_icon(row.rank, SITE_COLOR, INK),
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

with st.sidebar:
    st.header("⚙️ الإعدادات")

    try:
        models = chat_models()
    except Exception:
        models = []
    if models:
        model = st.selectbox("موديل المحادثة", models, help="qwen3.5:4b أدق، وqwen2.5:3b أسرع")
    else:
        model = None
        st.warning("Ollama مش شغّال أو ما فيه موديلات. الخريطة والجداول شغّالة، بس المحادثة لا.")

    st.subheader("طبقات الخريطة")
    shown = {
        key for key, label, on in [
            ("score", "علامة الملاءمة", True),
            ("sites", "المواقع المقترحة", True),
            ("chargers", "الشواحن الموجودة", True),
            ("roads", "الشوارع الرئيسية", False),
            ("landuse", "استعمالات الأراضي", False),
            ("attractors", "المحلات والخدمات", False),
        ] if st.checkbox(label, on, key=f"layer_{key}")
    }

    st.subheader("أوزان المعايير")
    n_sites = st.slider("عدد المواقع المقترحة", 1, 20, CFG["mcda"]["top_n"])
    for name in mcda.CRITERIA:
        st.session_state.setdefault(f"w_{name}", DEFAULTS[name])
        st.slider(LABELS[name], 0, 100, step=5, key=f"w_{name}", help=CFG["weights"][name]["why"])
    st.button("رجّع الأوزان الأصلية", on_click=reset_weights, width="stretch")

weights = {name: st.session_state[f"w_{name}"] for name in mcda.CRITERIA}
if not sum(weights.values()):
    st.error("لازم يكون وزن واحد على الأقل أكبر من صفر.")
    st.stop()
grid, sites, rows = analyse(tuple(weights.items()), n_sites)

# ---------- page ----------

st.title("⚡ أنسب مواقع شواحن السيارات الكهربائية في نابلس")
tab_map, tab_chat, tab_tables, tab_sources = st.tabs(["🗺️ الخريطة", "💬 المحادثة", "📊 الجداول", "📚 المصادر"])

with tab_map:
    if weights != DEFAULTS:
        total = sum(weights.values())
        st.info("هاي النتيجة بأوزان معدّلة: " + "، ".join(f"{LABELS[k]} {v / total:.0%}" for k, v in weights.items()))
    left, right = st.columns(2)
    satellite = left.toggle("🛰️ صور الأقمار الصناعية", key="satellite")
    transparency = right.slider("شفافية طبقة الملاءمة %", 0, 100, 40, step=5, key="transparency",
                                disabled="score" not in shown)
    opacity = 1 - transparency / 100
    legend = ["🟠 موقع مقترح", "🟢 شاحن موجود", "الرمادي مستثنى"]
    if "landuse" in shown:
        legend.append("استعمالات الأراضي: برتقالي = تجاري ومواقف، أزرق = عام وصناعي، أخضر = مستثنى")
    if st.session_state.get("chat_points"):
        legend.append("★ نتيجة آخر سؤال بالمحادثة")
    st.caption(" | ".join(legend))
    if "score" in shown:
        st.html(f"""<div style="display:flex;gap:8px;align-items:center;font-size:14px">
          <span>علامة الملاءمة: 0%</span>
          <div style="width:220px;height:12px;border-radius:4px;opacity:{opacity};
               background:linear-gradient(to left,{",".join(SCORE_COLORS)})"></div><span>100%</span></div>""")
    fmap, group = build_map(grid, rows, shown, satellite, opacity)
    st_folium(fmap, feature_group_to_add=group, height=600, use_container_width=True, returned_objects=[])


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


def show_message(message, number):
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        if message.get("tools"):
            with st.expander("🔧 الأدوات اللي استخدمها"):
                for tool in message["tools"]:
                    st.markdown(f"`{tool['name']}`")
                    st.json({"arguments": tool["arguments"], "result": tool["result"]}, expanded=False)
        if message.get("sources"):
            with st.expander("📚 المصادر"):
                for s in message["sources"]:
                    st.markdown(f"**[{s['number']}] {s['citation']}**")
                    st.text(s["text"])
        points = points_in(message.get("tools", []))
        if points and st.button("📍 اعرض على الخريطة", key=f"show_{number}"):
            st.session_state["chat_points"] = points
            st.rerun(scope="app")


@st.fragment  # so that chatting does not redraw the map
def chat():
    messages = st.session_state.setdefault("messages", [])
    st.caption("المحادثة بتستخدم الأوزان الأصلية، إلا إذا طلبت منها تغيّرها. الجواب بياخد 10 لـ 35 ثانية.")
    question = None
    if not messages:
        for column, example in zip(st.columns(len(EXAMPLES)), EXAMPLES):
            if column.button(example, width="stretch", disabled=model is None):
                question = example
    box = st.container()
    question = st.chat_input("اسأل عن المواقع أو الأنظمة...", disabled=model is None) or question
    with box:
        for number, message in enumerate(messages):
            show_message(message, number)
        if question:
            st.chat_message("user").markdown(question)
            with st.chat_message("assistant"), st.spinner("بفكّر..."):
                try:
                    answer = ask(question, model, messages)
                    reply = {"role": "assistant", "content": answer.text, "tools": answer.tools, "sources": answer.sources}
                except Exception as err:  # keep the page alive if Ollama stops
                    reply = {"role": "assistant", "content": f"صار خطأ، تأكد إن Ollama شغّال وجرّب مرة ثانية.\n\n`{err}`"}
            messages += [{"role": "user", "content": question}, reply]
            st.rerun(scope="fragment")


with tab_chat:
    chat()

with tab_tables:
    st.subheader("المواقع المقترحة")
    table = rows.fillna({"street": "–"}).rename(columns={
        "rank": "الترتيب", "score_percent": "العلامة %", "street": "أقرب شارع", "community": "البلدة",
        "landuse": "نوع الأرض", "meters_to_nearest_charger": "متر لأقرب شاحن",
    })
    st.dataframe(table, hide_index=True)
    st.download_button("⬇️ نزّل الجدول CSV", table.to_csv(index=False).encode("utf-8-sig"), "top_sites.csv", "text/csv")

    st.subheader("علامة كل معيار (%)")
    detail = (sites[[f"c_{name}" for name in mcda.CRITERIA]] * 100).round().astype(int)
    detail.columns = [LABELS[name] for name in mcda.CRITERIA]
    detail.insert(0, "الترتيب", sites["rank"])
    st.dataframe(detail, hide_index=True)

    left, right = st.columns(2)
    with left:
        st.subheader("الشواحن الموجودة")
        chargers = load("chargers")[["name_ar", "lat", "lon"]].rename(columns={"name_ar": "الاسم"})
        st.dataframe(pd.DataFrame(chargers), hide_index=True)
    with right:
        st.subheader("عدد السكان (تعداد 2017)")
        people = pd.read_csv(RAW / "pcbs_population_2017.csv", encoding="utf-8-sig")
        people = people[["name_ar", "population_2017"]].rename(columns={"name_ar": "التجمع", "population_2017": "السكان"})
        st.dataframe(people, hide_index=True)

    checks = PROCESSED / "sensitivity.csv"
    if checks.exists():
        st.subheader("ثبات النتيجة")
        st.caption("كم موقع من العشرة بيضل لما نغيّر الأوزان الأصلية؟")
        table = pd.read_csv(checks).rename(columns={"case": "التغيير", "sites_kept": "المواقع اللي ضلت", "of": "من"})
        st.dataframe(table, hide_index=True)

with tab_sources:
    st.subheader("مصادر البيانات")
    st.markdown("""
| البيانات | المصدر | الترخيص |
| --- | --- | --- |
| المخططات الهيكلية واستعمالات الأراضي، حدود البلدات، محطة الكهرباء | [GeoMOLG](https://geomolg.ps) – وزارة الحكم المحلي | غير منشور، استخدام جامعي غير تجاري |
| الشوارع والمحلات والخدمات | [OpenStreetMap](https://www.openstreetmap.org/copyright) عبر HOT / HDX | ODbL |
| عدد السكان 2017 | [الجهاز المركزي للإحصاء الفلسطيني](https://www.pcbs.gov.ps/Downloads/book2364.pdf)، جدول 25 | – |
| الشواحن الموجودة | تم التحقق منها على خرائط Google | – |
""")
    st.subheader("الأنظمة والقوانين")
    for filename, title in CFG["rag"]["documents"].items():
        path = RAW / "docs" / filename
        st.download_button(f"📄 {title}", path.read_bytes(), filename, "application/pdf", key=filename)

    st.subheader("تبرير الأوزان")
    for name in mcda.CRITERIA:
        w = CFG["weights"][name]
        studies = "، ".join(f"{s} = {v:.0%}" for s, v in w["literature"].items())
        st.markdown(f"**{w['label']} ({w['value']:.0%}):** {w['why']}  \nمن الدراسات: {studies}")
    st.markdown("**الدراسات:**")
    for key, text in CFG["sources"].items():
        st.markdown(f"- `{key}`: {text}")
