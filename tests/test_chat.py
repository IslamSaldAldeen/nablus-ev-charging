"""The whole chain: question -> chat model -> MCP tools -> answer. About 6 minutes."""

import re

import pytest

from nablus_ev.agent import NOT_ENOUGH, ask, language_of

pytestmark = [pytest.mark.llm, pytest.mark.usefixtures("chat_model")]

EV_REGULATION = "نظام محطات شحن المركبات الكهربائية رقم (7) لسنة 2022"


@pytest.mark.parametrize("question, expected", [
    ("قديش مدة ترخيص محطة الشحن؟", r"5\)? سنوات|خمس سنوات"),
    ("قديش مدة الترخيص؟", r"5\)? سنوات|خمس سنوات"),
    ("كم سنة بيضل ترخيص المحطة ساري؟", r"5\)? سنوات|خمس سنوات"),
    ("قديش مدة سريان التصريح؟", r"6\)? أشهر|ستة أشهر"),
    ("شو نصف قطر منطقة الخطورة حوالين محطة الشحن؟", r"ستة أمتار|6\)? أمتار"),
    ("بقدر أركب شاحن بالبيت بدون ترخيص؟", r"^نعم.*شخصي"),
    ("بقدر أحط محطة شحن جوا كازية؟", r"^نعم.*جدار"),
    ("شو الأوراق المطلوبة لتصريح محطة شحن؟", r"موافقة خطية"),
    ("مين بيعطي ترخيص تشغيل المحطة؟", r"سلطة الطاقة"),
    ("شو العقوبة إذا استخدمت شاحن البيت تجاري؟", r"فصل.*(3\)? سنوات|ثلاث سنوات)"),
])
def test_regulation_questions(question, expected):
    answer = ask(question)
    print(answer.text)
    assert NOT_ENOUGH not in answer.text
    assert re.search(expected, answer.text, re.S), answer.text
    assert answer.sources and all(EV_REGULATION in s["citation"] for s in answer.sources)


@pytest.mark.parametrize("question", [
    "شو أسعار الكهربا للشحن بنابلس؟",
    "قديش بتاخد السيارة وقت لتشحن؟",
    "كم رسوم ترخيص محطة الشحن بالشيكل؟",
    "قديش مدة ترخيص السيارة؟",
    "شو عقوبة السواقة بدون رخصة؟",
    "شو عاصمة فرنسا؟",
])
def test_questions_outside_the_documents(question):
    answer = ask(question)
    assert NOT_ENOUGH in answer.text, answer.text
    assert answer.sources == []


def test_best_sites(layer):
    answer = ask("شو أفضل 3 مواقع لشواحن جديدة؟")
    assert answer.tools[0]["name"] == "top_sites"
    result = answer.tools[0]["result"]["sites"]
    assert len(result) == 3
    assert result[0]["lat"] == layer("top_sites")["lat"].iloc[0]
    for site in result:  # the numbers in the text come from the tool
        assert site["street"] in answer.text
        assert f"{site['score_percent']}%" in answer.text


def test_existing_chargers():
    answer = ask("كم شاحن موجود بنابلس هلأ؟")
    assert answer.tools[0]["name"] in ("list_existing_chargers", "count_features")
    assert str(answer.tools[0]["result"]["count"]) in answer.text


def test_english_question_gets_an_english_answer():
    answer = ask("What is the radius of the hazard zone around a charging station?")
    assert language_of(answer.text) == "en", answer.text
    assert re.search(r"\b(6|six)\b", answer.text, re.I), answer.text


@pytest.mark.parametrize("question, expected", [
    ("How long is a charging station licence valid?", r"(5|five)\)? years"),
    ("How long is a charging station permit valid?", r"(6|six)\)? months"),
])
def test_english_licence_and_permit_are_not_mixed_up(question, expected):
    # After another question, as in a real chat: that is when they got mixed up.
    history = [{"role": "user", "content": "What are the best 3 sites for new chargers?"},
               {"role": "assistant", "content": "The best 3 sites are عسكر القديم, شارع بلاطة عسكر and شارع الحسبة."}]
    for messages in (history, ()):
        answer = ask(question, history=messages)
        assert re.search(expected, answer.text, re.I), answer.text
