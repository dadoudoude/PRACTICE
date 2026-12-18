"""统一日志输出。"""
from __future__ import annotations

import ctypes
import logging
import sys

_CONFIGURED = False


def _force_utf8_console() -> None:
    """Windows 下强制 stdout/stderr 与控制台均使用 UTF-8，避免中文日志乱码。

    乱码根因：Python 按 UTF-8 输出中文，但 cmd / PowerShell 默认代码页是 936(GBK)，
    下游按 GBK 解码 UTF-8 字节就会出现「閭欢宸插彂閫佽嚦」这类乱码。这里让 Python 侧
    用 UTF-8 写、同时把控制台代码页切到 65001(UTF-8)，两边一致即不再乱码。
    """
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
    except Exception:
        pass


def get_logger(name: str = "ui") -> logging.Logger:
    global _CONFIGURED
    if not _CONFIGURED:
        _force_utf8_console()
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", "%H:%M:%S")
        )
        root = logging.getLogger("ui")
        root.setLevel(logging.INFO)
        root.addHandler(handler)
        root.propagate = False
        _CONFIGURED = True
    return logging.getLogger(name)
