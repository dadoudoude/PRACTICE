"""演示站点访问工具：把本地 HTML 转成 file:// URL。"""
from __future__ import annotations

from pathlib import Path

from .config import DEMO_SITE_DIR


def demo_url(version: str = "v1", page_name: str = "login.html") -> str:
    """返回演示站点页面 URL，version 取 v1（原始版本）/ v2（改版后元素全变）。"""
    path = Path(DEMO_SITE_DIR) / version / page_name
    if not path.exists():
        raise FileNotFoundError(f"演示页面不存在: {path}")
    return path.as_uri()
