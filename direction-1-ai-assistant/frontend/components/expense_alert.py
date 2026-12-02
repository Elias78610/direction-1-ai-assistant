# -*- coding: utf-8 -*-
"""异常支出提示横幅。

数据来自 GET /api/v1/stats/alerts（环比 / 同比突增），
前端只负责展示，金额与增长率全部由后端计算。
"""

import html

import streamlit as st

_CSS = """
<style>
.expense-alert {
  display: flex;
  align-items: flex-start;
  gap: .55rem;
  width: 100%;
  margin: 0 0 .6rem 0;
  padding: .7rem .9rem;
  border: 1px solid #F3C77B;
  border-radius: 12px;
  background: linear-gradient(90deg, #FFF8E6 0%, #FDE9B8 100%);
  color: #8A4B08;
  font-size: .86rem;
  line-height: 1.55;
  box-shadow: 0 4px 12px rgba(17, 24, 39, .05);
}
.expense-alert-icon { flex: 0 0 auto; line-height: 1.45; }
.expense-alert-title { font-weight: 600; margin-bottom: .12rem; }
.expense-alert-badge {
  display: inline-block;
  margin-left: .35rem;
  padding: 0 .38rem;
  border-radius: 999px;
  background: #F59E0B;
  color: #FFFFFF;
  font-size: .72rem;
  font-weight: 600;
  line-height: 1.5;
}
.expense-alert-text { margin: 0; }
</style>
"""


def _badge(trigger: str) -> str:
    """触发维度 → 中文徽标。"""
    return "环比" if trigger == "mom" else "同比"


def render(snapshot: dict) -> None:
    """渲染所有异常提示；没有告警时不占用页面空间。"""
    alerts = (snapshot or {}).get("alerts") or []
    if not alerts:
        return

    blocks = []
    for alert in alerts:
        category = html.escape(str(alert.get("category") or ""))
        message = html.escape(str(alert.get("message") or ""))
        badges = "".join(
            f'<span class="expense-alert-badge">{_badge(str(trigger))}</span>'
            for trigger in (alert.get("triggers") or [])
        )
        blocks.append(
            '<div class="expense-alert" role="alert">'
            '<span class="expense-alert-icon" aria-hidden="true">📈</span>'
            "<div>"
            f'<div class="expense-alert-title">{category} 支出异常{badges}</div>'
            f'<div class="expense-alert-text">{message}</div>'
            "</div></div>"
        )
    st.markdown(_CSS + "".join(blocks), unsafe_allow_html=True)
