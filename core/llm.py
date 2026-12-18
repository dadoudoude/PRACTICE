"""大模型兜底 provider：可插拔，默认按环境变量启用 OpenAI 兼容实现。

- OpenAICompatibleProvider：调用 {base_url}/chat/completions，凭据全部来自环境变量
- StubProvider：离线 stub，用预置映射模拟模型返回，保证无网络也能跑通用例

约定：provider 只负责「给出候选选择器」，不做任何 DOM 可信性判断；
选择器的唯一性、可见性、可交互性由 SelfHealingResolver 统一校验后才采信。
"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional
from urllib import error as urllib_error
from urllib.request import Request, urlopen

from .config import (
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MAX_ELEMENTS,
    LLM_MODEL,
    LLM_PROVIDER,
    LLM_TIMEOUT,
)
from .logger import get_logger

log = get_logger("ui.llm")

SYSTEM_PROMPT = (
    "你是 Web UI 自动化测试的元素定位助手。根据页面元素快照，选出唯一匹配目标元素的 CSS 选择器。"
    '只输出 JSON，格式为 {"selector": "..."}，不要输出解释。'
    "优先使用 id、name、data-* 属性；确实无法用 CSS 表达时才使用 XPath，并以 xpath= 开头。"
)


@dataclass
class LlmRequest:
    """发给模型的元素定位请求。"""

    key: str
    description: str = ""
    expected_text: str = ""
    hints: List[str] = field(default_factory=list)
    failed_strategies: List[str] = field(default_factory=list)
    url: str = ""
    elements: List[str] = field(default_factory=list)

    def to_prompt(self) -> str:
        elements = "\n".join(self.elements) or "（未采集到可见元素）"
        failed = "、".join(self.failed_strategies) or "无"
        return (
            f"页面地址: {self.url}\n"
            f"元素标识: {self.key}\n"
            f"元素用途: {self.description or '未知'}\n"
            f"期望文本: {self.expected_text or '无'}\n"
            f"语义提示: {', '.join(self.hints) or '无'}\n"
            f"已失败的定位策略: {failed}\n"
            "页面当前可见元素（按 DOM 顺序）:\n"
            f"{elements}\n"
            "请从以上元素中选出唯一匹配目标元素的选择器。"
        )


class LlmProvider(ABC):
    """provider 抽象：返回候选选择器字符串，无法给出时返回 None。"""

    name = "base"

    @property
    def available(self) -> bool:
        return True

    @abstractmethod
    def suggest_selector(self, request: LlmRequest) -> Optional[str]:
        ...


class StubProvider(LlmProvider):
    """离线 stub：按元素 key 返回预置选择器，模拟模型输出。"""

    name = "stub"

    def __init__(self, responses: Optional[Dict[str, str]] = None, default: Optional[str] = None) -> None:
        self.responses = dict(responses or {})
        self.default = default
        self.calls: List[LlmRequest] = []

    def suggest_selector(self, request: LlmRequest) -> Optional[str]:
        self.calls.append(request)
        return self.responses.get(request.key, self.default)


class OpenAICompatibleProvider(LlmProvider):
    """OpenAI 兼容 /chat/completions 适配器（OpenAI、DeepSeek、通义、vLLM、Ollama 等均可）。"""

    name = "openai"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = LLM_TIMEOUT,
        temperature: float = 0.0,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or ""
        self.timeout = timeout
        self.temperature = temperature

    @classmethod
    def from_env(cls) -> Optional["OpenAICompatibleProvider"]:
        if not (LLM_BASE_URL and LLM_API_KEY and LLM_MODEL):
            return None
        return cls(LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, LLM_TIMEOUT)

    @property
    def available(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    def suggest_selector(self, request: LlmRequest) -> Optional[str]:
        if not self.available:
            return None
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": request.to_prompt()},
            ],
        }
        content = self._post(payload)
        if not content:
            return None
        selector = extract_selector(content)
        log.info("大模型返回选择器: %s", selector)
        return selector

    def _post(self, payload: Dict[str, Any]) -> Optional[str]:
        endpoint = f"{self.base_url}/chat/completions"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        http_request = Request(
            endpoint,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urlopen(http_request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except (urllib_error.URLError, urllib_error.HTTPError, TimeoutError, OSError) as exc:
            log.warning("调用大模型失败（该层将跳过）: %s", exc)
            return None
        try:
            data = json.loads(raw)
            return str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            log.warning("大模型返回结构异常: %s", raw[:200])
            return None


def build_provider(provider_name: Optional[str] = None) -> Optional[LlmProvider]:
    """按环境变量构建 provider；未配置时返回 None，大模型兜底层自动跳过。"""
    name = (provider_name or LLM_PROVIDER or "auto").strip().lower()
    if name in {"none", "off", "disabled"}:
        return None
    if name == "stub":
        return StubProvider()
    if name in {"openai", "auto", "openai-compatible"}:
        provider = OpenAICompatibleProvider.from_env()
        if provider is None and name != "auto":
            log.warning("大模型 provider=%s 未配置 UI_LLM_BASE_URL / UI_LLM_API_KEY / UI_LLM_MODEL，已跳过", name)
        return provider
    log.warning("未知的大模型 provider: %s，已跳过", name)
    return None


def normalize_selector(raw: str) -> str:
    """统一选择器前缀，便于 Playwright 直接使用。"""
    value = (raw or "").strip().strip("`").strip()
    if value.lower().startswith(("css=", "xpath=")):
        return value
    if value.startswith(("//", "(//")):
        return f"xpath={value}"
    return f"css={value}"


def extract_selector(content: str) -> Optional[str]:
    """从模型输出中提取选择器：兼容 JSON、代码块、纯文本三种形式。"""
    if not content:
        return None
    text = content.strip()

    payload = _try_json(text)
    if payload:
        for key in ("selector", "css", "xpath", "value"):
            value = str(payload.get(key) or "").strip()
            if value:
                return value

    block = re.search(r"```(?:json|css|xpath)?\s*(.+?)```", text, re.S)
    if block:
        inner = block.group(1).strip()
        payload = _try_json(inner)
        if payload:
            for key in ("selector", "css", "xpath", "value"):
                value = str(payload.get(key) or "").strip()
                if value:
                    return value
        text = inner

    for line in text.splitlines():
        candidate = line.strip().strip("`\"',;，。")
        if candidate and _looks_like_selector(candidate):
            return candidate
    return None


def _try_json(text: str) -> Optional[Dict[str, Any]]:
    candidates: Iterable[str] = (text,)
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        candidates = (text, match.group(0))
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict):
            return data
    return None


def _looks_like_selector(value: str) -> bool:
    if not value or len(value) > 300:
        return False
    if value.startswith(("http://", "https://", "{")):
        return False
    pattern = r"^(?:css=|xpath=\(?//|//|\(?//|[#.\[]|[A-Za-z][\w-]*(?:[\[.#>:\s]))"
    return bool(re.match(pattern, value))
