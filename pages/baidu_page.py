"""百度首页页面对象。

由 Playwright codegen 录制脚本整理而来：

    page.goto("https://www.baidu.com/")
    page.locator("#kw").click()
    page.locator("#kw").fill("aaa")
    page.get_by_role("button", name="百度一下").click()
    page.locator("span").nth(1).click()
    page.goto("https://www.baidu.com/")

每个方法对应录制脚本中的一行操作，元素定位全部走 locators/baidu.yaml 中的 key。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 允许本文件被直接运行（python pages/baidu_page.py 或 IDE 右键运行）：
# 直接运行时 sys.path[0] 是脚本所在目录 pages/，项目根不在搜索路径上会导致
# "No module named 'core'"，这里显式把项目根加入搜索路径。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.base_page import BasePage
from core.browser import launch_chromium
from core.config import LOCATOR_DIR, REPORT_DIR
from core.locator import LocatorRepository
from core.mailer import send_healing_report
from core.report import HealingReporter
from playwright.sync_api import sync_playwright


class BaiduHomePage(BasePage):
    HOME_URL = "https://www.baidu.com/"

    def open(self) -> "BaiduHomePage":
        """对应 page.goto("https://www.baidu.com/")。"""
        self.goto(self.HOME_URL, wait_until="load")
        # 首页输入框有两种形态（旧版 #kw / 改版后 #chat-textarea），任一等可见即视为就绪
        self.page.wait_for_function(
            """() => ['#kw', '#chat-textarea'].some((sel) => {
                const el = document.querySelector(sel);
                return el && el.getBoundingClientRect().height > 0;
            })""",
            timeout=self.timeout,
        )
        return self

    def click_search_box(self) -> None:
        """对应 page.locator("#kw").click()。"""
        self.click("baidu.search_input")

    def fill_keyword(self, keyword: str) -> None:
        """对应 page.locator("#kw").fill("aaa")。"""
        self.fill("baidu.search_input", keyword)

    def click_search_button(self) -> None:
        """对应 page.get_by_role("button", name="百度一下").click()。"""
        self.click("baidu.search_button")
        # 点击后离开首页：正常环境进入搜索结果页，headless 环境百度可能跳转安全验证页
        self.page.wait_for_url(lambda url: not url.rstrip("/").endswith("www.baidu.com"), timeout=self.timeout)
        self.page.wait_for_load_state("domcontentloaded")

    def click_recorded_second_span(self) -> None:
        """对应 page.locator("span").nth(1).click()。

        注意：这里录制下来的是纯索引定位，没有任何语义信息。无法从页面上确认
        这个「第二个 span」真实指向哪个业务元素（搜索结果页里可能是热榜/翻页区块；
        headless 落到百度安全验证页时是「刷新」图标的外层 span），因此保留原始
        索引行为，不做语义猜测，元素定义见 locators/baidu.yaml 的同名 key。
        """
        # 跳转后的结果页/安全验证页是异步渲染的，给定位留出与录制脚本默认超时相当的等待时间
        self.click("baidu.recorded_span_index_1", timeout=self.timeout)

    # ------------------------------------------------------------------ 断言辅助
    def current_url(self) -> str:
        return self.page.url

    def page_title(self) -> str:
        return self.page.title()

    def search_box_value(self) -> str:
        return self.locator("baidu.search_input").input_value()

    def focused_element_id(self) -> str:
        return self.page.evaluate(
            "() => (document.activeElement && (document.activeElement.id || document.activeElement.tagName)) || ''"
        )


def _run_demo() -> None:
    """直接运行本文件时的入口：以可见浏览器（headless=False）跑一遍百度搜索录制流程。

    用法：
        py pages/baidu_page.py
    """
    repository = LocatorRepository(LOCATOR_DIR)
    reporter = HealingReporter(REPORT_DIR)
    # 独立缓存文件，从干净状态开始，保证每次都能看到完整降级链路
    cache_file = REPORT_DIR / ".healing_cache" / "baidu_demo.json"
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    if cache_file.exists():
        cache_file.unlink()

    # 固定 headless=False 弹出可见窗口；slow_mo 让操作慢一点便于观察
    try:
        playwright = sync_playwright().start()
        browser = launch_chromium(playwright, headless=False, slow_mo=200)
    except Exception as exc:
        msg = str(exc)
        if "Executable doesn't exist" in msg or "browserType.launch" in msg:
            print("[错误] Playwright 浏览器未安装，请先执行: py -m playwright install chromium")
        print(f"[错误] 浏览器启动失败: {msg}")
        sys.exit(2)

    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    # llm_provider=None 关闭大模型层，保证演示不联网调用模型
    baidu = BaiduHomePage(page, repository, reporter, cache_file=cache_file, llm_provider=None)
    try:
        print("==> 1. 打开百度首页")
        baidu.open()
        print(f"    url={baidu.current_url()}  title={baidu.page_title()}")

        print("==> 2. 点击搜索框（#kw 失效时由 #chat-textarea 自愈）")
        baidu.click_search_box()
        print(f"    聚焦元素: {baidu.focused_element_id()}")

        print('==> 3. 输入关键词 "aaa"')
        baidu.fill_keyword("aaa")
        print(f"    输入框值: {baidu.search_box_value()}")

        print("==> 4. 点击「百度一下」")
        baidu.click_search_button()
        print(f"    跳转后 url={baidu.current_url()}")

        print("==> 5. 点击录制脚本中的第二个 span（索引定位）")
        baidu.click_recorded_second_span()

        print("==> 6. 回到百度首页")
        baidu.open()
        print(f"    url={baidu.current_url()}  title={baidu.page_title()}")
    finally:
        context.close()
        browser.close()
        playwright.stop()

    print("\n=== 自愈明细 ===")
    for key in ("baidu.search_input", "baidu.search_button", "baidu.recorded_span_index_1"):
        result = baidu.resolver.last_result(key)
        if result is None:
            continue
        print(
            f"  - {key:<28} 层级={result.level:<10} 策略={result.strategy or '-':<32}"
            f" 选择器={result.selector or '-'} 得分={result.score:.2f} 耗时={result.elapsed_ms}ms"
        )
    print("\n=== 自愈汇总 ===")
    for line in reporter.summary_lines():
        print(line)
    report_path = reporter.write()
    print(f"\n修复明细已写入: {report_path}")
    send_healing_report(reporter, report_path=report_path)


if __name__ == "__main__":
    _run_demo()
