"""Shared fixtures."""

import ollama
import pytest

from nablus_ev import mcda
from nablus_ev.config import GPKG, load_config


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def layer():
    """Read a layer of nablus.gpkg (each one only once)."""
    if not GPKG.exists():
        pytest.fail("nablus.gpkg not found: run prep.py and mcda.py first")
    cache = {}

    def read(name):
        if name not in cache:
            cache[name] = mcda.read(name)
        return cache[name]

    return read


def need_model(name):
    try:
        installed = [m.model for m in ollama.list().models]
    except Exception:
        pytest.skip("Ollama is not running")
    if not any(m == name or m.startswith(f"{name}:") for m in installed):
        pytest.skip(f"Ollama model {name} is not installed")


@pytest.fixture(scope="session")
def embedding_model(cfg):
    need_model(cfg["rag"]["embedding_model"])


@pytest.fixture(scope="session")
def chat_model(cfg, embedding_model):
    need_model(cfg["llm"]["default_model"])
