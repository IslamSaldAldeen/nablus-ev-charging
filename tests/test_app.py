"""The Streamlit page."""

import re

import pytest
import streamlit_folium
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
    assert len(app.tabs) == 4


def test_map_opens_on_nablus(page):
    lat, lon = page[1][0].location
    assert (lat, lon) == pytest.approx((32.22, 35.25), abs=0.03)


def test_map_needs_the_internet_only_for_its_background(page):
    html = page[1][0].get_root().render()
    assert "data:text/javascript;base64," in html  # the map library is inside the page
    assert re.findall(r'(?:src|href)="(https?://[^"]+)"', html) == []


def test_satellite_images_and_transparency(page):
    app, maps = page
    before = maps[-1].get_root().render()
    assert "World_Imagery" not in before and '"fillOpacity": 0.6' in before
    app.toggle(key="satellite").set_value(True)
    app.slider(key="transparency").set_value(80).run()
    after = maps[-1].get_root().render()
    assert not app.exception
    assert "World_Imagery" in after and "World_Light_Gray_Base" not in after
    assert re.search(r'"fillOpacity": 0\.(2|19999)', after)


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
    next(b for b in app.button if "رجّع" in b.label).click().run()
    for box in app.checkbox:
        box.check()
    app.run()
    assert not app.exception and not app.error
