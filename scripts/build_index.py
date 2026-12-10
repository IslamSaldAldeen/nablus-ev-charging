"""Build the search index of the planning documents (about a minute). Ollama must be running.

Run:  .venv\\Scripts\\python scripts\\build_index.py
"""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from nablus_ev.config import load_config  # noqa: E402
from nablus_ev.rag import build_index  # noqa: E402

chunks = build_index(load_config())
for document, n in Counter(c["document"] for c in chunks).items():
    print(f"{n:4} chunks  {document}")
