# -*- coding: utf-8 -*-
"""
分类预算组件
============
两个渲染入口，全部通过 services.api_client 读写后端接口，不在本地保存预算：

  1. render_settings(demo_mode)
     侧边栏「⚙️ 预算设置 → 分类预算」面板：
     选择支出分类、填写金额，新增 / 修改 / 删除分类预算。
     对应接口：
       POST   /api/v1/budgets/{month}/categories
       PUT    /api/v1/budgets/{month}/categories/{category}
       DELETE /api/v1/budgets/{month}/categories/{category}
       GET    /api/v1/budgets/{month}/categories?include_all=true（回填金额与已花费）

  2. render_overview(month)
     统计页「分类预算」汇总卡片 + 每个分类的「已花费 / 预算」进度条；
     已花费 >= 预算时标红告警，颜色与文案都由后端 status 驱动。

分类列表复用 GET /api/v1/categories，避免前端硬编码类别。
"""

import html

import streamlit as st

import config
from services import api_client
from utils import current_month_key, shift_month_key, to_error_message

_STATUS_LABELS = {"normal": "正常", "warning": "接近预算", "exceeded": "已超支"}

# 只作用于本组件生成的 .cb-* 元素，不修改全局 CSS 或其他页面布局。
_CSS = """
<style>
.cb-card {
  background: #FFFFFF;
  border: 1px solid #EEF1F6;
  border-radius: 16px;
  padding: 1rem 1.15rem;
  margin: .35rem 0 1rem 0;
  box-shadow: 0 4px 14px rgba(17, 24, 39, .035);
}
.cb-card-head {
  display: flex; align-items: center; justify-content: space-between;
  font-size: .95rem; font-weight: 650; color: #111827; margin-bottom: .75rem;
}
.cb-card-month { font-size: .76rem; color: #8A93A6; font-weight: 400; }
.cb-metrics {
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: .75rem; margin-bottom: .8rem;
}
.cb-metric-label { font-size: .72rem; color: #9CA3AF; margin-bottom: .18rem; }
.cb-metric-value {
  font-size: 1.02rem; font-weight: 650; color: #111827;
  font-variant-numeric: tabular-nums;
}
.cb-metric-value.cb-danger { color: #D9534F; }
.cb-metric-value.cb-warn { color: #B7791F; }
.cb-track {
  height: 7px; background: #EEF1F6; border-radius: 999px; overflow: hidden;
}
.cb-fill { height: 100%; border-radius: 999px; }
.cb-fill-normal { background: #4A7BE8; }
.cb-fill-warning { background: #E8A33D; }
.cb-fill-exceeded { background: #D9534F; }
.cb-card-foot { font-size: .74rem; color: #8A93A6; margin-top: .55rem; }
.cb-card-danger { border-color: #FAD2D2; background: linear-gradient(180deg, #FFF8F8 0%, #FFFFFF 70%); }
.cb-empty {
  background: #FFFFFF; border: 1px dashed #E4E8F0; border-radius: 14px;
  padding: .9rem 1rem; color: #8A93A6; font-size: .84rem; margin: .35rem 0 1rem 0;
}
.cb-row {
  background: #FFFFFF; border: 1px solid #EEF1F6; border-radius: 13px;
  padding: .75rem .95rem; margin-bottom: .6rem;
}
.cb-row-danger { border-color: #FAD2D2; background: #FFF9F9; }
.cb-row-head {
  display: flex; align-items: baseline; justify-content: space-between;
  gap: .6rem; margin-bottom: .45rem;
}
.cb-row-category { font-size: .88rem; font-weight: 600; color: #1F2937; }
.cb-row-amount {
  font-size: .82rem; color: #4B5563; font-variant-numeric: tabular-nums;
}
.cb-row-amount.cb-danger { color: #D9534F; font-weight: 600; }
.cb-row-amount.cb-warn { color: #B7791F; }
.cb-row-foot {
  display: flex; justify-content: space-between; gap: .6rem;
  font-size: .73rem; color: #9CA3AF; margin-top: .4rem;
}
.cb-row-foot.cb-danger { color: #D9534F; }
.cb-row-foot.cb-warn { color: #B7791F; }
.cb-hint { font-size: .74rem; color: #A0A7B4; margin-top: .3rem; }
.cb-settings-list { font-size: .76rem; color: #6B7280; line-height: 1.7; }
</style>
"""


# ── 格式化 / 数据读取 ────────────────────────────────────────────

def _money(value) -> float:
    """接口金额（元字符串或数字）→ 展示用浮点数；非法值按 0 处理。"""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _yuan_text(value) -> str:
    return f"¥{_money(value):,.2f}"


def _month_label(month: str) -> str:
    return f"{month[:4]} 年 {int(month[5:7])} 月"


def _category_names() -> list:
    """复用现有分类接口；返回 list 或演示 dict 都兼容，失败时回退固定类别。"""
    names = []
    try:
        data = api_client.fetch_categories()
    except Exception:
        data = None

    if isinstance(data, dict):
        for item in data.get("categories") or []:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                if name:
                    names.append(name)
            else:
                name = str(item).strip()
                if name:
                    names.append(name)
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
            else:
                name = str(item).strip()
            if name:
                names.append(name)

    # dict 在键上、list 在值上；去重后保持接口返回顺序
    return list(dict.fromkeys(names)) or list(config.CATEGORY_NAMES)


def _fetch(month: str, include_all: bool = False) -> dict:
    """读取分类预算接口，返回 {items: list, summary: dict}。"""
    data = api_client.fetch_category_budgets(month, include_all=include_all) or {}
    if not isinstance(data, dict):
        data = {}
    items = [item for item in (data.get("items") or []) if isinstance(item, dict)]
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    return {"items": items, "summary": summary}


def _rollback_version() -> int:
    """表单重绘版本号：保存成功后 +1，让金额输入框回到最新值。"""
    return int(st.session_state.get("cb_settings_version", 0))


# ── 侧边栏预算设置面板 ──────────────────────────────────────────

def render_settings(demo_mode: bool = True) -> None:
    """分类预算设置：选择分类 + 金额，新增 / 修改 / 删除。"""
    st.markdown(_CSS, unsafe_allow_html=True)

    month_key = current_month_key()
    options = [shift_month_key(month_key, -1), month_key, shift_month_key(month_key, 1)]
    month = st.selectbox(
        "分类预算月份", options, index=1,
        format_func=_month_label, key="cb_settings_month")

    # 切换月份时刷新表单版本，避免沿用上个月的输入值
    loaded = st.session_state.get("cb_settings_loaded_month")
    if loaded != month:
        st.session_state["cb_settings_loaded_month"] = month
        st.session_state["cb_settings_version"] = _rollback_version() + 1

    notice = st.session_state.pop("_cb_settings_notice", None)
    if notice:
        st.success(notice)

    try:
        with st.spinner("正在加载分类预算..."):
            data = _fetch(month, include_all=True)
    except Exception as exc:
        st.error(f"⚠️ {to_error_message(exc)}")
        return

    categories = _category_names()
    items_by_category = {item.get("category"): item for item in data["items"]}
    for item in data["items"]:
        category = item.get("category")
        if category and category not in categories:
            categories.append(category)

    category = st.selectbox(
        "支出分类", categories, key="cb_settings_category")
    current = items_by_category.get(category) or {}
    current_amount = _money(current.get("amount"))
    current_spent = _money(current.get("spent"))

    version = _rollback_version()
    amount = st.number_input(
        "预算金额（元）",
        min_value=0.0,
        step=50.0,
        value=round(current_amount if current_amount > 0 else 100.0, 2),
        format="%.2f",
        key=f"cb_settings_amount_{month}_{category}_{version}",
        help="新增或修改时金额必须大于 0；删除不需要填写金额",
    )
    st.caption(
        f"{category} 本月已花费 {_yuan_text(current_spent)} · "
        + (f"当前预算 {_yuan_text(current_amount)}" if current_amount > 0
           else "尚未设置预算")
    )

    has_budget = current_amount > 0
    col_add, col_update, col_delete = st.columns(3)
    add_clicked = col_add.button(
        "新增", key=f"cb_add_{month}_{category}", use_container_width=True,
        disabled=has_budget)
    update_clicked = col_update.button(
        "修改", key=f"cb_update_{month}_{category}", use_container_width=True,
        disabled=not has_budget)
    delete_clicked = col_delete.button(
        "删除", key=f"cb_delete_{month}_{category}", use_container_width=True,
        disabled=not has_budget)

    amount_text = f"{float(amount or 0):.2f}"

    def _commit(action) -> None:
        """统一处理接口调用、成功提示与失败提示。"""
        try:
            with st.spinner("正在保存分类预算..."):
                if action == "create":
                    api_client.create_category_budget(month, category, amount_text)
                    message = f"{_month_label(month)}「{category}」预算已新增。"
                elif action == "update":
                    api_client.update_category_budget(month, category, amount_text)
                    message = f"{_month_label(month)}「{category}」预算已更新为 {_yuan_text(amount_text)}。"
                else:
                    api_client.delete_category_budget(month, category)
                    message = f"{_month_label(month)}「{category}」预算已删除。"
        except Exception as exc:
            st.error(f"⚠️ {to_error_message(exc)}")
            return
        st.session_state["_cb_settings_notice"] = message
        st.session_state["cb_settings_version"] = version + 1
        st.rerun()

    if add_clicked:
        if float(amount or 0) <= 0:
            st.error("预算金额必须大于 0。")
        else:
            _commit("create")
    elif update_clicked:
        if float(amount or 0) <= 0:
            st.error("预算金额必须大于 0。")
        else:
            _commit("update")
    elif delete_clicked:
        _commit("delete")

    # 当前月份已设置预算速览，数字全部来自接口
    if items_by_category:
        lines = []
        for name, item in items_by_category.items():
            amount_value = _money(item.get("amount"))
            spent_value = _money(item.get("spent"))
            flag = ("🔴" if item.get("exceeded")
                    or item.get("status") == "exceeded" else "•")
            lines.append(
                f"{flag} {html.escape(str(name))} "
                f"{_yuan_text(spent_value)} / {_yuan_text(amount_value)}")
        st.markdown(
            '<div class="cb-settings-list">' + "<br>".join(lines) + "</div>",
            unsafe_allow_html=True)
        if demo_mode:
            st.caption("演示模式：数据保存在内置演示数据中，不会写入真实数据库。")
    else:
        st.caption("本月还没有分类预算，先选择分类并点击「新增」。")


# ── 统计页汇总卡片 + 分类进度 ──────────────────────────────────

def _fill_class(status: str) -> str:
    return {"exceeded": "cb-fill-exceeded",
            "warning": "cb-fill-warning"}.get(status, "cb-fill-normal")


def _text_class(status: str) -> str:
    return {"exceeded": "cb-danger",
            "warning": "cb-warn"}.get(status, "")


def _render_summary(summary: dict, month: str) -> None:
    """预算汇总卡片：总预算 / 已花费 / 剩余 / 使用率 + 总进度条。"""
    total_budget = _money(summary.get("total_budget"))
    total_spent = _money(summary.get("total_spent"))
    remaining = _money(summary.get("remaining"))
    usage = _money(summary.get("usage_percent"))
    status = summary.get("status") if summary.get("status") in _STATUS_LABELS else "normal"
    category_count = int(summary.get("category_count") or 0)
    exceeded_count = int(summary.get("exceeded_count") or 0)
    unbudgeted = _money(summary.get("unbudgeted_spent"))

    card_class = "cb-card cb-card-danger" if status == "exceeded" else "cb-card"
    remaining_class = "cb-metric-value cb-danger" if remaining < 0 else "cb-metric-value"
    # 超支时进度条铺满，避免宽度超过 100% 撑破卡片
    width = min(max(usage, 0.0), 100.0)
    foot = f"已设置 {category_count} 个分类 · 超支 {exceeded_count} 个"
    if unbudgeted > 0:
        foot += f" · 未设预算分类支出 {_yuan_text(unbudgeted)}"

    st.markdown(
        f"""
        <div class="{card_class}">
          <div class="cb-card-head">
            <span>💰 分类预算汇总</span>
            <span class="cb-card-month">{html.escape(_month_label(month))}</span>
          </div>
          <div class="cb-metrics">
            <div>
              <div class="cb-metric-label">总预算</div>
              <div class="cb-metric-value">{_yuan_text(total_budget)}</div>
            </div>
            <div>
              <div class="cb-metric-label">已花费</div>
              <div class="cb-metric-value {_text_class(status)}">{_yuan_text(total_spent)}</div>
            </div>
            <div>
              <div class="cb-metric-label">剩余</div>
              <div class="{remaining_class}">{_yuan_text(remaining)}</div>
            </div>
            <div>
              <div class="cb-metric-label">使用率</div>
              <div class="cb-metric-value {_text_class(status)}">{usage:.1f}%</div>
            </div>
          </div>
          <div class="cb-track">
            <div class="cb-fill {_fill_class(status)}" style="width:{width:.1f}%"></div>
          </div>
          <div class="cb-card-foot">{foot}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_item(item: dict) -> None:
    """单个分类：已花费 / 预算 + 进度条；超支标红。"""
    category = html.escape(str(item.get("category") or "其他"))
    amount = _money(item.get("amount"))
    spent = _money(item.get("spent"))
    remaining = _money(item.get("remaining", amount - spent))
    usage = _money(item.get("usage_percent"))
    status = item.get("status") if item.get("status") in _STATUS_LABELS else "normal"
    exceeded = bool(item.get("exceeded")) or status == "exceeded"

    row_class = "cb-row cb-row-danger" if exceeded else "cb-row"
    amount_class = "cb-row-amount cb-danger" if exceeded else (
        f"cb-row-amount {_text_class(status)}" if status == "warning"
        else "cb-row-amount")
    foot_class = "cb-row-foot cb-danger" if exceeded else (
        f"cb-row-foot {_text_class(status)}" if status == "warning"
        else "cb-row-foot")

    if exceeded:
        foot_left = f"已超支 {_yuan_text(abs(remaining)) if remaining < 0 else '0.00'}"
    else:
        foot_left = f"还可花 {_yuan_text(remaining)}"
    foot_right = f"{usage:.1f}% · {_STATUS_LABELS.get(status, '正常')}"

    st.markdown(
        f"""
        <div class="{row_class}">
          <div class="cb-row-head">
            <span class="cb-row-category">{category}</span>
            <span class="{amount_class}">{_yuan_text(spent)} / {_yuan_text(amount)}</span>
          </div>
          <div class="cb-track">
            <div class="cb-fill {_fill_class(status)}"
                 style="width:{min(max(usage, 0.0), 100.0):.1f}%"></div>
          </div>
          <div class="{foot_class}">
            <span>{foot_left}</span>
            <span>{foot_right}</span>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_overview(month: str) -> None:
    """统计页渲染入口：预算汇总卡片 + 分类进度列表。"""
    st.markdown(_CSS, unsafe_allow_html=True)
    try:
        with st.spinner("正在加载分类预算..."):
            data = _fetch(month, include_all=False)
    except Exception as exc:
        st.error(f"⚠️ 分类预算加载失败：{to_error_message(exc)}")
        return

    _render_summary(data["summary"], month)

    if not data["items"]:
        st.markdown(
            '<div class="cb-empty">本月还没有设置分类预算。'
            '可在左侧「⚙️ 预算设置 → 分类预算」中添加后，这里会展示每个分类的'
            '「已花费 / 预算」与进度条。</div>',
            unsafe_allow_html=True)
        return

    st.markdown(
        '<div class="cb-card-head" style="margin:.1rem 0 .6rem 0;">'
        '<span>📌 分类预算执行</span>'
        '<span class="cb-card-month">已花费 ≥ 预算标红</span></div>',
        unsafe_allow_html=True)
    for item in data["items"]:
        _render_item(item)
