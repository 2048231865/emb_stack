"""Last-resort check shared by the harness entries, used only when the guard itself fails.

Same policy as raw_fallback in guard.sh: a command that looks like a flashing or
debug tool is blocked, everything else is let through.  Keep this module free of
imports from guard_debug_tools.py, which may be the part that is broken.
"""
from __future__ import annotations

import re

FALLBACK_RE = re.compile(
    r"openocd|pyocd|probe-rs|jlink|nrfjprog|stm32_programmer|st-link|stm32flash|st-flash|esptool|idf\.py|avrdude"
    r"|bossac|dfu-util|dfu-programmer|flashrom|hpm[_-][a-z0-9_-]*(mfg|isp|program|flash)|\bgdb\b|fastboot|\badb\s"
    r"|\b(make|west)\s+(flash|burn|program|erase|debug)|\bdd\b[^|;&]*of=|rom_(erase|write|load)|openocd[._]flash",
    re.I,
)


def fallback_reason(text: str, exc: Exception) -> str | None:
    """Reason for a denial, or None to let the call through."""
    if FALLBACK_RE.search(text):
        return f"emb_stack 守卫内部出错（{type(exc).__name__}），命令像烧录或调试工具，按保守策略拦截。"
    return None
