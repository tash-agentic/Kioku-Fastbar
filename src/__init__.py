# -*- coding: utf-8 -*-
"""Kioku Fastbar package entry point.

Headless-safe: importing ``src``, ``src.config``, or ``src.platform`` does not
import ``aqt`` or ``PyQt6`` when Anki is not running.
"""

from __future__ import annotations

import importlib.util
import sys


def _has_anki_runtime() -> bool:
    if "aqt" in sys.modules:
        aqt_mod = sys.modules["aqt"]
        return getattr(aqt_mod, "mw", None) is not None
    if importlib.util.find_spec("aqt") is None:
        return False
    try:
        import aqt  # type: ignore[import-not-found]
    except Exception:
        return False
    return getattr(aqt, "mw", None) is not None


if _has_anki_runtime():
    from . import fastbar

    fastbar.init_addon()
