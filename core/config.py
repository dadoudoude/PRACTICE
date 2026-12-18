"""全局配置，全部支持通过环境变量覆盖。"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 定位器仓库、报告、演示站点目录
LOCATOR_DIR = ROOT / "locators"
REPORT_DIR = ROOT / "reports"
DEMO_SITE_DIR = ROOT / "demo_site"
CACHE_FILE = ROOT / ".healing_cache" / "locators.json"

# 可覆盖的绝对路径配置
LOCATOR_DIR = Path(os.getenv("UI_LOCATOR_DIR", LOCATOR_DIR))
REPORT_DIR = Path(os.getenv("UI_REPORT_DIR", REPORT_DIR))
CACHE_FILE = Path(os.getenv("UI_CACHE_FILE", CACHE_FILE))

# 单条定位策略探测的超时时间（毫秒），失败后立刻换下一条
PROBE_TIMEOUT = int(os.getenv("UI_PROBE_TIMEOUT", "600"))
# 元素操作的默认超时时间（毫秒）
ACTION_TIMEOUT = int(os.getenv("UI_ACTION_TIMEOUT", "8000"))
# 相似度自愈的命中阈值
SIMILARITY_THRESHOLD = float(os.getenv("UI_SIMILARITY_THRESHOLD", "0.55"))
# 是否启用自愈结果缓存（相似度修复成功后落盘，下次优先复用）
USE_CACHE = os.getenv("UI_USE_CACHE", "1") != "0"
# 是否 headless 运行
HEADLESS = os.getenv("UI_HEADLESS", "1") != "0"
# 慢动作调试（毫秒）
SLOW_MO = int(os.getenv("UI_SLOW_MO", "0"))

# ---------------------------- 邮件报告（SMTP） ----------------------------
# 是否在测试/演示结束后自动发送自愈报告邮件，设 UI_MAIL_ENABLED=0 可关闭
MAIL_ENABLED = os.getenv("UI_MAIL_ENABLED", "1") != "0"
SMTP_HOST = os.getenv("UI_SMTP_HOST", "smtp.qq.com")
SMTP_PORT = int(os.getenv("UI_SMTP_PORT", "465"))
# QQ 邮箱走 465 SSL；若改用 587 请设 UI_SMTP_USE_SSL=0 走 STARTTLS
SMTP_USE_SSL = os.getenv("UI_SMTP_USE_SSL", "1") != "0"
# SMTP 账号/授权码/收件人为敏感信息，必须通过环境变量注入，切勿硬编码到源码
SMTP_USER = os.getenv("UI_SMTP_USER", "")
# QQ 邮箱的 SMTP 口令是「授权码」而非登录密码
SMTP_PASSWORD = os.getenv("UI_SMTP_PASSWORD", "")
MAIL_FROM = os.getenv("UI_MAIL_FROM", SMTP_USER)
# 收件人，多个用逗号分隔；未配置时不发送邮件
MAIL_TO = [addr.strip() for addr in os.getenv("UI_MAIL_TO", "").split(",") if addr.strip()]

# ---------------------------- 大模型兜底（最后一层） ----------------------------
# provider: auto（配齐 base_url/api_key/model 才启用 OpenAI 兼容实现）/ openai / stub / none
LLM_PROVIDER = os.getenv("UI_LLM_PROVIDER", "auto").strip().lower()
LLM_BASE_URL = os.getenv("UI_LLM_BASE_URL", "").strip()
LLM_API_KEY = os.getenv("UI_LLM_API_KEY", "").strip()
LLM_MODEL = os.getenv("UI_LLM_MODEL", "").strip()
LLM_TIMEOUT = float(os.getenv("UI_LLM_TIMEOUT", "20"))
# 发送给模型的页面元素快照上限，避免 prompt 过长
LLM_MAX_ELEMENTS = int(os.getenv("UI_LLM_MAX_ELEMENTS", "80"))

