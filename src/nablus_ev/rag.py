"""Search the planning regulations by meaning, with citations.

scripts/build_index.py builds the index once; search() then finds the articles
closest to a question, or says that the documents do not cover it.
"""

import json
import re
import sys
from pathlib import Path

import numpy as np
import ollama

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nablus_ev.config import PROCESSED, RAW, load_config  # noqa: E402
from nablus_ev.pdf_text import read_articles  # noqa: E402

VECTORS = PROCESSED / "rag_vectors.npy"
CHUNKS = PROCESSED / "rag_chunks.json"
NOT_ENOUGH = "ما في معلومات كافية بالوثائق"

# A chunk may only start at a list item, or after the end of a sentence.
LIST_ITEM = re.compile(r"^(\d+\s*[.)-]|[أ-ي]\s?[.-])\s")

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
        for article in read_articles(RAW / "docs" / filename):
            parts, size = [[]], 0
            for page, line in article["lines"]:
                last = parts[-1][-1][1] if parts[-1] else ""
                can_split = LIST_ITEM.match(line) or last.endswith((".", ":"))
                if size > cfg["rag"]["chunk_chars"] and can_split:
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


def embed(texts, model):
    # A single question is fast on the CPU, which leaves the small GPU to the chat model.
    options = {"num_gpu": 0} if len(texts) == 1 else {}
    vectors = np.array(ollama.embed(model=model, input=[normalise(t) for t in texts],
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
    vectors = embed(texts, cfg["rag"]["embedding_model"])
    PROCESSED.mkdir(parents=True, exist_ok=True)
    np.save(VECTORS, vectors)
    CHUNKS.write_text(json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")
    return chunks


def search(question, cfg=None):
    """Passages that answer the question. If none is close enough, enough_info is False."""
    cfg = cfg or load_config()
    if not VECTORS.exists():
        raise FileNotFoundError("Search index not found: run scripts/build_index.py first")
    vectors = np.load(VECTORS)
    chunks = json.loads(CHUNKS.read_text(encoding="utf-8"))

    scores = vectors @ embed([to_formal(question)], cfg["rag"]["embedding_model"])[0]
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
