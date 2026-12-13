"""Reading and searching the planning regulations."""

import json

import numpy as np
import pytest

from nablus_ev import rag

EV = "ev_charging_stations_regulation_7_2022.pdf"


@pytest.fixture(scope="module")
def chunks():
    if not rag.CHUNKS.exists():
        pytest.fail("search index not found: run scripts/build_index.py first")
    return json.loads(rag.CHUNKS.read_text(encoding="utf-8"))


def test_index_is_up_to_date(cfg, chunks):
    assert chunks == rag.make_chunks(cfg)
    assert len(np.load(rag.VECTORS)) == len(chunks)


def test_no_article_is_missing(cfg, chunks):
    for filename in cfg["rag"]["documents"]:
        found = {int(c["article"]) for c in chunks if c["file"] == filename and c["article"]}
        assert found == set(range(1, max(found) + 1))


def test_arabic_text_is_readable(chunks):
    """PDF extraction can swap letters (خالف for خلاف), so look for an exact sentence."""
    text = rag.normalise(" ".join(c["text"] for c in chunks if c["file"] == EV))
    assert rag.normalise("منطقة نصف قطرها ستة أمتار كحد أدنى تحيط بمحطة الشحن") in text


@pytest.mark.parametrize("a, b", [("أنظمة", "انظمه"), ("مُرَخَّص", "مرخص"), ("مبنى", "مبني")])
def test_spelling_variants_are_the_same(a, b):
    assert rag.normalise(a) == rag.normalise(b)


@pytest.mark.usefixtures("embedding_model")
class TestSearch:
    @pytest.mark.parametrize("question, must_contain", [
        ("شو نصف قطر منطقة الخطورة حوالين محطة الشحن؟", "ستة أمتار"),
        ("قديش مدة ترخيص محطة الشحن؟", "(5) سنوات"),
        ("What is the radius of the hazard zone around a charging station?", "ستة أمتار"),
    ])
    def test_finds_the_right_article(self, cfg, question, must_contain):
        result = rag.search(question, cfg)
        assert result["enough_info"]
        wanted = rag.normalise(must_contain)
        found = [p for p in result["passages"] if wanted in rag.normalise(p["text"])]
        assert found and found[0]["file"] == EV

    def test_citation_has_document_article_and_page(self, cfg):
        for passage in rag.search("شو نصف قطر منطقة الخطورة حوالين محطة الشحن؟", cfg)["passages"]:
            assert passage["citation"].startswith(cfg["rag"]["documents"][passage["file"]])
            assert "مادة (" in passage["citation"] or "المقدمة" in passage["citation"]
            assert "ص " in passage["citation"]

    def test_unrelated_question_has_not_enough_info(self, cfg):
        result = rag.search("شو عاصمة فرنسا؟", cfg)
        assert not result["enough_info"]
        assert result["passages"] == []
        assert result["message"] == rag.NOT_ENOUGH

    def test_finds_who_grants_a_commercial_licence(self, cfg):
        """The answer is in a definition ("الترخيص: ... تمنحها سلطة الطاقة"), among many others."""
        result = rag.search("مين بيعطي ترخيص محطة شحن تجارية؟", cfg)
        assert result["enough_info"]
        wanted = rag.normalise("الشهادة التي تمنحها سلطة الطاقة للمرخص له لتشغيل محطة الشحن")
        assert any(wanted in rag.normalise(p["text"]) for p in result["passages"][:2])

    def test_follow_up_question_is_understood(self, cfg):
        question, earlier = "يعني عادي اركب وحدة باب الدار؟", ["بقدر أركب شاحن بالبيت بدون ترخيص؟"]
        assert not rag.search(question, cfg)["enough_info"]  # alone it means nothing
        result = rag.search(question, cfg, earlier)
        assert result["passages"][0]["file"] == EV and str(result["passages"][0]["article"]) == "15"

    def test_follow_up_on_another_subject_is_not_helped_by_the_earlier_question(self, cfg):
        result = rag.search("شو عاصمة فرنسا؟", cfg, ["بقدر أركب شاحن بالبيت بدون ترخيص؟"])
        assert not result["enough_info"]


def test_each_definition_is_a_chunk_of_its_own(chunks):
    licence = [c for c in chunks if c["file"] == EV and c["text"].startswith("الترخيص:")]
    assert len(licence) == 1 and "\n" not in licence[0]["text"]
    # and the text of the article is complete
    article = "\n".join(c["text"] for c in chunks if c["file"] == EV and str(c["article"]) == "1")
    for term in ("سلطة الطاقة:", "المجلس:", "التصريح:", "المصرح له:", "الترخيص:", "المرخص له:", "وحدة الشحن:"):
        assert term in article
