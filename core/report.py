"""自愈结果的收集与持久化。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import REPORT_DIR

LEVEL_LABELS = {
    "primary": "主策略命中",
    "fallback": "备选策略自愈",
    "similarity": "相似度自愈",
    "cache": "缓存复用",
    "llm": "大模型自愈",
    "llm_rejected": "大模型输出被拒",
    "failed": "修复失败",
}


@dataclass
class HealingEvent:
    key: str
    description: str = ""
    level: str = ""
    strategy: str = ""
    selector: str = ""
    score: float = 0.0
    elapsed_ms: int = 0
    url: str = ""
    error: str = ""
    attempts: List[str] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @property
    def level_label(self) -> str:
        return LEVEL_LABELS.get(self.level, self.level)

    @property
    def healed(self) -> bool:
        return self.level in {"fallback", "similarity", "cache", "llm"}


class HealingReporter:
    """内存聚合 + JSON 落盘，记录每一次自愈（含失败）。"""

    def __init__(self, report_dir: Path = REPORT_DIR) -> None:
        self.report_dir = Path(report_dir)
        self.events: List[HealingEvent] = []

    def record(self, event: HealingEvent) -> HealingEvent:
        self.events.append(event)
        return event

    def stats(self) -> Dict[str, int]:
        stats = {
            "total": len(self.events),
            "primary": 0,
            "fallback": 0,
            "similarity": 0,
            "cache": 0,
            "llm": 0,
            "llm_rejected": 0,
            "healed": 0,
            "failed": 0,
        }
        for event in self.events:
            stats[event.level] = stats.get(event.level, 0) + 1
        stats["healed"] = stats["fallback"] + stats["similarity"] + stats["cache"] + stats["llm"]
        return stats

    def summary_lines(self, only_healed: bool = False) -> List[str]:
        lines = [
            f"元素定位次数: {len(self.events)}，其中自愈修复 {self.stats()['healed']} 次，失败 {self.stats()['failed']} 次"
        ]
        for event in self.events:
            if only_healed and not event.healed:
                continue
            detail = event.selector or event.error
            lines.append(
                f"  [{event.level_label}] {event.key} -> {detail}"
                f"  (strategy={event.strategy or '-':<28} score={event.score:.2f}, {event.elapsed_ms}ms)"
            )
        return lines

    def write(self, filename: str = "healing_report.json") -> Path:
        self.report_dir.mkdir(parents=True, exist_ok=True)
        path = self.report_dir / filename
        payload: Dict[str, Any] = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "stats": self.stats(),
            "events": [asdict(event) for event in self.events],
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def reset(self) -> None:
        self.events.clear()

    def latest_for(self, key: str) -> Optional[HealingEvent]:
        for event in reversed(self.events):
            if event.key == key:
                return event
        return None
