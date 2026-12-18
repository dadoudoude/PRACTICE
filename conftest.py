"""pytest 全局夹具：浏览器、页面对象、自愈报告。"""
from __future__ import annotations

from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from core.browser import launch_chromium
from core.config import HEADLESS, LOCATOR_DIR, REPORT_DIR, SLOW_MO
from core.locator import LocatorRepository
from core.mailer import send_healing_report
from core.report import HealingReporter
from pages.login_page import LoginPage


@pytest.fixture(scope="session")
def browser(request):
    playwright = sync_playwright().start()
    # --headed（pytest-playwright 自带选项）优先；未指定时回退到 UI_HEADLESS 环境变量（默认 headless）
    headless = False if request.config.getoption("--headed") else HEADLESS
    browser = launch_chromium(playwright, headless=headless, slow_mo=SLOW_MO)
    yield browser
    browser.close()
    playwright.stop()


@pytest.fixture(scope="session")
def reporter(request) -> HealingReporter:
    healing_reporter = HealingReporter(REPORT_DIR)
    request.config._healing_reporter = healing_reporter
    return healing_reporter


@pytest.fixture()
def page(browser):
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    yield page
    context.close()


@pytest.fixture()
def repository() -> LocatorRepository:
    return LocatorRepository(LOCATOR_DIR)


@pytest.fixture()
def login_page(page, repository, reporter, tmp_path: Path) -> LoginPage:
    # 每个用例使用独立的缓存文件，避免用例之间相互影响；
    # llm_provider=None 显式关闭大模型层，保证测试默认不联网。
    return LoginPage(page, repository, reporter, cache_file=tmp_path / "healing_cache.json", llm_provider=None)


@pytest.fixture()
def make_login_page(page, repository, reporter, tmp_path: Path):
    """按需注入大模型 provider 的页面工厂。"""

    def _make(llm_provider=None, cache_name: str = "healing_cache.json") -> LoginPage:
        return LoginPage(
            page, repository, reporter, cache_file=tmp_path / cache_name, llm_provider=llm_provider
        )

    return _make


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    reporter = getattr(config, "_healing_reporter", None)
    if reporter is None or not reporter.events:
        return
    terminalreporter.section("元素自愈报告")
    for line in reporter.summary_lines():
        terminalreporter.write_line(line)
    path = reporter.write()
    terminalreporter.write_line(f"修复明细已保存: {path}")
    # 测试会话结束后把自愈报告通过邮件发出（失败仅记日志，不影响 pytest 退出码）
    send_healing_report(reporter, report_path=path)
