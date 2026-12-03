"""Roast AI message catalogues. English source text is the fallback language."""

import json
from pathlib import Path
import sys
from typing import Any

_language = 'ja'
_catalogues: dict[str, dict[str, str]] | None = None


def set_language(language: str) -> None:
    global _language
    _language = str(language or 'en').replace('-', '_')


def get_language() -> str:
    return _language


def catalogues() -> dict[str, dict[str, str]]:
    global _catalogues
    if _catalogues is None:
        candidates = [Path(__file__).with_name('roast_ai_locales.json')]
        if getattr(sys, 'frozen', False):
            candidates.append(Path(sys._MEIPASS) / 'artisanlib' / 'roast_ai_locales.json')
        _catalogues = {}
        for path in candidates:
            try:
                _catalogues = json.loads(path.read_text(encoding='utf-8'))
                break
            except (OSError, ValueError):
                continue
    return _catalogues


def tr(source: str, **values: Any) -> str:
    packs = catalogues()
    pack = packs.get(_language, packs.get(_language.split('_')[0], {}))
    text = pack.get(source) or source
    return text.format(**values) if values else text
