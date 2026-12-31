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
    try:
        from . import updater

        updater.start(sys.modules["aqt"].mw)
    except Exception:
        pass  # Offline or incompatible hosts must still load Fastbar.

    try:
        from . import fastbar

        fastbar.init_addon()
    except Exception:
        # Let the host finish startup so the repair worker can run.
        import traceback

        traceback.print_exc()
