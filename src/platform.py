# -*- coding: utf-8 -*-
"""Pure-Python platform and profile detection for Kioku Fastbar.

Never calls ``platform.system()``.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Literal, Optional

MOBILE_BREAKPOINT_PT = 600
PROFILE_MODES = ("auto", "desktop", "mobile")
ProfileName = Literal["desktop", "mobile"]
ProfileMode = Literal["auto", "desktop", "mobile"]


@dataclass(frozen=True)
class EnvironmentInfo:
    sys_platform: str
    kioku_loaded: bool
    available_width: Optional[float] = None


def detect_environment(
    *,
    available_width: Optional[float] = None,
    sys_platform: Optional[str] = None,
    modules: Optional[dict[str, object]] = None,
) -> EnvironmentInfo:
    """Capture runtime environment signals without calling platform.system()."""
    plat = sys.platform if sys_platform is None else str(sys_platform)
    mods = sys.modules if modules is None else modules
    return EnvironmentInfo(
        sys_platform=plat,
        kioku_loaded="kioku" in mods,
        available_width=available_width,
    )


def is_mobile_environment(env: EnvironmentInfo) -> bool:
    """Return True when the runtime environment should use the mobile profile."""
    if env.sys_platform in ("ios", "android"):
        return True
    if env.kioku_loaded:
        return True
    if env.available_width is not None and env.available_width < MOBILE_BREAKPOINT_PT:
        return True
    return False


def resolve_profile(profile_mode: str, env: EnvironmentInfo) -> ProfileName:
    """Resolve active profile honoring explicit desktop/mobile overrides."""
    if profile_mode == "desktop":
        return "desktop"
    if profile_mode == "mobile":
        return "mobile"
    return "mobile" if is_mobile_environment(env) else "desktop"
