"""Read Arabic PDF text in the right order, and split it into articles.

PyMuPDF's plain text has three problems with our documents: words around numbers
come out in the wrong order, "لا" comes out as "ال", and law 1/1997 has the wrong
digits. All three are fixed here by looking at the glyphs: where each one is on the
page, and (for digits) its number in the Times New Roman font.
"""

import re

import pymupdf

FIRST_DIGIT_GLYPH = 19  # glyph of "0" in Times New Roman; "1" is 20, and so on
DIACRITICS = re.compile(r"[\u064b-\u0652]")
PAGE_HEADER = re.compile(r"^(العدد.*|\d+|\d+ \d{4}/\d+/\d+)$")
HEADER_WORDS = ("ديوان الفتوى", "الوقائع الفلسطينية", "الرقم المرجعي", "المرجع الإلكتروني", "lab.pna.ps", "REFERENCE FOR")
ARTICLE = re.compile(r"^(?:ال)?مادة\s*\(\s*(\d+)\s*\)$")


def page_lines(page):
    """Text lines of a page, top to bottom."""
    glyphs = []  # [y, x left, x right, text]
    for span in page.get_texttrace():
        times = "Times" in span["font"]
        for code, glyph, (x, y), box in span["chars"]:
            char = chr(code)
            if DIACRITICS.match(char):  # drawn as separate marks that break up the words
                continue
            if glyph < 0 and glyphs:  # second letter of a ligature such as "لا"
                glyphs[-1][3] += char
                continue
            if char.isdigit() and times:
                digit = glyph - FIRST_DIGIT_GLYPH
                if not 0 <= digit <= 9:
                    raise ValueError(f"Unknown digit glyph {glyph} on page {page.number + 1}")
                char = str(digit)
            glyphs.append([y, x, box[2], char])

    rows = []
    for g in sorted(glyphs, key=lambda g: g[0]):
        if rows and g[0] - rows[-1][0][0] < 3:
            rows[-1].append(g)
        else:
            rows.append([g])

    lines = []
    for row in rows:
        row.sort(key=lambda g: -g[1])  # Arabic: right to left
        text, left = "", None
        for _, x, right, char in row:
            if left is not None and left - right > 2:
                text += " "
            text += char
            left = x
        # numbers and Latin words read left to right
        text = re.sub(r"[0-9A-Za-z][0-9A-Za-z./:,-]*[0-9A-Za-z]", lambda m: m.group()[::-1], text)
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r" +([،.:؛)])", r"\1", text)
        text = re.sub(r"\( +", "(", text)
        if text and not PAGE_HEADER.match(text) and not any(w in text for w in HEADER_WORDS):
            lines.append(text)
    return lines


def read_articles(path):
    """List of {article, lines: [(page, text)]}; article 0 is the text before article 1."""
    articles = [{"article": 0, "lines": []}]
    with pymupdf.open(path) as doc:
        for page in doc:
            for line in page_lines(page):
                match = ARTICLE.match(line)
                # articles come in order, so anything else is only a reference to one
                if match and int(match.group(1)) == articles[-1]["article"] + 1:
                    articles.append({"article": int(match.group(1)), "lines": []})
                else:
                    articles[-1]["lines"].append((page.number + 1, line))
    return articles
