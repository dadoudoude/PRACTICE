"""独立可运行演示：不依赖 pytest，直接跑通「原始页面 -> 改版页面」的自愈流程。

用法：
    py -3 run_demo.py
"""
from __future__ import annotations

from playwright.sync_api import sync_playwright

from core.browser import launch_chromium
from core.config import HEADLESS, LOCATOR_DIR, REPORT_DIR, SLOW_MO
from core.healing import ElementHealingError
from core.llm import StubProvider, build_provider
from core.locator import LocatorRepository
from core.mailer import send_healing_report
from core.report import HealingReporter
from pages.login_page import LoginPage


def main() -> None:
    repository = LocatorRepository(LOCATOR_DIR)
    reporter = HealingReporter(REPORT_DIR)
    cache_file = REPORT_DIR / ".healing_cache" / "locators.json"
    # 演示从干净缓存开始，保证每次都能看到完整降级链路（缓存复用本身由 pytest 用例覆盖）
    if cache_file.exists():
        cache_file.unlink()

    with sync_playwright() as playwright:
        browser = launch_chromium(playwright, headless=HEADLESS, slow_mo=SLOW_MO)
        for version, note in (("v1", "原始页面"), ("v2", "改版页面（id/属性/文案全部变更）")):
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()
            login_page = LoginPage(page, repository, reporter, cache_file=cache_file)
            print(f"\n=== 打开 {version} {note} ===")
            login_page.open(version)
            login_page.login("admin", "123456")
            print(f"[{version}] 页面提示: {login_page.message()}")
            for key in ("login.username", "login.password", "login.submit", "login.result"):
                result = login_page.resolver.last_result(key)
                print(
                    f"  - {key:<15} 层级={result.level:<10} 策略={result.strategy or '-':<38}"
                    f" 选择器={result.selector or '-'} 得分={result.score:.2f} 耗时={result.elapsed_ms}ms"
                )
            context.close()

        # ---------------------------- 大模型兜底层 ----------------------------
        provider = build_provider()
        if provider is None:
            provider = StubProvider({"checkout.submit": "#checkoutBtn", "checkout.hidden": "#hiddenPane"})
            print("\n[提示] 未配置 UI_LLM_BASE_URL / UI_LLM_API_KEY / UI_LLM_MODEL，使用离线 StubProvider 模拟模型返回")
        print(f"\n=== 大模型兜底层（provider={provider.name}）===")
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()
        checkout_page = LoginPage(page, repository, reporter, cache_file=cache_file, llm_provider=provider)
        checkout_page.open("v2")
        checkout_page.click("checkout.submit")
        result = checkout_page.resolver.last_result("checkout.submit")
        print(f"  - checkout.submit 层级={result.level} 选择器={result.selector} 耗时={result.elapsed_ms}ms")
        try:
            checkout_page.locator("checkout.hidden", timeout=300)
        except ElementHealingError:
            rejected = [event for event in reporter.events if event.key == "checkout.hidden"][-1]
            print(f"  - checkout.hidden 自愈失败（{rejected.level_label}: {rejected.error}）")
        context.close()
        browser.close()

    print("\n=== 自愈汇总 ===")
    for line in reporter.summary_lines():
        print(line)
    report_path = reporter.write()
    print(f"\n修复明细已写入: {report_path}")
    send_healing_report(reporter, report_path=report_path)


if __name__ == "__main__":
    main()
