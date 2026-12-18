"""自愈框架的核心行为用例：主策略命中 / 备选策略自愈 / 相似度自愈 / 缓存复用 / 失败记录。"""
from __future__ import annotations

import sys
from pathlib import Path

# 允许直接运行本文件（IDE 右键运行 / python tests/xxx.py）：
# 直接运行时 sys.path[0] 是 tests/，项目根不在搜索路径上会导致
# "No module named 'pages'" / "No module named 'core'"，这里把项目根加入搜索路径。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from core.healing import ElementHealingError, score_candidate
from core.locator import LocatorSpec, Strategy


def test_v1_primary_strategy_without_healing(login_page):
    """原始 DOM：主策略直接命中，不产生自愈。"""
    login_page.open("v1")
    login_page.fill("login.username", "admin")

    assert login_page.locator("login.username").input_value() == "admin"
    result = login_page.resolver.last_result("login.username")
    assert result.level == "primary"
    assert result.strategy == "testid=username"


def test_v2_fallback_strategy_heals_username(login_page):
    """改版 DOM：主策略与中间备选全失败，由 xpath 备选策略自愈。"""
    login_page.open("v2")
    login_page.fill("login.username", "admin")

    assert login_page.locator("login.username").input_value() == "admin"
    result = login_page.resolver.last_result("login.username")
    assert result.level == "fallback"
    assert result.healed is True
    assert result.strategy.startswith("xpath=")
    assert len(result.attempts) == 4  # 前 4 条策略均失败后才命中


def test_v2_fallback_strategy_heals_password(login_page):
    login_page.open("v2")
    login_page.fill("login.password", "123456")

    result = login_page.resolver.last_result("login.password")
    assert result.level == "fallback"
    assert result.strategy == "css=input[type='password']"


def test_v2_similarity_heals_renamed_button(login_page):
    """按钮文案从「登 录」变「立即登录」，全部配置策略失效，由相似度兜底修复。"""
    login_page.open("v2")
    login_page.click("login.submit")
    login_page.wait_visible("login.result")

    result = login_page.resolver.last_result("login.submit")
    assert result.level == "similarity"
    assert result.score >= 0.55
    assert "#loginBtn" in result.selector


def test_v2_pure_similarity_without_any_strategy(login_page):
    """元素完全没有配置定位策略，只能靠语义相似度找到。"""
    login_page.open("v2")
    link = login_page.forgot_password_link()

    assert "忘记密码" in link.inner_text()
    result = login_page.resolver.last_result("login.forgot")
    assert result.level == "similarity"


def test_similarity_result_reused_from_cache(login_page):
    """相似度修复成功后写入缓存，下一次直接复用缓存选择器。"""
    login_page.open("v2")

    login_page.forgot_password_link()
    first = login_page.resolver.last_result("login.forgot")
    assert first.level == "similarity"

    login_page.forgot_password_link()
    second = login_page.resolver.last_result("login.forgot")
    assert second.level == "cache"
    assert second.selector == first.selector


def test_end_to_end_login_on_redesigned_page(login_page):
    """改版页面上的完整业务流程：三个元素全部自愈，业务断言依然通过。"""
    login_page.open("v2")
    login_page.login("admin", "123456")

    assert login_page.message() == "登录成功，欢迎 admin"
    levels = {
        key: login_page.resolver.last_result(key).level
        for key in ("login.username", "login.password", "login.submit", "login.result")
    }
    assert levels["login.username"] == "fallback"
    assert levels["login.password"] == "fallback"
    assert levels["login.submit"] == "similarity"
    assert levels["login.result"] == "similarity"
    assert "登录成功" in login_page.message()


def test_missing_element_raises_and_records_failure(login_page):
    """所有手段都失败时抛出明确异常，并记录一条失败事件。"""
    login_page.open("v2")
    login_page.resolver.register(
        LocatorSpec(
            key="demo.ghost",
            description="不存在的元素",
            strategies=[Strategy(by="css", value="#ghost-element")],
            expected_text="不存在的元素",
            tag="section",
        )
    )

    with pytest.raises(ElementHealingError) as excinfo:
        login_page.locator("demo.ghost", timeout=300)

    assert "demo.ghost" in str(excinfo.value)
    failed = login_page.reporter.latest_for("demo.ghost")
    assert failed.level == "failed"
    assert "ghost-element" in failed.attempts[0]


def test_score_candidate_prioritizes_text(login_page):
    """相似度打分：文本完全一致得分最高，无关元素得分很低。"""
    tokens = ["登录", "submit"]
    button = {"tag": "button", "text": "立即登录", "id": "loginBtn", "classes": "btn btn-primary"}
    unrelated = {"tag": "div", "text": "公司简介", "id": "footer", "classes": "footer"}

    assert score_candidate(button, tokens) > 0.8
    assert score_candidate(unrelated, tokens) < 0.3
