"""元素自愈核心：多策略回退 -> 缓存复用 -> 相似度兜底 -> 记录修复结果。"""
from __future__ import annotations

import difflib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from playwright.sync_api import Locator, Page

from .config import CACHE_FILE, LLM_MAX_ELEMENTS, PROBE_TIMEOUT, SIMILARITY_THRESHOLD, USE_CACHE
from .llm import LlmProvider, LlmRequest, build_provider, normalize_selector
from .locator import LocatorRepository, LocatorSpec
from .logger import get_logger
from .report import HealingEvent, HealingReporter

log = get_logger("ui.healing")

# 哨兵：表示「未显式指定 provider」，由环境变量自动决定
AUTO_PROVIDER = object()

# 扫描页面可见元素并为其生成唯一 CSS 选择器
SCAN_JS = r"""
(tag) => {
  const cssPathFor = (el) => {
    if (el.id) {
      const idSel = '#' + CSS.escape(el.id);
      if (document.querySelectorAll(idSel).length === 1) return idSel;
    }
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node.tagName.toLowerCase() !== 'html') {
      let part = node.tagName.toLowerCase();
      const name = node.getAttribute('name');
      if (name) {
        part += '[name="' + name.replace(/"/g, '\\"') + '"]';
      } else {
        const parent = node.parentElement;
        if (parent) {
          const twins = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
          if (twins.length > 1) part += ':nth-of-type(' + (twins.indexOf(node) + 1) + ')';
        }
      }
      parts.unshift(part);
      const sel = parts.join(' > ');
      try {
        if (document.querySelectorAll(sel).length === 1) return sel;
      } catch (e) { /* 选择器非法时继续向上拼接 */ }
      node = node.parentElement;
    }
    return parts.join(' > ');
  };

  const scope = (tag && tag !== '*')
    ? tag
    : 'input,button,a,textarea,select,label,[role],[data-testid],div[class],span[class]';

  const found = [];
  document.querySelectorAll(scope).forEach((el) => {
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    if (rect.width <= 0 || rect.height <= 0) return;
    if (style.visibility === 'hidden' || style.display === 'none' || style.opacity === '0') return;
    found.push({
      selector: cssPathFor(el),
      tag: el.tagName.toLowerCase(),
      id: el.id || '',
      name: el.getAttribute('name') || '',
      classes: el.getAttribute('class') || '',
      type: el.getAttribute('type') || '',
      placeholder: el.getAttribute('placeholder') || '',
      ariaLabel: el.getAttribute('aria-label') || '',
      text: (el.innerText || el.value || el.getAttribute('value') || el.getAttribute('title') || '')
        .trim().slice(0, 80),
      childCount: el.children.length
    });
  });
  return found;
}
"""

# 描述单个元素句柄，用于校验缓存选择器是否仍指向同类元素（css / xpath 通吃）
DESCRIBE_ELEMENT_JS = r"""
(el) => ({
  tag: el.tagName.toLowerCase(),
  id: el.id || '',
  name: el.getAttribute('name') || '',
  classes: el.getAttribute('class') || '',
  type: el.getAttribute('type') || '',
  placeholder: el.getAttribute('placeholder') || '',
  ariaLabel: el.getAttribute('aria-label') || '',
  text: (el.innerText || el.value || el.getAttribute('value') || el.getAttribute('title') || '')
    .trim().slice(0, 80),
  childCount: el.children.length
})
"""

# 各属性在相似度打分中的权重
FIELD_WEIGHTS = {
    "text": 1.0,
    "ariaLabel": 0.9,
    "placeholder": 0.85,
    "name": 0.75,
    "id": 0.7,
    "classes": 0.4,
    "type": 0.35,
}

_NORMALIZE_RE = re.compile(r"[^0-9a-zA-Z\u4e00-\u9fff]+")


def normalize(value: Any) -> str:
    return _NORMALIZE_RE.sub("", str(value or "")).lower()


def specificity_factor(candidate: Dict[str, Any]) -> float:
    """容器惩罚：子元素越多越可能是布局容器，避免把父容器误判为目标元素。"""
    try:
        child_count = int(candidate.get("childCount") or 0)
    except (TypeError, ValueError):
        child_count = 0
    return 1.0 / (1.0 + 0.15 * min(child_count, 10))


def score_candidate(candidate: Dict[str, Any], tokens: List[str]) -> float:
    """对候选元素与语义关键词做相似度打分，返回 0~1 的最终得分。"""
    normalized_tokens = [token for token in (normalize(item) for item in tokens) if token]
    best = 0.0
    for field_name, weight in FIELD_WEIGHTS.items():
        value = normalize(candidate.get(field_name, ""))
        if not value:
            continue
        for token in normalized_tokens:
            if token == value:
                similarity = 1.0
            elif len(token) >= 2 and len(value) >= 2 and (token in value or value in token):
                similarity = 0.92
            else:
                similarity = difflib.SequenceMatcher(None, token, value).ratio()
            best = max(best, similarity * weight)
    return round(best * specificity_factor(candidate), 4)


@dataclass
class HealingResult:
    spec_key: str
    level: str
    locator: Optional[Locator] = None
    strategy: str = ""
    selector: str = ""
    score: float = 0.0
    elapsed_ms: int = 0
    attempts: List[str] = field(default_factory=list)
    url: str = ""
    error: str = ""

    @property
    def healed(self) -> bool:
        return self.level in {"fallback", "similarity", "cache", "llm"}


class ElementHealingError(RuntimeError):
    """所有定位策略、缓存与相似度兜底均无法定位元素。"""


class HealingCache:
    """自愈结果缓存：相似度修复成功的元素选择器落盘，下次优先复用。"""

    def __init__(self, path: Path = CACHE_FILE) -> None:
        self.path = Path(path)
        self._data: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = raw
        except (json.JSONDecodeError, OSError):
            log.warning("自愈缓存文件损坏，已忽略: %s", self.path)
            self._data = {}

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:  # 缓存写失败不应影响用例执行
            log.warning("写入自愈缓存失败: %s", exc)

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        return self._data.get(key)

    def put(self, key: str, selector: str, score: float, strategy: str, candidate: Optional[Dict[str, Any]] = None) -> None:
        candidate = candidate or {}
        self._data[key] = {
            "selector": selector,
            "score": round(score, 4),
            "strategy": strategy,
            "tag": candidate.get("tag", ""),
            "childCount": candidate.get("childCount", 0),
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.save()

    def drop(self, key: str) -> None:
        if self._data.pop(key, None) is not None:
            self.save()

    def clear(self) -> None:
        self._data = {}
        if self.path.exists():
            self.path.unlink()
        else:
            self.save()


class SelfHealingResolver:
    """自愈定位解析器，按以下优先级逐层降级：

    主策略 -> 备选策略 -> 缓存 -> 相似度兜底 -> 大模型兜底（provider 未配置则自动跳过）
    """

    def __init__(
        self,
        page: Page,
        repository: LocatorRepository,
        reporter: Optional[HealingReporter] = None,
        cache_file: Optional[Path] = None,
        probe_timeout: int = PROBE_TIMEOUT,
        similarity_threshold: float = SIMILARITY_THRESHOLD,
        use_cache: bool = USE_CACHE,
        llm_provider: Any = AUTO_PROVIDER,
    ) -> None:
        self.page = page
        self.repository = repository
        self.reporter = reporter or HealingReporter()
        self.probe_timeout = probe_timeout
        self.similarity_threshold = similarity_threshold
        self.use_cache = use_cache
        self.cache = HealingCache(cache_file or CACHE_FILE)
        self.history: Dict[str, HealingResult] = {}
        # 未显式指定时按环境变量构建；显式传 None 表示禁用大模型层
        self.llm_provider: Optional[LlmProvider] = build_provider() if llm_provider is AUTO_PROVIDER else llm_provider

    # ------------------------------------------------------------------ 对外接口
    def resolve(self, key: str, timeout: Optional[int] = None) -> Locator:
        return self.resolve_spec(self.repository.get(key), timeout)

    def try_resolve(self, key: str, timeout: Optional[int] = None) -> Optional[Locator]:
        try:
            return self.resolve(key, timeout)
        except ElementHealingError:
            return None

    def register(self, spec: LocatorSpec) -> None:
        self.repository.register(spec)

    def clear_cache(self) -> None:
        self.cache.clear()

    # ------------------------------------------------------------------ 解析流程
    def resolve_spec(self, spec: LocatorSpec, timeout: Optional[int] = None) -> Locator:
        started = time.perf_counter()
        probe_timeout = timeout or self.probe_timeout
        attempts: List[str] = []

        # 1) 主策略 + 备选策略
        for index, strategy in enumerate(spec.strategies):
            locator = self._probe(strategy.build(self.page), probe_timeout)
            label = strategy.label
            if locator is not None:
                level = "primary" if index == 0 else "fallback"
                return self._success(spec, locator, level, label, "", 0.0, started, attempts)
            attempts.append(label)
            log.debug("[%s] 策略失败: %s", spec.key, label)

        # 2) 缓存复用（此前相似度修复成功过的选择器）
        if self.use_cache:
            cached = self.cache.get(spec.key)
            if cached and cached.get("selector"):
                selector = cached["selector"]
                locator = self._probe(self.page.locator(selector), min(probe_timeout, 800))
                if locator is not None and self._cache_still_valid(spec, cached):
                    return self._success(
                        spec, locator, "cache", str(cached.get("strategy", "cache")), selector,
                        float(cached.get("score", 0.0)), started, attempts,
                    )
                log.info("[%s] 缓存选择器已失效，移除缓存: %s", spec.key, selector)
                self.cache.drop(spec.key)

        # 3) 相似度兜底
        matched = self._similarity_search(spec)
        if matched is not None:
            selector, score, candidate = matched
            locator = self._probe(self.page.locator(selector), min(probe_timeout, 800))
            if locator is not None:
                if self.use_cache:
                    self.cache.put(spec.key, selector, score, f"similarity:{candidate.get('tag', '*')}", candidate)
                return self._success(spec, locator, "similarity", "similarity", selector, score, started, attempts)

        # 4) 大模型兜底：仅在前四层全部失败且 provider 可用时触发，返回的选择器必须通过 DOM 校验
        llm_hit = self._llm_search(spec, attempts, probe_timeout)
        if llm_hit is not None:
            locator, selector, described = llm_hit
            provider_name = getattr(self.llm_provider, "name", "llm")
            if self.use_cache:
                # 采信后写入缓存，下次走快路径，无需再次调用模型
                self.cache.put(spec.key, selector, 1.0, f"llm:{provider_name}", described)
            return self._success(spec, locator, "llm", f"llm:{provider_name}", selector, 1.0, started, attempts)

        # 5) 全部失败
        elapsed = int((time.perf_counter() - started) * 1000)
        error = "所有定位策略、缓存、相似度与大模型兜底均未命中"
        result = HealingResult(
            spec_key=spec.key, level="failed", elapsed_ms=elapsed, attempts=attempts,
            url=self.page.url, error=error,
        )
        self.history[spec.key] = result
        self.reporter.record(
            HealingEvent(
                key=spec.key, description=spec.description, level="failed", elapsed_ms=elapsed,
                url=self.page.url, error=error, attempts=attempts,
            )
        )
        log.error("[%s] 元素自愈失败，已尝试: %s", spec.key, attempts or "无可用策略")
        raise ElementHealingError(
            f"元素 {spec.key!r}({spec.description}) 定位失败，主策略/备选策略/缓存/相似度/大模型兜底均未命中，"
            f"已尝试策略: {attempts or '无'}"
        )

    # ------------------------------------------------------------------ 内部工具
    def _probe(self, locator: Locator, timeout: int) -> Optional[Locator]:
        """在 timeout 内轮询定位结果，返回第一个可见元素。

        同一策略命中多个元素时（例如 button 角色同时匹配到隐藏的旧按钮），
        逐个检查可见性并取第一个可见者，避免把隐藏元素当成命中。
        """
        deadline = time.monotonic() + max(0.1, int(timeout) / 1000)
        while True:
            try:
                count = locator.count()
            except Exception:
                return None
            for index in range(min(count, 10)):
                candidate = locator.nth(index)
                try:
                    if candidate.is_visible():
                        return candidate
                except Exception:
                    continue
            if time.monotonic() >= deadline:
                return None
            self.page.wait_for_timeout(50)

    def _describe(self, selector: str) -> Optional[Dict[str, Any]]:
        """返回选择器对应元素（必须唯一）的属性指纹，用于缓存校验与大模型采信记录。"""
        try:
            locator = self.page.locator(selector)
            if locator.count() != 1:
                return None
            return locator.evaluate(DESCRIBE_ELEMENT_JS)
        except Exception:
            return None

    def _cache_still_valid(self, spec: LocatorSpec, cached: Dict[str, Any]) -> bool:
        """校验缓存选择器仍指向同一类元素（标签、子元素数量、语义得分均未漂移）。"""
        described = self._describe(str(cached.get("selector", "")))
        if not described:
            return False
        if cached.get("tag") and str(cached["tag"]) != str(described.get("tag")):
            return False
        try:
            if int(cached.get("childCount", -1)) != int(described.get("childCount", -2)):
                return False
        except (TypeError, ValueError):
            return False
        # 大模型修复结果本就无法通过相似度阈值（否则不会走到模型），结构指纹一致即可复用
        if str(cached.get("strategy", "")).startswith("llm:"):
            return True
        tokens = spec.target_tokens()
        return score_candidate(described, tokens) >= self.similarity_threshold

    def _similarity_search(self, spec: LocatorSpec) -> Optional[Tuple[str, float, Dict[str, Any]]]:
        """相似度兜底：当所有配置策略与缓存都失效时，扫描全页元素并按语义关键词打分，
        返回得分最高且超过阈值的候选 (selector, score, candidate)，否则返回 None。"""
        # 1) 汇总该元素的语义关键词（expected_text + description + hints + 策略值）
        tokens = spec.target_tokens()
        # 没有任何语义关键词时无法打分，直接放弃相似度兜底
        if not tokens:
            return None
        # 2) 注入 SCAN_JS 扫描页面上所有可见元素，按 spec.tag 限定扫描范围（缺省为 "*"）
        #    返回每个候选的唯一 CSS 选择器及属性指纹（tag/id/name/text/classes 等）
        try:
            candidates = self.page.evaluate(SCAN_JS, spec.tag or "*")
        except Exception as exc:
            log.debug("[%s] 相似度扫描失败: %s", spec.key, exc)
            return None

        # 3) 遍历候选，逐个与语义关键词打分，保留得分最高者
        best: Optional[Tuple[str, float, Dict[str, Any]]] = None
        for candidate in candidates or []:
            selector = candidate.get("selector") or ""
            # 扫描结果可能存在无选择器的脏数据，跳过
            if not selector:
                continue
            score = score_candidate(candidate, tokens)
            # 取最高分候选（严格大于，先出现的同分会被保留）
            if best is None or score > best[1]:
                best = (selector, score, candidate)
        # 4) 最高分超过阈值才认为命中，返回给调用方去 probe 验证可见性
        if best is not None and best[1] >= self.similarity_threshold:
            return best
        # 5) 最高分仍低于阈值，记录调试日志后返回 None，交由上层判定为自愈失败
        if best is not None:
            log.debug("[%s] 相似度最高分 %.2f 低于阈值 %.2f", spec.key, best[1], self.similarity_threshold)
        return None

    # ------------------------------------------------------------------ 大模型兜底
    def _llm_search(
        self, spec: LocatorSpec, attempts: List[str], probe_timeout: int
    ) -> Optional[Tuple[Locator, str, Dict[str, Any]]]:
        """最后一层兜底：让 provider 给出候选选择器，DOM 校验通过才采信。"""
        provider = self.llm_provider
        if provider is None or not getattr(provider, "available", False):
            return None

        request = LlmRequest(
            key=spec.key,
            description=spec.description,
            expected_text=spec.expected_text,
            hints=list(spec.hints),
            failed_strategies=list(attempts),
            url=self.page.url,
            elements=self._element_snapshot(),
        )
        try:
            raw = provider.suggest_selector(request)
        except Exception as exc:  # provider 异常不应影响用例执行
            log.warning("[%s] 大模型 provider 调用异常，跳过该层: %s", spec.key, exc)
            return None
        if not raw:
            log.info("[%s] 大模型未返回可用选择器", spec.key)
            return None

        selector = normalize_selector(raw)
        locator, reason = self._validate_llm_selector(selector, probe_timeout)
        if locator is None:
            log.warning("[%s] 大模型选择器未通过 DOM 校验（%s）: %s", spec.key, reason, raw)
            self.reporter.record(
                HealingEvent(
                    key=spec.key, description=spec.description, level="llm_rejected",
                    strategy=f"llm:{getattr(provider, 'name', 'llm')}", selector=selector,
                    url=self.page.url, error=reason, attempts=list(attempts),
                )
            )
            return None

        described = self._describe(selector) or {}
        log.warning(
            "[SELF-HEAL] %s 已自愈(llm): %s | provider=%s", spec.key, selector, getattr(provider, "name", "llm")
        )
        return locator, selector, described

    def _validate_llm_selector(self, selector: str, probe_timeout: int) -> Tuple[Optional[Locator], str]:
        """校验模型给出的选择器：语法合法、唯一命中、可见、可交互。"""
        if not selector:
            return None, "模型未返回选择器"
        if selector in {"css=html", "css=body", "css=:root", "html", "body"}:
            return None, "选择器指向页面根节点"
        try:
            locator = self.page.locator(selector)
            count = locator.count()
        except Exception as exc:
            return None, f"选择器语法非法: {exc}"
        if count == 0:
            return None, "选择器未命中任何元素"
        if count > 1:
            return None, f"选择器命中 {count} 个元素，不唯一"
        try:
            locator.first.wait_for(state="visible", timeout=max(200, int(probe_timeout // 2)))
        except Exception:
            return None, "元素不可见"
        try:
            interactable = locator.first.evaluate(
                "el => { const s = getComputedStyle(el);"
                " return !el.disabled && !el.readOnly && s.pointerEvents !== 'none'"
                " && s.visibility !== 'hidden'; }"
            )
        except Exception as exc:
            return None, f"无法校验元素可交互性: {exc}"
        if not interactable:
            return None, "元素不可交互（禁用 / 只读 / pointer-events:none）"
        return locator.first, ""

    def _element_snapshot(self) -> List[str]:
        """采集页面可见元素快照，作为大模型定位上下文。"""
        try:
            candidates = self.page.evaluate(SCAN_JS, "*")
        except Exception as exc:
            log.debug("页面元素快照采集失败: %s", exc)
            return []
        lines: List[str] = []
        for item in candidates or []:
            attrs = [f"<{item.get('tag', '*')}"]
            for attr in ("id", "name", "type", "placeholder", "ariaLabel", "classes"):
                value = str(item.get(attr) or "").strip()
                if value:
                    attrs.append(f'{attr}="{value}"')
            text = str(item.get("text") or "").strip().replace("\n", " ")
            attrs.append(">")
            if text:
                attrs.append(text)
            lines.append(" ".join(attrs))
            if len(lines) >= LLM_MAX_ELEMENTS:
                break
        return lines

    def _success(
        self,
        spec: LocatorSpec,
        locator: Locator,
        level: str,
        strategy: str,
        selector: str,
        score: float,
        started: float,
        attempts: List[str],
    ) -> Locator:
        elapsed = int((time.perf_counter() - started) * 1000)
        hit_selector = selector or strategy
        result = HealingResult(
            spec_key=spec.key, level=level, locator=locator, strategy=strategy, selector=hit_selector,
            score=score, elapsed_ms=elapsed, attempts=list(attempts), url=self.page.url,
        )
        self.history[spec.key] = result
        self.reporter.record(
            HealingEvent(
                key=spec.key, description=spec.description, level=level, strategy=strategy,
                selector=hit_selector, score=score, elapsed_ms=elapsed, url=self.page.url,
                attempts=list(attempts),
            )
        )
        if level != "primary":
            log.warning(
                "[SELF-HEAL] %s 已自愈(%s): %s | strategy=%s score=%.2f 耗时=%dms",
                spec.key, level, selector or strategy, strategy, score, elapsed,
            )
        else:
            log.debug("[%s] 主策略命中: %s", spec.key, strategy)
        return locator

    def last_result(self, key: str) -> Optional[HealingResult]:
        return self.history.get(key)
