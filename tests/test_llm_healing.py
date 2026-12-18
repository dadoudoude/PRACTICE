"""大模型兜底层用例：未配置时自动跳过、stub 采信、DOM 校验拒绝、缓存复用、OpenAI 适配器离线解析。"""
from __future__ import annotations

import sys
from pathlib import Path

# 允许直接运行本文件（IDE 右键运行 / python tests/xxx.py）：
# 直接运行时 sys.path[0] 是 tests/，项目根不在搜索路径上会导致
# "No module named 'pages'" / "No module named 'core'"，这里把项目根加入搜索路径。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import json

import pytest

from core.healing import ElementHealingError
from core.llm import (
    LlmProvider,
    LlmRequest,
    OpenAICompatibleProvider,
    StubProvider,
    build_provider,
    extract_selector,
    normalize_selector,
)


def test_build_provider_respects_env(monkeypatch):
    """provider 由环境变量决定：未配齐凭据时返回 None，即该层自动跳过。"""
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.setattr(f"core.llm.{name}", "")

    monkeypatch.setattr("core.llm.LLM_PROVIDER", "auto")
    assert build_provider() is None

    monkeypatch.setattr("core.llm.LLM_PROVIDER", "none")
    assert build_provider() is None

    monkeypatch.setattr("core.llm.LLM_PROVIDER", "stub")
    assert isinstance(build_provider(), StubProvider)

    monkeypatch.setattr("core.llm.LLM_PROVIDER", "openai")
    monkeypatch.setattr("core.llm.LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setattr("core.llm.LLM_API_KEY", "sk-test")
    monkeypatch.setattr("core.llm.LLM_MODEL", "demo-model")
    provider = build_provider()
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.model == "demo-model"
    assert provider.available is True


def test_llm_layer_skipped_when_not_configured(login_page):
    """未配置大模型时，前四层失败后直接抛错，不会触发任何 LLM 事件。"""
    login_page.open("v2")

    with pytest.raises(ElementHealingError) as excinfo:
        login_page.locator("checkout.submit", timeout=300)

    assert "大模型" in str(excinfo.value)
    assert login_page.reporter.latest_for("checkout.submit").level == "failed"
    assert all(event.level not in {"llm", "llm_rejected"} for event in login_page.reporter.events)


def test_llm_heals_after_similarity_fails(make_login_page):
    """相似度无法命中时由大模型给出选择器，DOM 校验通过后采信并记录到报告。"""
    stub = StubProvider({"checkout.submit": "#checkoutBtn"})
    app = make_login_page(llm_provider=stub)
    app.open("v2")

    app.click("checkout.submit")

    result = app.resolver.last_result("checkout.submit")
    assert result.level == "llm"
    assert result.selector == "css=#checkoutBtn"
    assert result.healed is True
    # provider 确实收到了带页面快照的请求
    assert stub.calls and stub.calls[0].key == "checkout.submit"
    assert any("checkoutBtn" in line for line in stub.calls[0].elements)

    event = app.reporter.latest_for("checkout.submit")
    assert event.level == "llm"
    assert event.strategy == "llm:stub"
    assert app.reporter.stats()["llm"] == 1
    # 采信后写入缓存，供下次快路径复用
    assert app.resolver.cache.get("checkout.submit")["selector"] == "css=#checkoutBtn"


def test_llm_fix_reused_from_cache_without_calling_model(make_login_page):
    """大模型修复成功并落缓存后，第二次定位直接走缓存，不再调用模型。"""
    stub = StubProvider({"checkout.submit": "#checkoutBtn"})
    app = make_login_page(llm_provider=stub)
    app.open("v2")

    app.locator("checkout.submit")
    app.locator("checkout.submit")

    assert len(stub.calls) == 1
    result = app.resolver.last_result("checkout.submit")
    assert result.level == "cache"
    assert result.strategy == "llm:stub"


def test_llm_selector_rejected_when_not_unique(make_login_page):
    """模型给出匹配多个元素的选择器时拒绝采信，并记录 llm_rejected。"""
    stub = StubProvider({"checkout.submit": "div"})
    app = make_login_page(llm_provider=stub)
    app.open("v2")

    with pytest.raises(ElementHealingError):
        app.locator("checkout.submit", timeout=300)

    rejected = [event for event in app.reporter.events if event.level == "llm_rejected"]
    assert rejected and "不唯一" in rejected[-1].error
    assert app.resolver.cache.get("checkout.submit") is None


def test_llm_selector_rejected_when_element_invisible(make_login_page):
    """模型指向隐藏元素时拒绝采信（可见性校验）。"""
    stub = StubProvider({"checkout.hidden": "#hiddenPane"})
    app = make_login_page(llm_provider=stub)
    app.open("v2")

    with pytest.raises(ElementHealingError):
        app.locator("checkout.hidden", timeout=300)

    rejected = [event for event in app.reporter.events if event.level == "llm_rejected"]
    assert rejected and rejected[-1].error == "元素不可见"
    assert app.resolver.cache.get("checkout.hidden") is None


def test_provider_exception_does_not_break_healing_flow(make_login_page):
    """provider 抛异常时该层静默跳过，最终仍按普通失败处理。"""

    class BoomProvider(LlmProvider):
        name = "boom"

        def suggest_selector(self, request: LlmRequest):
            raise RuntimeError("model unavailable")

    app = make_login_page(llm_provider=BoomProvider())
    app.open("v2")

    with pytest.raises(ElementHealingError):
        app.locator("checkout.submit", timeout=300)
    assert app.reporter.latest_for("checkout.submit").level == "failed"


def test_openai_provider_request_and_response_without_network(monkeypatch):
    """OpenAI 兼容适配器：请求地址、鉴权头、model 字段与响应解析均正确（离线）。"""
    captured = {}

    class FakeResponse:
        def __init__(self, body: str) -> None:
            self._body = body.encode("utf-8")

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(http_request, timeout=None):
        captured["url"] = http_request.full_url
        captured["headers"] = dict(http_request.headers)
        captured["body"] = json.loads(http_request.data.decode("utf-8"))
        content = '{"selector": "#checkoutBtn"}'
        return FakeResponse(json.dumps({"choices": [{"message": {"content": content}}]}))

    monkeypatch.setattr("core.llm.urlopen", fake_urlopen)

    provider = OpenAICompatibleProvider("https://llm.example.com/v1/", "sk-test", "gpt-4o-mini", timeout=5)
    selector = provider.suggest_selector(
        LlmRequest(key="checkout.submit", description="订单提交按钮", expected_text="提交订单", url="file://demo")
    )

    assert selector == "#checkoutBtn"
    assert captured["url"] == "https://llm.example.com/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-test"
    assert captured["body"]["model"] == "gpt-4o-mini"
    assert "checkout.submit" in captured["body"]["messages"][1]["content"]


def test_openai_provider_returns_none_on_http_error(monkeypatch):
    """网络异常时适配器返回 None（由上层跳过该层），不向上抛异常。"""

    def fake_urlopen(http_request, timeout=None):
        raise OSError("connection refused")

    monkeypatch.setattr("core.llm.urlopen", fake_urlopen)
    provider = OpenAICompatibleProvider("https://llm.example.com/v1", "sk-test", "gpt-4o-mini")

    assert provider.suggest_selector(LlmRequest(key="checkout.submit")) is None


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('{"selector": "#checkoutBtn"}', "#checkoutBtn"),
        ('```json\n{"selector": "xpath=//button[1]"}\n```', "xpath=//button[1]"),
        ("`css=#checkoutBtn`", "css=#checkoutBtn"),
        ("//button[@id='checkoutBtn']", "//button[@id='checkoutBtn']"),
        ('{"reason": "无法判断"}', None),
        ("", None),
    ],
)
def test_extract_selector_variants(content, expected):
    assert extract_selector(content) == expected


def test_normalize_selector_adds_prefix():
    assert normalize_selector("#checkoutBtn") == "css=#checkoutBtn"
    assert normalize_selector("xpath=//div[1]") == "xpath=//div[1]"
    assert normalize_selector("//div[1]") == "xpath=//div[1]"
