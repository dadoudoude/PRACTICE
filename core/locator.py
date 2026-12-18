"""定位器模型：一条元素由「主策略 + 多条备选策略」共同描述，支持 YAML 仓库加载。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import yaml
from playwright.sync_api import Locator, Page

SUPPORTED_BY = {"css", "xpath", "testid", "role", "text", "placeholder", "label", "alt", "title"}


@dataclass(frozen=True)
class Strategy:
    """单条定位策略，by 决定使用 Playwright 的哪一种定位方式。"""

    by: str
    value: str
    name: str = ""

    @classmethod
    def from_raw(cls, raw: Any) -> "Strategy":
        if isinstance(raw, str):
            by, _, value = raw.partition("=")
            return cls(by=by.strip(), value=value.strip())
        by = str(raw.get("by", "")).strip()
        value = str(raw.get("value", "")).strip()
        if by not in SUPPORTED_BY:
            raise ValueError(f"不支持的定位方式: {by!r}，可选值 {sorted(SUPPORTED_BY)}")
        if not value:
            raise ValueError(f"定位方式 {by!r} 缺少 value")
        return cls(by=by, value=value, name=str(raw.get("name", "") or "").strip())

    @property
    def label(self) -> str:
        return f"{self.by}={self.value}" + (f" (name={self.name})" if self.name else "")

    def build(self, page: Page) -> Locator:
        by = self.by
        if by == "css":
            return page.locator(self.value)
        if by == "xpath":
            expr = self.value if self.value.startswith(("xpath=", "//", "(")) else f"xpath={self.value}"
            return page.locator(expr)
        if by == "testid":
            return page.get_by_test_id(self.value)
        if by == "role":
            return page.get_by_role(self.value, name=self.name or None)  # type: ignore[arg-type]
        if by == "text":
            return page.get_by_text(self.value)
        if by == "placeholder":
            return page.get_by_placeholder(self.value)
        if by == "label":
            return page.get_by_label(self.value)
        if by == "alt":
            return page.get_by_alt_text(self.value)
        if by == "title":
            return page.get_by_title(self.value)
        raise ValueError(f"不支持的定位方式: {by!r}")


@dataclass
class LocatorSpec:
    """元素定义。strategies 顺序即优先级，第一条为主策略。"""

    key: str
    description: str = ""
    strategies: List[Strategy] = field(default_factory=list)
    # 相似度自愈时用于比对的期望文本
    expected_text: str = ""
    # 相似度自愈时扫描的元素范围，如 input / button / div
    tag: str = "*"
    # 额外语义提示词，参与相似度打分
    hints: List[str] = field(default_factory=list)
    source: str = ""

    @classmethod
    def from_dict(cls, key: str, raw: Dict[str, Any], source: str = "") -> "LocatorSpec":
        strategies = [Strategy.from_raw(item) for item in (raw.get("strategies") or [])]
        hints = raw.get("hints") or []
        if isinstance(hints, str):
            hints = [hints]
        return cls(
            key=key,
            description=str(raw.get("description", "") or ""),
            strategies=strategies,
            expected_text=str(raw.get("expected_text", "") or ""),
            tag=str(raw.get("tag", "*") or "*"),
            hints=[str(hint) for hint in hints],
            source=source,
        )

    def target_tokens(self) -> List[str]:
        """汇总用于相似度打分的语义关键词。"""
        tokens: List[str] = [self.expected_text, self.description, *self.hints]
        for strategy in self.strategies:
            if strategy.by in {"css", "xpath"}:
                # 只有 #id / .class 这种简单选择器才提取语义
                if strategy.value[:1] in {"#", "."}:
                    tokens.append(strategy.value[1:].split()[0].split(">")[0])
                continue
            tokens.append(strategy.value)
            if strategy.name:
                tokens.append(strategy.name)
        deduped: Dict[str, None] = {}
        for token in tokens:
            token = (token or "").strip()
            if token:
                deduped[token] = None
        return list(deduped)


class LocatorRepository:
    """定位器仓库：从 YAML 目录加载，也支持运行时注册代码内定义的元素。"""

    def __init__(self, directory: Optional[Path] = None) -> None:
        self._specs: Dict[str, LocatorSpec] = {}
        if directory is not None:
            self.load_directory(directory)

    def load_directory(self, directory: Path) -> "LocatorRepository":
        for path in sorted(Path(directory).glob("*.y*ml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if not isinstance(data, dict):
                raise ValueError(f"定位器文件格式错误（应为 key: value 映射）: {path}")
            for key, raw in data.items():
                self._specs[key] = LocatorSpec.from_dict(key, raw or {}, source=path.name)
        return self

    def register(self, spec: LocatorSpec) -> "LocatorRepository":
        self._specs[spec.key] = spec
        return self

    def get(self, key: str) -> LocatorSpec:
        try:
            return self._specs[key]
        except KeyError:
            raise KeyError(f"未找到元素定义 {key!r}，已注册: {sorted(self._specs)}") from None

    def keys(self) -> Iterable[str]:
        return self._specs.keys()

    def __contains__(self, key: str) -> bool:
        return key in self._specs
