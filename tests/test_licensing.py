"""The steps to set up a public charger (data/licensing_steps.yaml) must come from the regulation."""

import asyncio
import re

import pytest
import yaml

from nablus_ev.agent import Answer, asks_for_procedure, is_right
from nablus_ev.config import ROOT
from nablus_ev.mcp_server import licensing_steps, regulation_articles
from nablus_ev.rag import normalise

# What each step relies on, in the words of the regulation: {article: sentences}
EVIDENCE = {
    3: ["الشروع بتركيب محطة شحن إلا بعد الحصول على التصريح", "تشغيل محطة الشحن إلا بعد الحصول على الترخيص"],
    4: ["يقدم الشخص الاعتباري طلب الحصول على تصريح لتركيب محطة شحن للمجلس", "موافقة خطية لربط محطة الشحن على شبكة التوزيع",
        "عداد ذكي منفصل", "خطة عمل لمحطة الشحن", "مخطط هندسي مبدئي", "مخطط تنظيمي", "مصادر طاقة متجددة"],
    5: ["خلال (7) أيام من تاريخ تقديم الطلب", "تصدر سلطة الطاقة التصريح خلال (14) يوما"],
    6: ["(6) أشهر", "(3) أشهر أخرى"],
    7: ["شركة متخصصة بتركيب محطة الشحن", "مديرية الدفاع المدني", "بجدار إسمنتي مسلح"],
    10: ["مرور (7) أيام على انتهاء عملية تركيب", "تصدر سلطة الطاقة الترخيص خلال (14) يوما", "(5) سنوات قابلة للتجديد لمرة واحدة"],
    11: ["خطة للتشغيل والصيانة", "بوليصة تأمين سارية المفعول"],
    15: ["دون الحصول على تصريح وترخيص"],
}


@pytest.mark.parametrize("article", EVIDENCE)
def test_regulation_says_what_the_steps_say(article):
    text = normalise(regulation_articles()[article]["text"])
    for sentence in EVIDENCE[article]:
        assert normalise(sentence) in text, sentence


def test_both_languages_have_the_same_numbers():
    guide = yaml.safe_load((ROOT / "data" / "licensing_steps.yaml").read_text("utf-8"))
    for step in guide["steps"]:
        assert re.findall(r"\d+", step["ar"]) == re.findall(r"\d+", step["en"])
        assert step["ar"].count("\n") == step["en"].count("\n")


@pytest.mark.parametrize("language", ["ar", "en"])
def test_every_step_is_cited(language):
    result = licensing_steps(language)
    numbers = {p["number"] for p in result["passages"]}
    for step in [*result["steps"], result["note_home_charger"]]:
        cited = {int(n) for n in re.findall(r"\[(\d+)\]", step)}
        assert cited and cited <= numbers
    assert all("رقم (7) لسنة 2022، مادة (" in p["citation"] for p in result["passages"])


@pytest.mark.parametrize("question", [
    "شو بلزم أعمل إذا بدي أركّب شاحن عام",
    "شو لازم أعمل عشان أفتح محطة شحن؟",
    "كيف أركب شاحن عام بنابلس؟",
    "شو خطوات ترخيص محطة شحن؟",
    "ما هي إجراءات الحصول على تصريح محطة شحن؟",
    "What do I need to do to install a public charger?",
    "How do I open a charging station?",
])
def test_procedure_questions(question):
    assert asks_for_procedure(question)


@pytest.mark.parametrize("question", [
    "قديش مدة ترخيص محطة الشحن؟",
    "مين بيعطي ترخيص تشغيل المحطة؟",
    "شو أفضل مكان أركب شاحن؟",
    "وين لازم أركب شاحن جديد؟",
    "شو لازم يكون ارتفاع القابس عند تركيب محطة الشحن؟",
    "بقدر أركب شاحن بالبيت بدون ترخيص؟",
    "شو العقوبة إذا استخدمت شاحن البيت تجاري؟",
    "كيف أجدد رخصة السواقة؟",
    "شو خطوات ترخيص مطعم؟",
    "How long is a charging station licence valid?",
    "What are the best 3 sites for new chargers?",
])
def test_other_questions_are_not_procedure_questions(question):
    assert not asks_for_procedure(question)


def test_who_gets_the_licence_is_not_an_answer_to_who_gives_it():
    """The model mixes these up, so this is refused without asking it (llm=None)."""
    wrong = Answer("المرخص له هو الشخص الاعتباري الحاصل على ترخيص لتشغيل محطة الشحن [1].")
    assert asyncio.run(is_right(None, None, None, "مين بيعطي ترخيص تشغيل المحطة؟", wrong)) is False
