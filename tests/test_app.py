"""The Streamlit page."""

import re

import pytest
import streamlit_folium
import yaml
from streamlit.testing.v1 import AppTest

from nablus_ev.config import ROOT


@pytest.fixture(scope="module")
def page():
    """The app after its first run, and the maps it drew."""
    maps, original = [], streamlit_folium.st_folium
    streamlit_folium.st_folium = lambda fmap, feature_group_to_add, **_: (
        feature_group_to_add.add_to(fmap), maps.append(fmap))
    try:
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
        yield app, maps
    finally:
        streamlit_folium.st_folium = original


def test_opens_without_errors(page):
    app, _ = page
    assert not app.exception and not app.error


@pytest.mark.parametrize("name", ["chat", "tables", "sources", "map"])
def test_every_page_opens(page, name):
    app, _ = page
    app.session_state["page"] = name
    app.run()
    assert not app.exception and not app.error


def test_map_opens_on_nablus(page):
    lat, lon = page[1][0].location
    assert (lat, lon) == pytest.approx((32.22, 35.25), abs=0.03)


def test_map_needs_the_internet_only_for_its_background(page):
    html = page[1][0].get_root().render()
    assert "data:text/javascript;base64," in html  # the map library is inside the page
    assert re.findall(r'(?:src|href)="(https?://[^"]+)"', html) == []


def test_map_has_both_backgrounds(page):
    html = page[1][0].get_root().render()
    assert "World_Imagery" in html and "World_Light_Gray_Base" in html


def test_transparency(page):
    app, maps = page
    assert '"fillOpacity": 0.55' in maps[-1].get_root().render()
    app.slider(key="transparency").set_value(75).run()
    assert not app.exception
    assert '"fillOpacity": 0.25' in maps[-1].get_root().render()


def test_weight_sliders(page):
    app, _ = page
    app.slider(key="w_population").set_value(60).run()
    assert any("أوزان معدّلة" in info.value for info in app.info)
    for slider in app.slider:
        if (slider.key or "").startswith("w_"):
            slider.set_value(0)
    app.run()
    assert not app.exception
    assert "أكبر من صفر" in app.error[0].value  # a message, not a crash


def test_all_layers_can_be_shown(page):
    app, _ = page
    app.button(key="reset").click().run()
    for switch in app.toggle:
        switch.set_value(True)
    app.run()
    assert not app.exception and not app.error


# ---------- Arabic and English ----------

ARABIC = re.compile("[\u0600-\u06ff]")


def test_every_text_is_in_both_languages():
    texts = yaml.safe_load((ROOT / "assets" / "translations.yaml").read_text("utf-8"))
    for key, text in texts.items():
        assert set(text) == {"ar", "en"} and all(text.values()), key
        assert not ARABIC.search(text["en"]), key
        assert set(re.findall(r"{\w+}", text["ar"])) == set(re.findall(r"{\w+}", text["en"])), key


def test_all_interface_text_is_in_the_translation_file():
    code = (ROOT / "app.py").read_text("utf-8")
    texts = yaml.safe_load((ROOT / "assets" / "translations.yaml").read_text("utf-8"))
    assert set(re.findall(r"\bt\(\"(\w+)\"[,)]", code)) <= set(texts)
    # Arabic left in the code is only town names, to look them up in the data.
    for line in code.splitlines():
        assert not ARABIC.search(line) or "نابلس" in line or "بيت وزن" in line, line


@pytest.mark.parametrize("name", ["map", "chat", "tables", "sources"])
def test_english_interface(page, name):
    app, _ = page
    app.button(key="reset").click()
    app.session_state["page"] = name
    app.session_state["lang"] = "en"
    app.run()
    assert not app.exception and not app.error
    assert "direction: ltr" in "".join(block.proto.body for block in app.get("html"))
    labels = [w.label for kind in ("button", "toggle", "slider", "number_input", "selectbox") for w in app.get(kind)]
    labels += [title.value for title in app.subheader]
    assert len(labels) > 15
    assert not [label for label in labels if ARABIC.search(label)]


def test_settings_survive_a_change_of_language(page):
    app, _ = page
    app.session_state["lang"], app.session_state["page"] = "ar", "map"
    app.slider(key="w_population").set_value(35)
    app.toggle(key="layer_roads").set_value(False)
    app.number_input(key="n_sites").set_value(7).run()
    app.session_state["lang"] = "en"
    app.run()
    assert app.slider(key="w_population").value == 35
    assert app.toggle(key="layer_roads").value is False
    assert app.number_input(key="n_sites").value == 7
