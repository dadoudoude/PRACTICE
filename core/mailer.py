"""SMTP 邮件报告：把自愈结果渲染成 HTML 邮件并发送。

设计原则：
- 不影响主流程：发送失败只记录日志、返回 False，绝不向上抛异常打断测试。
- 纯文本 + HTML 双正文，兼顾纯文本客户端与主流邮箱渲染。
- 所有配置来自 core.config，均可通过环境变量覆盖。
"""
from __future__ import annotations

import smtplib
from datetime import datetime
from email.header import Header
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import List, Optional

from .config import MAIL_ENABLED, MAIL_FROM, MAIL_TO, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_USE_SSL, SMTP_USER
from .logger import get_logger
from .report import HealingReporter, LEVEL_LABELS

log = get_logger("ui.mailer")

# 各层级在邮件里用的徽标颜色
LEVEL_COLORS = {
    "primary": "#6b7280",   # 灰：无需修复
    "fallback": "#2563eb",  # 蓝：备选自愈
    "similarity": "#7c3aed",  # 紫：相似度自愈
    "cache": "#0d9488",     # 青：缓存复用
    "llm": "#ea580c",       # 橙：大模型自愈
    "llm_rejected": "#dc2626",  # 红：模型输出被拒
    "failed": "#dc2626",    # 红：失败
}


def _esc(text: object) -> str:
    """HTML 转义，避免事件文本里的 < > & 破坏邮件结构。"""
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_html(reporter: HealingReporter) -> str:
    """把自愈事件渲染成一封独立的 HTML 报告邮件正文。"""
    stats = reporter.stats()
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 顶部统计卡片
    stat_cards = "".join(
        f"""
        <div style="flex:1;min-width:90px;background:#f8fafc;border:1px solid #e5e7eb;
                    border-radius:8px;padding:12px;text-align:center;">
          <div style="font-size:24px;font-weight:700;color:#111827;">{_esc(stats.get(k, 0))}</div>
          <div style="font-size:12px;color:#6b7280;margin-top:4px;">{_esc(label)}</div>
        </div>"""
        for k, label in [
            ("total", "定位总次数"),
            ("healed", "自愈修复"),
            ("failed", "修复失败"),
            ("primary", "主策略命中"),
        ]
    )

    # 事件明细表
    if reporter.events:
        rows = []
        for idx, event in enumerate(reporter.events, 1):
            color = LEVEL_COLORS.get(event.level, "#6b7280")
            detail = _esc(event.selector or event.error or "-")
            rows.append(f"""
            <tr>
              <td style="padding:8px;border-bottom:1px solid #f1f5f9;color:#6b7280;">{idx}</td>
              <td style="padding:8px;border-bottom:1px solid #f1f5f9;font-weight:600;color:#111827;">{_esc(event.key)}</td>
              <td style="padding:8px;border-bottom:1px solid #f1f5f9;">
                <span style="display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;
                             color:#fff;background:{color};">{_esc(event.level_label)}</span>
              </td>
              <td style="padding:8px;border-bottom:1px solid #f1f5f9;color:#374151;font-family:Consolas,monospace;font-size:12px;">{detail}</td>
              <td style="padding:8px;border-bottom:1px solid #f1f5f9;color:#6b7280;">{event.score:.2f}</td>
              <td style="padding:8px;border-bottom:1px solid #f1f5f9;color:#6b7280;">{event.elapsed_ms}ms</td>
            </tr>""")
        event_table = f"""
        <table style="width:100%;border-collapse:collapse;margin-top:8px;font-size:13px;">
          <thead>
            <tr style="background:#f1f5f9;color:#334155;text-align:left;">
              <th style="padding:8px;border-bottom:2px solid #e2e8f0;">#</th>
              <th style="padding:8px;border-bottom:2px solid #e2e8f0;">元素 key</th>
              <th style="padding:8px;border-bottom:2px solid #e2e8f0;">层级</th>
              <th style="padding:8px;border-bottom:2px solid #e2e8f0;">选择器 / 错误</th>
              <th style="padding:8px;border-bottom:2px solid #e2e8f0;">得分</th>
              <th style="padding:8px;border-bottom:2px solid #e2e8f0;">耗时</th>
            </tr>
          </thead>
          <tbody>{''.join(rows)}</tbody>
        </table>"""
    else:
        event_table = '<p style="color:#6b7280;">本次运行没有产生任何元素定位事件。</p>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">
  <div style="max-width:760px;margin:24px auto;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;overflow:hidden;">
    <div style="background:linear-gradient(135deg,#1e3a8a,#2563eb);padding:20px 28px;color:#fff;">
      <div style="font-size:18px;font-weight:700;">UI 元素自愈报告</div>
      <div style="font-size:12px;opacity:.85;margin-top:4px;">生成时间：{generated_at}</div>
    </div>
    <div style="padding:20px 28px;">
      <div style="display:flex;gap:12px;flex-wrap:wrap;">{stat_cards}</div>
      <div style="margin-top:20px;font-size:14px;font-weight:600;color:#111827;">定位事件明细</div>
      {event_table}
      <p style="margin-top:24px;font-size:11px;color:#9ca3af;">
        本邮件由 ui_recure 自愈框架自动发送，详细 JSON 见附件 healing_report.json。
      </p>
    </div>
  </div>
</body>
</html>"""


def send_email(
    subject: str,
    html_body: str,
    text_body: str = "",
    attachments: Optional[List[Path]] = None,
) -> bool:
    """发送一封邮件（纯文本 + HTML 双正文，可带附件）。成功返回 True，失败返回 False。"""
    if not MAIL_TO:
        log.warning("邮件未发送：未配置收件人 MAIL_TO")
        return False

    msg = MIMEMultipart("mixed")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = MAIL_FROM
    msg["To"] = ", ".join(MAIL_TO)

    alt = MIMEMultipart("alternative")
    if text_body:
        alt.attach(MIMEText(text_body, "plain", "utf-8"))
    alt.attach(MIMEText(html_body, "html", "utf-8"))
    msg.attach(alt)

    for path in attachments or []:
        path = Path(path)
        if not path.exists():
            continue
        with path.open("rb") as fh:
            part = MIMEApplication(fh.read(), Name=path.name)
        part["Content-Disposition"] = f'attachment; filename="{path.name}"'
        msg.attach(part)

    try:
        if SMTP_USE_SSL:
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30)
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)
            server.starttls()
        with server:
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.sendmail(MAIL_FROM, MAIL_TO, msg.as_string())
    except Exception as exc:
        log.error("邮件发送失败（host=%s port=%s）: %s", SMTP_HOST, SMTP_PORT, exc)
        return False
    log.info("邮件已发送至 %s", ", ".join(MAIL_TO))
    return True


def send_healing_report(reporter: HealingReporter, report_path: Optional[Path] = None) -> bool:
    """把自愈聚合报告渲染成 HTML 邮件并发送；附件带上落盘的 JSON 报告。"""
    if not MAIL_ENABLED:
        log.info("邮件报告已关闭（UI_MAIL_ENABLED=0），跳过发送")
        return False
    stats = reporter.stats()
    subject = (
        f"[UI自愈报告] 定位{stats['total']}次 自愈{stats['healed']}次 "
        f"失败{stats['failed']}次 {datetime.now():%Y-%m-%d %H:%M}"
    )
    attachments: List[Path] = []
    if report_path is not None and Path(report_path).exists():
        attachments.append(Path(report_path))
    return send_email(
        subject=subject,
        html_body=render_html(reporter),
        text_body="\n".join(reporter.summary_lines()),
        attachments=attachments,
    )
