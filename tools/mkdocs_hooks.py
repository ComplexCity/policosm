"""MkDocs hook: copy the tutorial notebooks from examples/notebooks (their only source) into docs/tutorials."""

import logging
import shutil
from pathlib import Path


log = logging.getLogger("mkdocs.hooks.tutorials")
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples" / "notebooks"
TARGET = ROOT / "docs" / "tutorials"


def _tutorials(nav):
    for item in nav:
        values = item.values() if isinstance(item, dict) else [item]
        for value in values:
            if isinstance(value, list):
                yield from _tutorials(value)
            elif isinstance(value, str) and value.startswith("tutorials/") and value.endswith(".ipynb"):
                yield Path(value).name


def on_config(config, **kwargs):
    TARGET.mkdir(parents=True, exist_ok=True)
    for name in _tutorials(config["nav"] or []):
        source = SOURCE / name
        if source.exists():
            shutil.copy2(source, TARGET / name)
        else:
            log.warning("tutorial notebook not found: %s", source)
    return config
