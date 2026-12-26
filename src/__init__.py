# -*- coding: utf-8 -*-
"""Kioku Fastbar package entry point.

Headless-safe: importing ``src``, ``src.config``, or ``src.platform`` does not
import ``aqt`` or ``PyQt6`` when Anki is not running.
"""

from __future__ import annotations

import sys


def _has_anki_runtime() -> bool:
    return getattr(sys.modules.get("aqt"), "mw", None) is not None


if _has_anki_runtime():
    from . import fastbar

    fastbar.init_addon()
