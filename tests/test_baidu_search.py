"""由 Playwright codegen 录制脚本转换而来的百度搜索用例。

原始录制（步骤顺序保持不变）：
    page.goto("https://www.baidu.com/")
    page.locator("#kw").click()
    page.locator("#kw").fill("aaa")
    page.get_by_role("button", name="百度一下").click()
    page.locator("span").nth(1).click()
    page.goto("https://www.baidu.com/")

该用例需要访问外网（百度）。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 允许直接运行本文件（IDE 右键运行 / python tests/xxx.py）：
# 直接运行时 sys.path[0] 是 tests/，项目根不在搜索路径上会导致
# "No module named 'pages'" / "No module named 'core'"，这里把项目根加入搜索路径。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from pages.baidu_page import BaiduHomePage


@pytest.fixture()
def baidu_page(page, repository, reporter, tmp_path: Path) -> BaiduHomePage:
    # 关闭大模型层，保证该用例不联网调用模型
    return BaiduHomePage(page, repository, reporter, cache_file=tmp_path / "healing_cache.json", llm_provider=None)


def test_baidu_recorded_search_flow(baidu_page: BaiduHomePage) -> None:
    # 1) page.goto("https://www.baidu.com/")
    baidu_page.open()
    assert "baidu.com" in baidu_page.current_url()
    assert "百度" in baidu_page.page_title()

    # 2) page.locator("#kw").click()
    #    百度首页已改版，#kw 仍在 DOM 但不可见，由备选策略 #chat-textarea 自愈
    baidu_page.click_search_box()
    assert baidu_page.focused_element_id() in {"kw", "chat-textarea"}
    assert baidu_page.resolver.last_result("baidu.search_input").level in {"primary", "fallback"}

    # 3) page.locator("#kw").fill("aaa")
    baidu_page.fill_keyword("aaa")
    assert baidu_page.search_box_value() == "aaa"

    # 4) page.get_by_role("button", name="百度一下").click()
    baidu_page.click_search_button()
    assert baidu_page.current_url() != BaiduHomePage.HOME_URL

    # 5) page.locator("span").nth(1).click()
    #    录制脚本这里是索引定位，没有明确语义，无法从页面确认目标元素；
    #    按约定不在代码里臆造业务含义，仅原样执行并校验定位本身成功。
    baidu_page.click_recorded_second_span()
    assert baidu_page.resolver.last_result("baidu.recorded_span_index_1").level in {"primary", "fallback"}

    # 6) page.goto("https://www.baidu.com/")
    baidu_page.open()
    assert "baidu.com" in baidu_page.current_url()
    assert "百度" in baidu_page.page_title()
