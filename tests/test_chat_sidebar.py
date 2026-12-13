"""The chat and the sidebar share the same weights and map layers, in both directions."""

from types import SimpleNamespace

import pytest
import streamlit_folium
from streamlit.testing.v1 import AppTest

from nablus_ev import agent, mcda
from nablus_ev.agent import ask
from nablus_ev.config import CFG, ROOT

DEFAULTS = {name: round(w["value"] * 100) for name, w in CFG["weights"].items()}
POPULATION_ONLY = dict.fromkeys(mcda.CRITERIA, 0) | {"population": 100}


def ten_sites(layer, weights):
    """Places of the best sites, worked out without the app."""
    grid = layer("mcda_grid").copy()
    grid["score"] = mcda.score(grid, weights)
    sites = mcda.top_sites(grid, 10, 500)
    return list(zip(sites["lat"].tolist(), sites["lon"].tolist()))


def best_site(layer, weights):
    return ten_sites(layer, weights)[0]


@pytest.fixture
def model(monkeypatch):
    """A pretend chat model that calls one tool and then answers. Everything else is real.

    model.tool is the call to make; model.seen is what the model was given.
    """
    state = SimpleNamespace(tool=None, seen=[])

    class FakeClient:
        async def chat(self, messages, tools=None, **_):
            state.seen.append({"messages": messages, "tools": tools})
            call = None
            if state.tool and messages[-1]["role"] == "user":
                name, arguments = state.tool
                call = [SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))]
            return SimpleNamespace(message=FakeMessage(role="assistant", content="" if call else "تمام.", tool_calls=call))

    class FakeMessage(dict):
        __getattr__ = dict.get

    monkeypatch.setattr(agent.ollama, "AsyncClient", FakeClient)
    monkeypatch.setattr(agent.ollama, "list", lambda: SimpleNamespace(
        models=[SimpleNamespace(model=CFG["llm"]["default_model"])]))
    return state


@pytest.fixture
def app(model, monkeypatch):
    """The real app, and the maps that it drew."""
    maps = []
    monkeypatch.setattr(streamlit_folium, "st_folium", lambda fmap, feature_group_to_add, **_: (
        feature_group_to_add.add_to(fmap), maps.append(fmap.get_root().render())))
    page = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    return page, maps


def say(page, text):
    page.session_state["page"] = "chat"
    page.run()
    page.chat_input[0].set_value(text).run()
    assert not page.exception and not page.error
    return page.session_state["messages"][-1]


def sliders(page):
    return {name: page.slider(key=f"w_{name}").value for name in mcda.CRITERIA}


# ---------- from the sidebar to the chat ----------

def test_chat_uses_the_weights_of_the_sliders(model, layer):
    assert best_site(layer, POPULATION_ONLY) != best_site(layer, DEFAULTS)
    model.tool = ("top_sites", {"n": 1})
    for weights in (POPULATION_ONLY, DEFAULTS):
        site = ask("أفضل موقع", weights=weights).tools[0]["result"]["sites"][0]
        assert (site["lat"], site["lon"]) == best_site(layer, weights)


def test_score_of_a_place_uses_the_weights_of_the_sliders(model):
    model.tool = ("score_location", {"place": "جامعة النجاح"})
    result = ask("قيّم جامعة النجاح", weights=POPULATION_ONLY).tools[0]["result"]
    assert f"{result['score_percent']}%" == result["criteria_scores"]["عدد السكان"]


def test_current_weights_are_the_ones_of_the_sliders(model):
    model.tool = ("study_area_info", {})
    result = ask("شو الأوزان؟", weights=POPULATION_ONLY).tools[0]["result"]
    assert result["weights_percent"]["عدد السكان"] == 100


def test_chat_knows_the_visible_layers(model):
    model.tool = ("map_layers", {})
    result = ask("شو الطبقات الظاهرة؟", visible=["landuse"]).tools[0]["result"]
    assert result["visible"] == ["landuse"]


def test_model_can_neither_see_nor_set_the_sidebar_directly(model):
    model.tool = ("top_sites", {"n": 1, "weights": {"population": 1}})
    answer = ask("أفضل موقع", weights=DEFAULTS)
    assert "weights" not in answer.tools[0]["arguments"]
    for tool in model.seen[0]["tools"]:
        assert not {"weights", "visible", "earlier"} & set(tool["function"]["parameters"]["properties"])


def test_app_gives_the_chat_its_sliders_and_layers(app, model, layer):
    page, _ = app
    for name, value in POPULATION_ONLY.items():
        page.slider(key=f"w_{name}").set_value(value)
    page.toggle(key="layer_landuse").set_value(True).run()
    model.tool = ("map_layers", {"hide": ["roads"]})  # a change, so that the whole page runs again
    visible = say(page, "اخفي الشوارع")["tools"][0]["result"]["visible"]
    assert "landuse" in visible and "roads" not in visible
    assert page.session_state["messages"][-1]["weights"] == POPULATION_ONLY


# ---------- from the chat to the sidebar ----------

def test_weight_changed_in_the_chat_moves_the_slider_and_the_map(app, model, layer):
    page, maps = app
    before = maps[-1]
    model.tool = ("run_mcda", {"population": 60})
    message = say(page, "خلّي وزن السكان 60")
    new = DEFAULTS | {"population": 60}
    assert sliders(page) == new

    page.session_state["page"] = "map"
    page.run()
    assert not page.exception
    assert sliders(page) == new  # still there on another page
    assert any("أوزان معدّلة" in info.value for info in page.info)
    sites = ten_sites(layer, new)
    assert all(str(list(site)) in maps[-1] for site in sites)
    assert not all(str(list(site)) in before for site in sites)  # the map really changed
    answered = message["tools"][0]["result"]["sites"]
    assert [(s["lat"], s["lon"]) for s in answered] == sites[:len(answered)]  # and the chat says the same


def test_next_change_starts_from_the_sliders(app, model):
    page, _ = app
    page.slider(key="w_landuse").set_value(70).run()
    model.tool = ("run_mcda", {"population": 60})
    say(page, "خلّي وزن السكان 60")
    assert sliders(page) == DEFAULTS | {"landuse": 70, "population": 60}
    model.tool = ("run_mcda", {"reset": True})
    say(page, "رجّع الأوزان الأصلية")
    assert sliders(page) == DEFAULTS


def test_user_can_still_move_a_slider_afterwards(app, model):
    page, _ = app
    model.tool = ("run_mcda", {"population": 60})
    say(page, "خلّي وزن السكان 60")
    page.slider(key="w_population").set_value(30).run()
    assert page.slider(key="w_population").value == 30
    page.button(key="reset").click().run()
    assert sliders(page) == DEFAULTS


def test_layer_changed_in_the_chat_moves_the_switch(app, model):
    page, _ = app
    model.tool = ("map_layers", {"show": "landuse", "hide": ["roads"]})
    say(page, "اعرض استعمالات الأراضي واخفي الشوارع")
    assert page.toggle(key="layer_landuse").value is True
    assert page.toggle(key="layer_roads").value is False
    assert sliders(page) == DEFAULTS


def test_change_that_changes_nothing_is_refused(model):
    """Otherwise the model says that it changed the weights."""
    model.tool = ("run_mcda", dict(DEFAULTS))
    assert "error" in ask("نقّص وزن الشوارع", weights=DEFAULTS).tools[0]["result"]


# ---------- the answer says first what it changed ----------

def test_answer_starts_with_the_weight_that_changed(model):
    model.tool = ("run_mcda", {"population": 50})
    text = ask("خلّي وزن السكان 50", weights=DEFAULTS).text
    assert text.startswith("غيّرت وزن الكثافة السكانية لـ 50%.")
    assert "\n1. " in text  # then the sites


def test_answer_starts_with_the_layers_that_changed(model):
    model.tool = ("map_layers", {"show": ["landuse"], "hide": ["roads"]})
    text = ask("Show land use and hide the roads", visible=["score", "roads"]).text
    assert text.startswith("I showed the Land use layer, and I hid the Main roads layer.")
    assert "Layers shown now: Suitability score, Land use." in text


def test_back_to_the_default_weights_is_said_as_such(model):
    model.tool = ("run_mcda", {"reset": True})
    assert ask("رجّع الأوزان الأصلية", weights=POPULATION_ONLY).text.startswith("رجّعت الأوزان الأصلية.")


def test_no_change_no_confirmation(model):
    model.tool = ("top_sites", {"n": 1})
    assert ask("أفضل موقع", weights=POPULATION_ONLY).text.startswith("تمام")


# ---------- the graphics card runs out of memory ----------

@pytest.mark.parametrize("failures, works", [(1, True), (2, False)])
def test_out_of_memory_is_tried_once_more(model, monkeypatch, failures, works):
    monkeypatch.setattr(agent.rag, "RETRY_WAIT_S", 0)
    calls, chat = [], agent.ollama.AsyncClient.chat

    async def failing(self, **arguments):
        calls.append(1)
        if len(calls) <= failures:
            raise agent.ollama.ResponseError("CUDA error: out of memory", 500)
        return await chat(self, **arguments)

    monkeypatch.setattr(agent.ollama.AsyncClient, "chat", failing)
    model.tool = ("top_sites", {"n": 1})
    if works:
        assert ask("أفضل موقع").tools[0]["name"] == "top_sites"
    else:
        with pytest.raises(agent.ollama.ResponseError):
            ask("أفضل موقع")


def test_other_errors_are_not_tried_again(model, monkeypatch):
    calls = []

    async def failing(self, **arguments):
        calls.append(1)
        raise agent.ollama.ResponseError("model 'x' not found", 404)

    monkeypatch.setattr(agent.ollama.AsyncClient, "chat", failing)
    with pytest.raises(agent.ollama.ResponseError):
        ask("أفضل موقع")
    assert len(calls) == 1


def test_embeddings_run_on_the_cpu(cfg, monkeypatch):
    seen = []
    monkeypatch.setattr(agent.rag.ollama, "embed", lambda **k: seen.append(k) or SimpleNamespace(embeddings=[[1.0]]))
    agent.rag.embed(["a", "b"], cfg["rag"])
    agent.rag.embed(["a"], cfg["rag"])
    assert all(k["options"] == {"num_gpu": 0} for k in seen)


def test_refused_change_leaves_the_weights_alone(model):
    model.tool = ("run_mcda", {"population": 500})
    answer = ask("خلّي وزن السكان 500", weights=DEFAULTS)
    assert "error" in answer.tools[0]["result"]
    assert answer.settings["weights"] == DEFAULTS


def test_every_layer_of_the_sidebar_is_known_to_the_chat():
    from nablus_ev.mcp_server import map_layers
    result = map_layers(show=list(CFG["app"]["layers"]))
    assert result["visible"] == list(CFG["app"]["layers"])


# ---------- with the real model ----------

@pytest.mark.llm
@pytest.mark.usefixtures("chat_model")
@pytest.mark.parametrize("question, expected", [
    ("خلّي وزن السكان 50%", {"population": 50}),
    ("غيّر وزن الشوارع لـ 10 ووزن الكهربا لـ 40", {"road_access": 10, "grid_power": 40}),
    ("Set the land use weight to 60%", {"landuse": 60}),
])
def test_model_changes_the_weights(question, expected):
    answer = ask(question)
    assert answer.settings["weights"] == DEFAULTS | expected, answer.tools


@pytest.mark.llm
@pytest.mark.usefixtures("chat_model")
def test_model_changes_a_weight_step_by_step():
    answer = ask("زيد وزن السكان شوي", weights=DEFAULTS)
    assert DEFAULTS["population"] < answer.settings["weights"]["population"] <= 60, answer.tools
    answer = ask("رجّع الأوزان الأصلية", weights=DEFAULTS | {"population": 60})
    assert answer.settings["weights"] == DEFAULTS, answer.tools


@pytest.mark.llm
@pytest.mark.usefixtures("chat_model")
def test_model_changes_the_layers():
    answer = ask("اعرض طبقة استعمالات الأراضي واخفي الطرق")
    visible = answer.settings["visible"]
    assert "landuse" in visible and "roads" not in visible, answer.tools
    assert answer.settings["weights"] == DEFAULTS


@pytest.mark.llm
@pytest.mark.usefixtures("chat_model")
def test_a_plain_question_changes_nothing():
    before = {"weights": POPULATION_ONLY, "visible": ["sites"]}
    assert ask("شو أفضل 3 مواقع لشواحن جديدة؟", **before).settings == before
