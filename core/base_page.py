"""页面基类：所有元素操作都经过自愈解析器，业务页面只关心元素 key。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from playwright.sync_api import Locator, Page

from .config import ACTION_TIMEOUT, CACHE_FILE, LOCATOR_DIR, PROBE_TIMEOUT, SIMILARITY_THRESHOLD, USE_CACHE
from .healing import AUTO_PROVIDER, SelfHealingResolver
from .locator import LocatorRepository
from .report import HealingReporter


class BasePage:
    def __init__(
        self,
        page: Page,
        repository: Optional[LocatorRepository] = None,
        reporter: Optional[HealingReporter] = None,
        cache_file: Optional[Path] = None,
        timeout: int = ACTION_TIMEOUT,
        llm_provider: Any = AUTO_PROVIDER,
    ) -> None:
        self.page = page
        self.repository = repository or LocatorRepository(LOCATOR_DIR)
        self.reporter = reporter or HealingReporter()
        self.timeout = timeout
        self.resolver = SelfHealingResolver(
            page=page,
            repository=self.repository,
            reporter=self.reporter,
            cache_file=cache_file or CACHE_FILE,
            probe_timeout=PROBE_TIMEOUT,
            similarity_threshold=SIMILARITY_THRESHOLD,
            use_cache=USE_CACHE,
            llm_provider=llm_provider,
        )

    # ------------------------------------------------------------------ 基础能力
    def goto(self, url: str, wait_until: str = "domcontentloaded") -> None:
        self.page.goto(url, wait_until=wait_until)

    def locator(self, key: str, timeout: Optional[int] = None) -> Locator:
        """返回经过自愈解析后的元素，可直接链式调用 Playwright 方法。"""
        return self.resolver.resolve(key, timeout=timeout)

    def click(self, key: str, timeout: Optional[int] = None) -> None:
        self.locator(key, timeout).click(timeout=timeout or self.timeout)

    def fill(self, key: str, text: str, timeout: Optional[int] = None) -> None:
        self.locator(key, timeout).fill(text, timeout=timeout or self.timeout)

    def press(self, key: str, key_name: str = "Enter", timeout: Optional[int] = None) -> None:
        self.locator(key, timeout).press(key_name, timeout=timeout or self.timeout)

    def text_of(self, key: str, timeout: Optional[int] = None) -> str:
        return (self.locator(key, timeout).inner_text(timeout=timeout or self.timeout) or "").strip()

    def wait_visible(self, key: str, timeout: Optional[int] = None) -> bool:
        """等待元素可见；定位失败返回 False（失败也会被记录）。"""
        return self.resolver.try_resolve(key, timeout=timeout) is not None

    def exists(self, key: str, timeout: Optional[int] = None) -> bool:
        return self.wait_visible(key, timeout)

    def is_visible(self, key: str, timeout: Optional[int] = None) -> bool:
        return self.wait_visible(key, timeout)

    def screenshot(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=True)
        return path
