"""自愈框架对外出口。"""
from .base_page import BasePage
from .config import CACHE_FILE, HEADLESS, LOCATOR_DIR, PROBE_TIMEOUT, REPORT_DIR, SIMILARITY_THRESHOLD
from .healing import AUTO_PROVIDER, ElementHealingError, HealingResult, SelfHealingResolver, score_candidate
from .llm import LlmProvider, LlmRequest, OpenAICompatibleProvider, StubProvider, build_provider, extract_selector
from .locator import LocatorRepository, LocatorSpec, Strategy
from .report import HealingEvent, HealingReporter

__all__ = [
    "AUTO_PROVIDER",
    "BasePage",
    "CACHE_FILE",
    "ElementHealingError",
    "HEADLESS",
    "HealingEvent",
    "HealingReporter",
    "HealingResult",
    "LLM",
    "LOCATOR_DIR",
    "LlmProvider",
    "LlmRequest",
    "LocatorRepository",
    "LocatorSpec",
    "OpenAICompatibleProvider",
    "PROBE_TIMEOUT",
    "REPORT_DIR",
    "SIMILARITY_THRESHOLD",
    "SelfHealingResolver",
    "Strategy",
    "StubProvider",
    "build_provider",
    "extract_selector",
    "score_candidate",
]
