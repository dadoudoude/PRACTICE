"""业务页面对象示例：登录页。"""
from __future__ import annotations

import sys
from pathlib import Path

# 允许本文件被直接运行（python pages/login_page.py 或 IDE 右键运行）：
# 直接运行时 sys.path[0] 是脚本所在目录 pages/，项目根不在搜索路径上会导致
# "No module named 'core'"，这里显式把项目根加入搜索路径。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.base_page import BasePage
from core.demo_site import demo_url


class LoginPage(BasePage):
    """登录页。同一套元素 key 可同时兼容改版前后的 DOM。"""

    def open(self, version: str = "v1") -> "LoginPage":
        self.goto(demo_url(version))
        return self

    def login(self, username: str, password: str) -> "LoginPage":
        self.fill("login.username", username)
        self.fill("login.password", password)
        self.click("login.submit")
        return self

    def message(self) -> str:
        return self.text_of("login.result")

    def forgot_password_link(self):
        return self.locator("login.forgot")
