"""浏览器启动工具：缺少 headless shell 时自动回退到完整 chromium。"""
from __future__ import annotations

from typing import Optional

from playwright.sync_api import Browser, Playwright

from .config import HEADLESS, SLOW_MO
from .logger import get_logger

log = get_logger("ui.browser")


def launch_chromium(
    playwright: Playwright,
    headless: bool = HEADLESS,
    slow_mo: int = SLOW_MO,
    channel: Optional[str] = None,
) -> Browser:
    """启动 chromium；默认 headless shell 不可用时自动改用 channel="chromium"（完整版）。"""
    if channel:
        return playwright.chromium.launch(headless=headless, slow_mo=slow_mo, channel=channel)
    try:
        return playwright.chromium.launch(headless=headless, slow_mo=slow_mo)
    except Exception as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
        log.warning("默认 chromium 启动失败（%s），回退到 channel=chromium 重试", first_line)
        return playwright.chromium.launch(headless=headless, slow_mo=slow_mo, channel="chromium")
