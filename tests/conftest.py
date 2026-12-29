"""Tests run offline: no Pi, no LLM, no web search. Dummy settings are set before any project module loads."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for key, value in {
    "NEBIUS_API_KEY": "test-key",
    "TAVILY_API_KEY": "test-key",
    "MODEL": "test-model",
    "PI_HOST": "pi.invalid",
    "PI_USER": "tester",
    "PI_KEY": "~/.ssh/does-not-exist",
}.items():
    os.environ[key] = value  # override .env so tests never touch real services
os.environ["USE_FAKE_AGENT"] = "1"
os.environ.pop("BENCH_FILE", None)

import pytest


@pytest.fixture(autouse=True)
def isolated_notebook(tmp_path, monkeypatch):
    """Every test gets its own empty lab notebook, so tests never touch notebook/notes.json."""
    monkeypatch.setenv("NOTEBOOK_FILE", str(tmp_path / "notebook.json"))
