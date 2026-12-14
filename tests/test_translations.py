"""Check that every translation file has the same keys and placeholders as en.json."""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

TRANSLATIONS = Path(__file__).parents[1] / "custom_components" / "gecko" / "translations"


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten(value, path))
        else:
            flat[path] = value
    return flat


ENGLISH = _flatten(json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8")))


@pytest.mark.parametrize("language", ["fr", "es"])
def test_translation_matches_english(language: str) -> None:
    other = _flatten(json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8")))

    assert other.keys() == ENGLISH.keys()
    for key, text in ENGLISH.items():
        assert set(re.findall(r"{\w+}", other[key])) == set(re.findall(r"{\w+}", text)), key
