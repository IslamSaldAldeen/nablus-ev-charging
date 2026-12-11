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
from fastmcp import Client
from fastmcp.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nablus_ev.config import load_config  # noqa: E402
from nablus_ev.rag import NOT_ENOUGH  # noqa: E402

SERVER = Path(__file__).with_name("mcp_server.py")

SYSTEM = """أنت مساعد لمشروع اختيار مواقع شواحن السيارات الكهربائية في نابلس.
القواعد:
1. استخدم أداة قبل أي جواب عن المواقع أو الأعداد أو القوانين، ولا تجب من معرفتك العامة.
2. جاوب بجمل قصيرة وواضحة، وبالأرقام الموجودة في نتيجة الأداة فقط.
3. أي سؤال عن القوانين أو التراخيص أو شروط الشحن أو أسعاره: استخدم search_regulations.
4. إذا كان السؤال خارج موضوع المشروع، قل إنه خارج تخصصك ولا تجب عليه."""

# Sent together with the passages: a small model follows the rules best right before it answers.
PASSAGES_PROMPT = """نصوص من الأنظمة:

{passages}

السؤال: {question}

جاوب عن السؤال من هذه النصوص فقط، بجملة كاملة أو جملتين، ثم رقم النص. مثال على الشكل: "يلزم كذا وكذا [2]."
- اقرأ كل النصوص، واختر النص الذي يجيب عن السؤال نفسه بالضبط.
- لا تخلط بين التصريح (لتركيب المحطة) والترخيص (لتشغيلها)، ولا بين مدة سريان الشيء ومهلة إصداره.
- لا تكتب رقم النص وحده بدون جواب.
- لا تضف أي معلومة غير مكتوبة. إذا لم يكن الجواب مكتوبًا صراحة، اكتب فقط: {not_enough}
- {language}"""

# A second look at a legal answer, before the user sees it.
CHECK_PROMPT = """نص من القانون:
{passage}

السؤال: {question}
الجواب المقترح: {answer}

افحص الجواب بدقة:
- same_subject: هل يتحدث الجواب عن نفس الشخص أو الشيء المسؤول عنه بالضبط؟ (مثلًا: الرئيس غير نائب الرئيس، والتصريح غير الترخيص)
- answers_question: هل يعطي الجواب المعلومة المطلوبة في السؤال نفسها؟
- supported: هل معنى الجواب مكتوب في النص؟"""
CHECK_FORMAT = {
    "type": "object",
    "properties": {k: {"type": "boolean"} for k in ("same_subject", "answers_question", "supported")},
    "required": ["same_subject", "answers_question", "supported"],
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


def ollama_tools(tools):
    return [
        {"type": "function", "function": {
            "name": t.name, "description": t.description, "parameters": t.input_schema,
        }}
        for t in tools
    ]


async def call(client, name, arguments):
    try:
        return (await client.call_tool(name, arguments)).structured_content
    except ToolError as err:
        return {"error": str(err)}


def for_model(name, result, question):
    """Tool result as text for the model."""
    if name == "search_regulations" and result.get("passages"):
        passages = "\n\n".join(f"[{p['number']}] {p['citation']}:\n{p['text']}" for p in result["passages"])
        language = language_of(question)
        return PASSAGES_PROMPT.format(
            passages=passages, question=question, language=LANGUAGE_RULE[language],
            not_enough=NOT_ENOUGH if language == "ar" else NOT_ENOUGH_EN,
        )
    return f"{json.dumps(result, ensure_ascii=False)}\n\n{LANGUAGE_RULE[language_of(question)]}"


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


async def is_right(llm, model, options, question, answer):
    """Ask the model to check that a legal answer fits the question and the passages it cites."""
    passage = "\n\n".join(f"{s['citation']}:\n{s['text']}" for s in answer.sources)
    prompt = CHECK_PROMPT.format(passage=passage, question=question, answer=answer.text)
    reply = await llm.chat(
        model=model, messages=[{"role": "user", "content": prompt}],
        options=options, think=False, format=CHECK_FORMAT,
    )
    try:
        return all(json.loads(reply.message.content).values())
    except (ValueError, AttributeError):  # unreadable verdict: do not trust the answer
        return False


async def ask_async(question, model=None, history=()):
    """Answer a question. history: earlier messages as {role, content}."""
    cfg = load_config()["llm"]
    model = model or cfg["default_model"]
    language = language_of(question)
    options = {"temperature": 0, "num_ctx": cfg["num_ctx"], "num_predict": cfg["num_predict"]}
    messages = [
        {"role": "system", "content": f"{SYSTEM}\n5. {LANGUAGE_RULE[language]}"},
        *[{"role": m["role"], "content": m["content"]} for m in list(history)[-4:]],
        {"role": "user", "content": question},
    ]
    llm = ollama.AsyncClient()
    answer = Answer(text="")

    async with Client(SERVER) as client:
        tools = ollama_tools(await client.list_tools())
        for round_number in range(cfg["max_tool_rounds"] + 1):
            last_round = round_number == cfg["max_tool_rounds"]
            reply = (await llm.chat(
                model=model, messages=messages, options=options, think=False,
                tools=None if last_round else tools,  # then it has to answer with what it has
            )).message
            if not reply.tool_calls:
                text = (reply.content or "").strip() or "ما قدرت أجاوب، جرّب صياغة ثانية."
                if answer.tools or GREETING.match(question):
                    finish(answer, text, language)
                    if answer.sources and not await is_right(llm, model, options, question, answer):
                        finish(answer, not_enough(language), language)
                    return answer
                # It wants to answer from its own memory: look in the documents instead.
                calls = [("search_regulations", {})]
            else:
                messages.append(reply)
                calls = [(c.function.name, c.function.arguments) for c in reply.tool_calls]

            for name, arguments in calls:
                arguments = {k: v for k, v in arguments.items() if v not in (None, "", "null")}
                if name == "search_regulations":
                    arguments = {"question": question}  # small models reword it badly
                result = await call(client, name, arguments)
                answer.tools.append({"name": name, "arguments": arguments, "result": result})
                if name == "search_regulations":
                    answer.sources = result.get("passages", [])
                messages.append({
                    "role": "tool", "tool_name": name,
                    "content": for_model(name, result, question),
                })

            # Nothing relevant in the documents: do not let the model improvise.
            if all(t["name"] == "search_regulations" and t["result"].get("enough_info") is False for t in answer.tools):
                return finish(answer, not_enough(language), language)

    return finish(answer, not_enough(language), language)  # out of rounds


def ask(question, model=None, history=()):
    # On Windows, Streamlit picks an event loop that cannot start the MCP server process.
    loop = asyncio.ProactorEventLoop if sys.platform == "win32" else None
    return asyncio.run(ask_async(question, model, history), loop_factory=loop)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    result = ask(" ".join(sys.argv[1:]) or "شو أفضل 3 مواقع لشواحن جديدة؟")
    print("الأدوات:", [(t["name"], t["arguments"]) for t in result.tools])
    print(result.text)
    for s in result.sources:
        print(f"  [{s['number']}] {s['citation']}")
