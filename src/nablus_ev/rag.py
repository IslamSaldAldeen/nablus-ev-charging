"""Search the planning regulations by meaning, with citations.

scripts/build_index.py builds the index once; search() then finds the articles
closest to a question, or says that the documents do not cover it.
"""

import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import ollama

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nablus_ev.config import load_config, path  # noqa: E402
from nablus_ev.pdf_text import read_articles  # noqa: E402

VECTORS = path("rag_vectors")
CHUNKS = path("rag_chunks")
NOT_ENOUGH = "ما في معلومات كافية بالوثائق"

# A chunk may only start at a list item, or after the end of a sentence.
LIST_ITEM = re.compile(r"^(\d+\s*[.)-]|[أ-ي]\s?[.-])\s")
# In the article of definitions, each term gets a chunk of its own: one long chunk of many terms is
# not close enough to a question about one of them ("who grants the licence?").
DEFINITIONS = "المعاني المخصصة"
TERM = re.compile(r"^[^\d:.()]{2,30}:\s*\S")

# The regulations are in formal Arabic, so everyday words in a question are translated first.
DIALECT = {
    "شو": "ما", "مين": "من الذي", "بيعطي": "يمنح", "قديش": "كم", "وين": "أين", "ليش": "لماذا",
    "بقدر": "هل يجوز", "بدي": "هل يلزم", "لازم": "يجب", "جوا": "داخل", "حوالين": "حول",
    "كازية": "محطة محروقات", "الكازية": "محطة المحروقات", "كهربا": "كهرباء", "الكهربا": "الكهرباء",
    "شاحن": "محطة شحن", "الشاحن": "محطة الشحن", "بالبيت": "في مكان السكن", "البيت": "مكان السكن",
    "رفضوا": "رفض", "تأمين": "بوليصة تأمين", "أركب": "تركيب", "أحط": "تركيب",
    "العقوبة": "إجراءات المخالفة", "بيختار": "ينتخب", "مسموح": "هل يجوز", "بمصاري": "لأغراض تجارية", "لكم": "كم", "بينتخب": "ينتخب",
}


# "Who gives the licence" and "who gets it" look alike to a small model, so the first is spelled out.
WHO_GIVES = re.compile(r"\bمين\s+(اللي\s+)?(بيعطي|بعطي|بيمنح|بمنح|بيصدر|بصدر)\b")


def to_formal(question):
    question = WHO_GIVES.sub("ما هي الجهة الرسمية التي تمنح", question)
    return re.sub(r"\w+", lambda m: DIALECT.get(m.group(), m.group()), question)


def normalise(text):
    """Same spelling for the documents and the questions (used for searching only)."""
    text = re.sub(r"[\u064b-\u0652\u0640]", "", text)  # diacritics, tatweel
    text = re.sub(r"[أإآ]", "ا", text).replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", text).strip()


def make_chunks(cfg, only=None):
    """All the chunks, or those of one document."""
    chunks = []
    for filename, title in cfg["rag"]["documents"].items():
        if only not in (None, filename):
            continue
        for article in read_articles(path("regulations") / filename):
            parts, size = [[]], 0
            defines = any(DEFINITIONS in line for _, line in article["lines"])
            for page, line in article["lines"]:
                last = parts[-1][-1][1] if parts[-1] else ""
                can_split = LIST_ITEM.match(line) or last.endswith((".", ":"))
                new_term = defines and TERM.match(line) and any(TERM.match(text) for _, text in parts[-1])
                if new_term or (size > cfg["rag"]["chunk_chars"] and can_split):
                    parts.append([])
                    size = 0
                parts[-1].append((page, line))
                size += len(line)
            for part in filter(None, parts):
                chunks.append({
                    "document": title,
                    "file": filename,
                    "article": article["article"],
                    "page": part[0][0],
                    "page_end": part[-1][0],
                    "text": "\n".join(line for _, line in part),
                })
    return chunks


def is_passing(err):
    """A server error that may pass: Ollama out of (graphics) memory, or its model process stopped."""
    return isinstance(err, ollama.ResponseError) and (err.status_code >= 500 or "memory" in str(err).lower())


def retry(function, **arguments):
    """Call Ollama; after a passing error, wait a moment and try once more."""
    try:
        return function(**arguments)
    except ollama.ResponseError as err:
        if not is_passing(err):
            raise
        time.sleep(RETRY_WAIT_S)
        return function(**arguments)


RETRY_WAIT_S = 2


def embed(texts, cfg):
    options = {"num_gpu": cfg["embedding_gpu_layers"]}
    vectors = np.array(retry(ollama.embed, model=cfg["embedding_model"], input=[normalise(t) for t in texts],
                             options=options).embeddings)
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def article_name(chunk):
    return f"مادة ({chunk['article']})" if chunk["article"] else "المقدمة"


def citation(chunk):
    pages = f"ص {chunk['page']}"
    if chunk["page_end"] > chunk["page"]:
        pages += f"-{chunk['page_end']}"
    return f"{chunk['document']}، {article_name(chunk)}، {pages}"


def build_index(cfg):
    chunks = make_chunks(cfg)
    texts = [f"{c['document']}\n{article_name(c)}\n{c['text']}" for c in chunks]
    vectors = embed(texts, cfg["rag"])
    VECTORS.parent.mkdir(parents=True, exist_ok=True)
    np.save(VECTORS, vectors)
    CHUNKS.write_text(json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")
    return chunks


def search(question, cfg=None, earlier=()):
    """Passages that answer the question. If none is close enough, enough_info is False.

    earlier: the previous questions of the chat, so that a follow-up ("and at home?") is understood.
    Each passage keeps its best score, with them or without them: a question on a new subject is
    still found by itself.
    """
    cfg = cfg or load_config()
    if not VECTORS.exists():
        raise FileNotFoundError("Search index not found: run scripts/build_index.py first")
    vectors = np.load(VECTORS)
    chunks = json.loads(CHUNKS.read_text(encoding="utf-8"))

    queries = [question, "\n".join([*earlier, question])] if earlier else [question]
    scores = (vectors @ embed([to_formal(q) for q in queries], cfg["rag"]).T).max(axis=1)
    best = np.argsort(-scores)[: cfg["rag"]["top_k"]]
    passages = [
        {
            **chunks[i],
            "score": round(float(scores[i]), 3),
            "citation": citation(chunks[i]),
        }
        for i in best
        if scores[i] >= cfg["rag"]["min_score"]
    ]
    result = {"enough_info": bool(passages), "best_score": round(float(scores.max()), 3), "passages": passages}
    if not passages:
        result["message"] = NOT_ENOUGH
    return result
