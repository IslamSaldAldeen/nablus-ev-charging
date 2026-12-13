"""Chat assistant: a local Ollama model that answers by calling the MCP tools.

Try it:  .venv\\Scripts\\python src\\nablus_ev\\agent.py "شو أفضل 3 مواقع لشواحن جديدة؟"
"""

import asyncio
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import ollama
import yaml
from fastmcp import Client
from fastmcp.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nablus_ev import rag  # noqa: E402
from nablus_ev.config import CFG, load_config, path  # noqa: E402
from nablus_ev.rag import NOT_ENOUGH, WHO_GIVES, normalise, to_formal  # noqa: E402

SERVER = Path(__file__).with_name("mcp_server.py")

SYSTEM = """أنت مساعد لمشروع اختيار مواقع شواحن السيارات الكهربائية في نابلس.
القواعد:
1. استخدم أداة قبل أي جواب عن المواقع أو الأعداد أو القوانين، ولا تجب من معرفتك العامة.
2. جاوب بجمل قصيرة وواضحة، وبالأرقام الموجودة في نتيجة الأداة فقط.
3. لتغيير وزن أي معيار استخدم run_mcda، ولإظهار طبقة على الخريطة أو إخفائها استخدم map_layers.
4. أي سؤال عن القوانين أو التراخيص أو شروط الشحن أو أسعاره: استخدم search_regulations.
5. إذا كان السؤال خارج موضوع المشروع، قل إنه خارج تخصصك ولا تجب عليه."""

# So that the model can also answer "a bit more" and "half of it".
NOW = "أوزان المعايير الآن (%): {}. إذا طلب المستخدم زيادة وزن أو تقليله، احسب القيمة الجديدة وأرسل هذا الوزن وحده."

# Sent together with the passages: a small model follows the rules best right before it answers.
PASSAGES_PROMPT = """نصوص من الأنظمة:

{passages}

السؤال: {question}

جاوب عن السؤال من هذه النصوص فقط، بجملة كاملة أو جملتين، ثم رقم النص. مثال على الشكل: "يلزم كذا وكذا [2]."
- اقرأ كل النصوص، واختر النص الذي يجيب عن السؤال نفسه بالضبط.
- لا تخلط بين التصريح (لتركيب المحطة) والترخيص (لتشغيلها)، ولا بين مدة سريان الشيء ومهلة إصداره.
- لا تكتب رقم النص وحده بدون جواب، ولا تذكر رقم المادة (يظهر تلقائيًا تحت الجواب).
- لا تضف أي معلومة غير مكتوبة. إذا لم يكن الجواب مكتوبًا صراحة، اكتب فقط: {not_enough}
- {extra}{language}"""

YES_NO = re.compile(r"^(?!.*\b(كم|ما|من الذي|أين|متى)\b).*هل (يجوز|يلزم|يجب)")

# Licences that have nothing to do with charging stations, but sound the same to a small model.
OTHER_LICENCE = re.compile(
    r"(رخص[ةه]|ترخيص)\s+(ال)?(مهن[ةه]?|سواق[ةه]|سياق[ةه]|قياد[ةه]|سيار[ةه]|سلاح|محل|مطعم|دكان)\b"
)
# "What do I have to do to set up a public charger?": answered with the whole procedure.
PROCEDURE = [re.compile(p, re.I) for p in (
    r"\b(ب?يلزم\w*|بلزم\w*|لازم|المطلوب|مطلوب|كيف|خطوات|الخطوات|اجراءات|الاجراءات|اعمل|steps?|procedure|how (do|can|to)|what (do|should|must)|need to)\b",
    r"\b(ا?ركب|تركيب|بركب|نركب|افتح|فتح|نفتح|انشئ|انشاء|اعمل|احط|ارخص|ترخيص|تصريح|install\w*|open\w*|set(ting)? up|build|start|licen[cs]\w*|permit)\b",
    r"(شاحن|شواحن|محط[ةه] ال?شحن|محط[ةه] شحن|charger|charging station)",
)]
# ...unless it asks about one detail, about where to put it, or about a charger at home.
NOT_PROCEDURE = re.compile(
    r"\b(قديش|كم|مده|متي|مين|وين|اين|مكان|موقع|مواقع|افضل|انسب|ارتفاع|مسافه|نصف قطر|عقوبه|العقوبه|غرامه|رسوم|سعر|اسعار|وزن|الوزن|اوزان|الاوزان|طبقه|الطبقه|طبقات|الطبقات|weights?|layers?"
    r"|بالبيت|البيت|بيتي|بيت|شخصي|فردي|السكن|كازيه|اجدد|تجديد|how (long|much|many|far|high)|where|when|who|best|home|personal|private|house|renew\w*)\b", re.I)


def asks_for_procedure(question):
    text = normalise(question)
    return all(p.search(text) for p in PROCEDURE) and not NOT_PROCEDURE.search(text)


WHO_GIVES_RULE = "المطلوب اسم الجهة الرسمية التي تمنح أو تصدر، وليس من يحصل عليه. ابدأ بـ\"الجهة التي تمنح\".\n- "
WHO_GETS = re.compile(r"(المرخص|المصرح) له هو|هو الشخص الاعتباري")
YES_NO_RULE = "ابدأ بـ\"نعم\" أو \"لا\" حسب الفعل المسؤول عنه بالضبط: إذا كان النص يمنعه فالجواب \"لا\". ثم اذكر الشرط.\n- "

# A second look at a legal answer, before the user sees it.
CHECK_PROMPT = """نص من القانون:
{passage}

السؤال: {question}
الجواب المقترح: {answer}

افحص بالترتيب:
- question_about: عن أي شيء بالضبط يسأل السؤال؟ (مثل: ترخيص محطة الشحن، رخصة قيادة، ترخيص سيارة، رئيس البلدية، نائب الرئيس)
- passage_about: عن أي شيء بالضبط يتحدث النص الذي جاء منه الجواب؟
- same_subject: هل هما نفس الشيء؟ السيارة غير محطة الشحن، والرئيس غير نائب الرئيس، والتصريح غير الترخيص. إذا ذكر السؤال نوعًا آخر من الرخص (مهن، سواقة، سيارة، محل، بناء) فالجواب false. إذا لم يذكر أي نوع فاعتبره عن محطة الشحن.
- answers_question: هل يعطي الجواب المعلومة المطلوبة في السؤال نفسها؟
- supported: هل معنى الجواب مكتوب في النص؟"""
CHECKS = ("same_subject", "answers_question", "supported")
CHECK_FORMAT = {
    "type": "object",
    # The two subjects come first: naming them makes the model compare before it judges.
    "properties": {
        "question_about": {"type": "string"},
        "passage_about": {"type": "string"},
        **{check: {"type": "boolean"} for check in CHECKS},
    },
    "required": ["question_about", "passage_about", *CHECKS],
}

NOT_ENOUGH_EN = "There is not enough information in the documents"

GREETING = re.compile(r"^\W*(مرحبا|اهلا|أهلا|هلا|هاي|السلام عليكم|سلام|صباح|مساء|شكرا|يسلمو|مين انت|مين أنت|شو بتعمل|hi|hello|thanks)", re.I)
HELP = {
    "ar": "بقدر أساعدك بمواقع الشواحن في نابلس وأنظمة ترخيصها.",
    "en": "I can help with charger locations in Nablus and the rules for licensing them.",
}
LANGUAGE_RULE = {
    "ar": "اكتب الجواب بالعربية.",
    "en": "The question is in English, so write the whole answer in English. Translate Arabic text and names.",
}


def language_of(question):
    """Arabic if the question has any Arabic letter, otherwise English."""
    return "ar" if re.search(r"[\u0600-\u06ff]", question) else "en"


def not_enough(language):
    return f"{NOT_ENOUGH if language == 'ar' else NOT_ENOUGH_EN}. {HELP[language]}"


@dataclass
class Answer:
    text: str
    tools: list = field(default_factory=list)    # [{name, arguments, result}]
    sources: list = field(default_factory=list)  # passages the answer is based on
    settings: dict = field(default_factory=dict)  # weights and visible layers, after the answer


# What the app has set in its sidebar. The tools get it from us: the model neither sees it nor sends it.
SETTINGS = ("weights", "visible")
# Also given by us: the previous questions, for a follow-up question.
HIDDEN = (*SETTINGS, "earlier")


def without_settings(schema):
    return schema | {"properties": {k: v for k, v in schema["properties"].items() if k not in HIDDEN}}


def ollama_tools(tools):
    return [
        {"type": "function", "function": {
            "name": t.name, "description": t.description, "parameters": without_settings(t.input_schema),
        }}
        for t in tools
    ]


async def call(client, name, arguments):
    try:
        return (await client.call_tool(name, arguments)).structured_content
    except ToolError as err:
        return {"error": str(err)}


# In English the two words are easily mixed up, but in the regulation they are different things.
ENGLISH_TERMS = [
    (re.compile(r"\blicen[cs]", re.I), "الترخيص (لتشغيل المحطة)، وليس التصريح"),
    (re.compile(r"\bpermits?\b", re.I), "التصريح (لتركيب المحطة)، وليس الترخيص"),
]


def explain(question):
    """The question, with everyday words repeated in the formal Arabic of the regulations."""
    if language_of(question) == "en":
        terms = [arabic for word, arabic in ENGLISH_TERMS if word.search(question)]
        return f"{question} (المقصود: {terms[0]})" if len(terms) == 1 else question
    formal = to_formal(question)
    return question if formal == question else f"{question} (يعني: {formal})"


def in_context(question, earlier=()):
    """The question as the model sees it: after the earlier questions, if there are any."""
    if not earlier:
        return explain(question)
    before = " / ".join(f"«{q}»" for q in earlier)
    return f"{explain(question)}\n(سؤال متابعة، جاء بعد: {before}. افهمه على ضوء ما سبقه.)"


def passages_prompt(passages, question, earlier=()):
    language = language_of(question)
    return PASSAGES_PROMPT.format(
        passages="\n\n".join(f"[{p['number']}] {p['citation']}:\n{p['text']}" for p in passages),
        question=in_context(question, earlier), language=LANGUAGE_RULE[language],
        extra=WHO_GIVES_RULE if WHO_GIVES.search(question)
        else YES_NO_RULE if YES_NO.search(to_formal(question)) else "",
        not_enough=NOT_ENOUGH if language == "ar" else NOT_ENOUGH_EN,
    )


def for_model(name, result, question, earlier=()):
    """Tool result as text for the model."""
    if name == "search_regulations" and result.get("passages"):
        return passages_prompt(result["passages"], question, earlier)
    extra = CHANGED if name in ("run_mcda", "map_layers") and "error" not in result else ""
    result = {k: v for k, v in result.items() if k not in SETTINGS}
    return f"{json.dumps(result, ensure_ascii=False)}\n\n{extra}{LANGUAGE_RULE[language_of(question)]}"


# The change itself is confirmed by us, at the top of the answer.
CHANGED = "التغيير تم، وسيُذكر للمستخدم تلقائيًا في أول الجواب: لا تكرره، واعرض النتيجة فقط.\n"
TEXTS = yaml.safe_load(path("translations").read_text("utf-8"))
CONFIRM = {
    "ar": {"weight": "غيّرت وزن {name} لـ {value}%", "reset": "رجّعت الأوزان الأصلية",
           "show": "أظهرت طبقة {name}", "hide": "أخفيت طبقة {name}", "and": "، و",
           "sites": "أفضل المواقع بالأوزان الجديدة:", "sites_reset": "أفضل المواقع بالأوزان الأصلية:", "kept": "{kept} من {n} منها كانت بالنتيجة السابقة.",
           "visible": "الطبقات الظاهرة الآن: {names}.", "none": "ما في طبقات ظاهرة.", "list": "، "},
    "en": {"weight": "I set the {name} weight to {value}%", "reset": "I restored the default weights",
           "show": "I showed the {name} layer", "hide": "I hid the {name} layer", "and": ", and ",
           "sites": "The best sites with the new weights:", "sites_reset": "The best sites with the default weights:", "kept": "{kept} of these {n} were in the previous result.",
           "visible": "Layers shown now: {names}.", "none": "No layers are shown.", "list": ", "},
}
CHANGE_TOOLS = {"run_mcda", "map_layers"}


def change_result(answer, language, reset=False):
    """What a change led to, written from the tool results (a small model tends to repeat the change)."""
    words, lines = CONFIRM[language], []
    for tool in answer.tools:
        result = tool["result"]
        if tool["name"] == "run_mcda":
            lines.append(words["sites_reset" if reset else "sites"])
            lines += [f"{s['rank']}. {s['street'] or s['community']} – {s['score_percent']}%" for s in result["sites"]]
            lines.append(words["kept"].format(kept=result["sites_also_in_previous_result"], n=len(result["sites"])))
    if any(tool["name"] == "map_layers" for tool in answer.tools):
        names = [TEXTS[f"layer_{key}"][language] for key in answer.settings["visible"]]
        lines.append(words["visible"].format(names=words["list"].join(names)) if names else words["none"])
    return "\n".join(lines)


def confirmation(before, after, language, defaults):
    """One sentence that says what the answer changed in the sidebar, or "" if nothing."""
    words, done = CONFIRM[language], []
    if after["weights"] != before["weights"]:
        if after["weights"] == defaults:
            done.append(words["reset"])
        else:
            done += [words["weight"].format(name=TEXTS[f"criterion_{k}"][language], value=v)
                     for k, v in after["weights"].items() if before["weights"][k] != v]
    for key in [*after["visible"], *before["visible"]]:
        name = TEXTS[f"layer_{key}"][language]
        if key in after["visible"] and key not in before["visible"]:
            done.append(words["show"].format(name=name))
        elif key in before["visible"] and key not in after["visible"]:
            done.append(words["hide"].format(name=name))
    done = list(dict.fromkeys(done))
    return words["and"].join(done) + "." if done else ""


async def chat(llm, **arguments):
    """llm.chat, tried once more after a passing error (e.g. the graphics card ran out of memory)."""
    try:
        return await llm.chat(**arguments)
    except ollama.ResponseError as err:
        if not rag.is_passing(err):
            raise
        await asyncio.sleep(rag.RETRY_WAIT_S)
        return await llm.chat(**arguments)


def finish(answer, text, language):
    """Put the final text in the answer, and keep only the sources that it cites."""
    cited = {int(n) for n in re.findall(r"(?:\[|نص \()(\d+)[\])]", text)}
    text = text.strip('"')
    if NOT_ENOUGH in text or NOT_ENOUGH_EN in text:
        text, answer.sources = not_enough(language), []
    elif answer.sources:
        answer.sources = [s for s in answer.sources if s["number"] in cited] or answer.sources
    if len(re.sub(r"[\[\]\d\s.]", "", text)) < 3 and answer.sources:
        # The model only gave the passage number: show the passage itself.
        text = f"{answer.sources[0]['text']}\n\n{text}"
    key, word = ("note", "ملاحظة") if language == "ar" else ("note_en", "Note")
    notes = {t["result"][key] for t in answer.tools if t["result"].get(key)}
    answer.text = "\n\n".join([text, *(f"{word}: {n}." for n in notes if n not in text)])
    return answer


async def is_right(llm, model, options, question, answer, earlier=()):
    """Ask the model to check that a legal answer fits the question and the passages it cites."""
    if WHO_GIVES.search(question) and WHO_GETS.search(answer.text):
        return False  # the model itself does not notice this mix-up
    passage = "\n\n".join(f"{s['citation']}:\n{s['text']}" for s in answer.sources)
    prompt = CHECK_PROMPT.format(passage=passage, question=in_context(question, earlier), answer=answer.text)
    reply = await chat(llm, 
        model=model, messages=[{"role": "user", "content": prompt}],
        options=options, think=CFG["llm"]["think"], format=CHECK_FORMAT,
    )
    try:
        verdict = json.loads(reply.message.content)
        return all(verdict[check] for check in CHECKS)
    except (ValueError, KeyError, TypeError):  # unreadable verdict: do not trust the answer
        return False


async def answer_one_by_one(llm, model, options, question, answer, passages, earlier=()):
    """The first answer was wrong: try the best passages one at a time, so they cannot be mixed up.

    Every try has to pass the same check; if none does, the answer is "not enough information".
    """
    language = language_of(question)
    for passage in passages:
        prompt = passages_prompt([passage], question, earlier)
        reply = await chat(llm, 
            model=model, messages=[{"role": "user", "content": prompt}], options=options, think=CFG["llm"]["think"],
        )
        answer.sources = [passage]
        finish(answer, (reply.message.content or "").strip() or not_enough(language), language)
        if answer.sources and await is_right(llm, model, options, question, answer, earlier):
            return
    finish(answer, not_enough(language), language)


async def ask_async(question, model=None, history=(), weights=None, visible=None):
    """Answer a question, saying first what it changed in the weights or the map layers."""
    whole_cfg = load_config()
    defaults = {name: round(w["value"] * 100) for name, w in whole_cfg["weights"].items()}
    weights = defaults if weights is None else weights
    if visible is None:
        visible = [layer for layer, on in whole_cfg["app"]["layers"].items() if on]
    before = {"weights": weights, "visible": visible}
    answer = await answer_question(question, model, history, weights, visible)
    language = language_of(question)
    done = confirmation(before, answer.settings, language, defaults)
    if not done:
        return answer
    if all(t["name"] in CHANGE_TOOLS and "error" not in t["result"] for t in answer.tools):
        answer.text = change_result(answer, language, reset=answer.settings["weights"] == defaults)
    answer.text = f"{done}\n\n{answer.text}"
    return answer


async def answer_question(question, model, history, weights, visible):
    """Answer a question. history: earlier messages as {role, content}.

    weights (percent) and visible (map layers): the settings of the app. The answer is based on
    them, and answer.settings has them back, with the changes that the user asked for.
    """
    cfg = load_config()["llm"]
    # The questions just before this one, for a follow-up such as "and at home?"
    earlier = [m["content"] for m in history if m["role"] == "user"][-cfg["follow_up_questions"]:]
    model = model or cfg["default_model"]
    language = language_of(question)
    options = {key: cfg[key] for key in ("temperature", "num_ctx", "num_predict", "seed")}
    messages = [
        {"role": "system", "content": f"{SYSTEM}\n6. {LANGUAGE_RULE[language]}\n\n{NOW.format(weights)}"},
        *[{"role": m["role"], "content": m["content"]} for m in list(history)[-cfg["history_messages"]:]],
        # the model takes "هلأ" (now) for the name of a town
        {"role": "user", "content": re.sub(r"\b(هلأ|هلا|هسا)\b", "الآن", question)},
    ]
    llm = ollama.AsyncClient()
    answer = Answer(text="", settings={"weights": weights, "visible": visible})

    if OTHER_LICENCE.search(question):
        return finish(answer, not_enough(language), language)

    async with Client(SERVER) as client:
        if asks_for_procedure(question):
            # Too long for a small model to retell without mistakes: the tool's own words are the answer.
            result = await call(client, "licensing_steps", {"language": language})
            answer.tools.append({"name": "licensing_steps", "arguments": {"language": language}, "result": result})
            answer.sources = result["passages"]
            steps = "\n".join(f"{i}. {step}" for i, step in enumerate(result["steps"], 1))
            answer.text = f"{result['intro']}\n\n{steps}\n\n{result['note_home_charger']}"
            return answer

        all_tools = await client.list_tools()
        needs = {t.name: [k for k in SETTINGS if k in t.input_schema["properties"]] for t in all_tools}
        # The whole procedure has its own path above; offered here, it would be used for every legal question.
        tools = ollama_tools(t for t in all_tools if t.name != "licensing_steps")
        for round_number in range(cfg["max_tool_rounds"] + 1):
            last_round = round_number == cfg["max_tool_rounds"]
            reply = (await chat(
                llm, model=model, messages=messages, options=options, think=cfg["think"],
                tools=None if last_round else tools,  # then it has to answer with what it has
            )).message
            if not reply.tool_calls:
                text = (reply.content or "").strip() or "ما قدرت أجاوب، جرّب صياغة ثانية."
                if answer.tools or GREETING.match(question):
                    passages = answer.sources
                    finish(answer, text, language)
                    if answer.sources and not await is_right(llm, model, options, question, answer, earlier):
                        await answer_one_by_one(llm, model, options, question, answer, passages, earlier)
                    return answer
                # It wants to answer from its own memory: look in the documents instead.
                calls = [("search_regulations", {})]
            else:
                messages.append(reply)
                calls = [(c.function.name, c.function.arguments) for c in reply.tool_calls]

            for name, arguments in calls:
                arguments = {k: v for k, v in arguments.items() if v not in (None, "", "null") and k not in HIDDEN}
                if name == "search_regulations":
                    arguments = {"question": question}  # small models reword it badly
                    if earlier:
                        arguments["earlier"] = earlier
                current = {k: answer.settings[k] for k in needs.get(name, [])}
                result = await call(client, name, arguments | current)
                if name in ("run_mcda", "map_layers"):
                    answer.settings |= {k: result[k] for k in SETTINGS if k in result}
                answer.tools.append({"name": name, "arguments": arguments, "result": result})
                if name == "search_regulations":
                    answer.sources = result.get("passages", [])
                messages.append({
                    "role": "tool", "tool_name": name,
                    "content": for_model(name, result, question, earlier),
                })

            # Nothing relevant in the documents: do not let the model improvise.
            if all(t["name"] == "search_regulations" and t["result"].get("enough_info") is False for t in answer.tools):
                return finish(answer, not_enough(language), language)

    return finish(answer, not_enough(language), language)  # out of rounds


def ask(question, model=None, history=(), weights=None, visible=None):
    # On Windows, Streamlit picks an event loop that cannot start the MCP server process.
    loop = asyncio.ProactorEventLoop if sys.platform == "win32" else None
    return asyncio.run(ask_async(question, model, history, weights, visible), loop_factory=loop)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    result = ask(" ".join(sys.argv[1:]) or "شو أفضل 3 مواقع لشواحن جديدة؟")
    print("الأدوات:", [(t["name"], t["arguments"]) for t in result.tools])
    print(result.text)
    for s in result.sources:
        print(f"  [{s['number']}] {s['citation']}")
