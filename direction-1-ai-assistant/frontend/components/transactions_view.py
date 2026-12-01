# -*- coding: utf-8 -*-
"""
流水 / 自然语言查账 / 异常支出视图
===================================
页面包含三部分：
  1. 自然语言查账：POST /api/v1/query，展示 answer / filters / result；
  2. 异常支出清单：GET /api/v1/anomalies，展示后端标记结果（人工 + 自动检测），
     开关状态 PUT /api/v1/anomalies/settings 同步到后端；
     自动检测规则为「单笔支出 > 该分类预算 80%」；
  3. 流水明细：GET /api/v1/expenses，支持编辑（PUT）与删除（DELETE），
     并支持手动标记 / 取消异常（POST/DELETE /api/v1/anomalies/{id}）。

接口契约：
  - 查询请求 {"question": "..."}；响应兼容新版
    {"answer", "filters", "result"} 和演示/旧版 {"table"}。
  - 编辑只发送 amount / category / spent_at / note；source、image_path 不可更新。
  - 删除前用 st.dialog 二次确认，成功后重跑并刷新列表。
  - 所有标记 / 开关动作都调用接口，前端不单独持久化状态。

演示模式下 api_client 会走内存数据，页面逻辑与真实模式保持一致。
"""

import datetime
import html

import pandas as pd
import streamlit as st

from services import api_client
from utils import (current_month_key, month_range, shift_month_key,
                   to_error_message)

_SOURCE_LABELS = {
    "manual": "手动",
    "nlp": "自然语言",
    "text": "自然语言",
    "ocr": "小票 OCR",
    "receipt": "小票 OCR",
}
_DIRECTION_LABELS = {"expense": "支出", "income": "收入"}
_FALLBACK_CATEGORIES = ("餐饮", "交通", "购物", "娱乐", "居住", "医疗", "教育", "其他")

_ANOMALY_SOURCE_LABELS = {"manual": "人工标记", "auto": "自动检测"}

_CSS = """
<style>
.flow-title {
  font-size: 1.4rem; font-weight: 700; color: #111827; letter-spacing: -.01em;
}
.flow-sub { color: #8A93A6; font-size: .85rem; margin: .2rem 0 1.1rem 0; }
.flow-section-title {
  font-size: 1.05rem; font-weight: 650; color: #111827;
  margin: 1.35rem 0 .65rem 0;
}
.flow-hint { color: #9CA3AF; font-size: .78rem; margin-top: .35rem; }
.flow-amount {
  color: #D9534F; font-size: .95rem; font-weight: 650;
  text-align: right; font-variant-numeric: tabular-nums;
}
.flow-divider { height: 1px; background: #EEF1F6; margin: 1.45rem 0 .25rem 0; }
.flow-answer {
  background: #FFFFFF; border: 1px solid #EEF1F6; border-radius: 14px;
  padding: .85rem 1rem; color: #374151; line-height: 1.75; font-size: .93rem;
  margin: .6rem 0 .55rem 0;
}

/* 异常支出清单：卡片左侧红色高亮，和普通流水区分开 */
[class*="st-key-anomaly_card_"] {
  border-left: 4px solid #D9534F !important;
  background: #FFF9F9 !important;
}
.anomaly-title {
  font-size: .95rem; font-weight: 650; color: #111827;
  display: flex; align-items: center; gap: .4rem;
}
.anomaly-badge {
  display: inline-block; font-size: .68rem; font-weight: 600;
  background: #FDE8E8; color: #B42318; border-radius: 999px;
  padding: .1rem .45rem;
}
.anomaly-reason {
  color: #B42318; font-size: .8rem; line-height: 1.6; margin-top: .25rem;
}
.anomaly-meta { color: #8A93A6; font-size: .76rem; margin-top: .2rem; }
.anomaly-detail { font-size: .84rem; color: #374151; line-height: 1.8; }
</style>
"""


def _category_data():
    """返回 (分类名列表, 名称→id 映射)；兼容真实 list 与演示 dict。"""
    cached = st.session_state.get("_flow_category_data")
    if cached:
        return list(cached[0]), dict(cached[1])

    names, ids = [], {}
    try:
        data = api_client.fetch_categories()
        if isinstance(data, dict):
            for item in data.get("categories") or []:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                names.append(name)
                if item.get("id") is not None:
                    ids[name] = item["id"]
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    name = str(item.get("name") or "").strip()
                    if name:
                        names.append(name)
                        if item.get("id") is not None:
                            ids[name] = item["id"]
                else:
                    name = str(item).strip()
                    if name:
                        names.append(name)
    except Exception:
        pass

    names = list(dict.fromkeys(names or _FALLBACK_CATEGORIES))
    st.session_state["_flow_category_data"] = (tuple(names), dict(ids))
    return names, ids


def _normalize_transactions(data):
    """真实 {items} 与演示 {transactions} 统一成页面字段。"""
    data = data if isinstance(data, dict) else {}
    raw = data.get("items")
    if raw is None:
        raw = data.get("transactions")
    rows = []
    for item in raw or []:
        amount = item.get("amount")
        if amount is None and item.get("amount_cents") is not None:
            try:
                amount = float(item["amount_cents"]) / 100
            except (TypeError, ValueError):
                amount = 0.0
        try:
            amount = float(amount or 0)
        except (TypeError, ValueError):
            amount = 0.0

        spent_at = item.get("spent_at") or item.get("occurred_at") or ""
        category = item.get("category") or item.get("category_name") or "其他"
        rows.append({
            "id": item.get("id"),
            "amount": amount,
            "spent_at": str(spent_at),
            "category": str(category),
            "category_id": item.get("category_id"),
            "note": item.get("note") or "",
            "source": item.get("source") or "",
            "direction": item.get("direction") or "expense",
        })
    return rows, int(data.get("total") or len(rows))


def _date_value(value):
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return datetime.date.today()


def _time_part(value):
    value = str(value or "")
    if len(value) >= 19 and "T" in value:
        return value[11:19]
    return "00:00:00"


def _display_date(value):
    value = str(value or "").replace("T", " ")
    return value[:16] if value else "—"


def _render_query():
    st.markdown('<div class="flow-section-title">🔎 自然语言查账</div>',
                unsafe_allow_html=True)
    st.caption("用一句话问账本，例如「这个月吃饭花了多少？」")

    with st.form("flow_query_form"):
        question = st.text_input(
            "查账问题",
            key="flow_query_input",
            label_visibility="collapsed",
            placeholder="例如：这个月吃饭花了多少？",
        )
        submitted = st.form_submit_button(
            "查询", type="primary", use_container_width=False)

    if submitted:
        text = (question or "").strip()
        if not text:
            st.warning("请先输入要查询的问题。")
        else:
            with st.spinner("AI 正在查询账本..."):
                try:
                    data = api_client.query_accounts(text) or {}
                    st.session_state["_flow_query_result"] = {
                        "question": text, "data": data}
                    st.session_state.pop("_flow_query_error", None)
                except Exception as exc:
                    st.session_state["_flow_query_error"] = to_error_message(exc)
                    st.session_state.pop("_flow_query_result", None)

    error = st.session_state.pop("_flow_query_error", None)
    if error:
        st.error(f"⚠️ {error}")

    result = st.session_state.get("_flow_query_result")
    if not result:
        st.info("还没有查询结果。输入问题后点击「查询」。")
        return

    data = result.get("data") or {}
    if not isinstance(data, dict):
        data = {}
    answer = str(data.get("answer") or "").strip()
    if answer:
        safe_answer = html.escape(answer).replace("\n", "<br>")
        st.markdown(f'<div class="flow-answer">{safe_answer}</div>',
                    unsafe_allow_html=True)

    filters = data.get("filters") or data.get("time_range") or {}
    filter_parts = []
    if isinstance(filters, dict):
        if filters.get("start"):
            filter_parts.append(f"开始：{_display_date(filters['start'])}")
        if filters.get("end"):
            filter_parts.append(f"结束：{_display_date(filters['end'])}")
        if filters.get("category"):
            filter_parts.append(f"分类：{filters['category']}")
    if filter_parts:
        st.caption(" · ".join(filter_parts))

    result_data = data.get("result") or {}
    if not isinstance(result_data, dict):
        result_data = {}
    total_amount = result_data.get("total_amount")
    if total_amount is None:
        total_amount = result_data.get("total")
    count = result_data.get("count")

    if total_amount is not None or count is not None:
        m1, m2 = st.columns(2)
        if total_amount is not None:
            try:
                m1.metric("合计支出", f"¥{float(total_amount):,.2f}")
            except (TypeError, ValueError):
                m1.metric("合计支出", str(total_amount))
        if count is not None:
            m2.metric("笔数", str(count))

    table = data.get("table") or {}
    if not isinstance(table, dict):
        table = {}
    if not table and result_data.get("items"):
        items = result_data["items"]
        if items and isinstance(items[0], dict):
            table = {"columns": list(items[0].keys()),
                     "rows": [[item.get(c) for c in items[0].keys()]
                              for item in items]}
    if table:
        _render_query_table(table)

    if not answer and total_amount is None and count is None and not table:
        st.info("查询完成，但后端没有返回可展示的结果。")


def _render_query_table(table):
    columns = table.get("columns") or []
    rows = table.get("rows") or []
    if not columns or not rows:
        return
    if isinstance(rows[0], dict):
        df = pd.DataFrame(rows)
    else:
        df = pd.DataFrame(rows, columns=columns)
    rename = {
        "category_name": "分类", "category": "分类",
        "amount_cents": "金额(元)", "amount": "金额(元)",
        "transaction_count": "笔数", "count": "笔数",
    }

    def _money(value, cents=False):
        try:
            number = float(value) / (100 if cents else 1)
            return f"¥{number:,.2f}"
        except (TypeError, ValueError):
            return "—"

    for col in list(df.columns):
        if col == "amount_cents":
            df[col] = df[col].apply(lambda v: _money(v, cents=True))
        elif col == "amount":
            df[col] = df[col].apply(_money)
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})
    st.dataframe(df, use_container_width=True, hide_index=True)


def _money_value(value):
    """接口金额（元字符串/数字）→ 展示用浮点数。"""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _on_anomaly_toggle_change():
    """自动检测开关回调：状态变化立即 PUT 到后端。

    失败时把开关恢复为原值，并把错误留给下一次渲染提示，
    保证页面状态与后端一致。
    """
    enabled = bool(st.session_state.get("anomaly_auto_toggle"))
    try:
        with st.spinner("正在同步异常检测开关..."):
            api_client.save_anomaly_settings(enabled)
    except Exception as exc:
        st.session_state["anomaly_auto_toggle"] = not enabled
        st.session_state["_anomaly_error"] = to_error_message(exc)
        st.session_state.pop("_anomaly_notice", None)
    else:
        st.session_state["_anomaly_notice"] = (
            "自动异常检测已开启。" if enabled else "自动异常检测已关闭。")
        st.session_state.pop("_anomaly_error", None)


def _fetch_anomaly_ids(start, end):
    """取时间范围内的异常账单 id 集合，供流水行展示标记状态。"""
    try:
        data = api_client.fetch_anomalies(start, end, limit=500) or {}
    except Exception as exc:
        return set(), to_error_message(exc)
    ids = set()
    for item in data.get("items") or []:
        try:
            ids.add(int(item.get("id")))
        except (TypeError, ValueError):
            continue
    return ids, None


def _render_anomaly_item(item):
    """异常账单卡片：红色高亮 + 查看详情 + 取消标记。"""
    expense_id = item.get("id")
    category = str(item.get("category") or "其他")
    amount = _money_value(item.get("amount"))
    source = str(item.get("anomaly_source") or "auto")
    reason = str(item.get("anomaly_reason") or "")
    spend_date = _display_date(item.get("spent_at"))

    with st.container(border=True, key=f"anomaly_card_{expense_id}"):
        info_col, amount_col = st.columns([4.2, 1.15])
        with info_col:
            st.markdown(
                f'<div class="anomaly-title">{html.escape(category)}'
                f'<span class="anomaly-badge">'
                f'{_ANOMALY_SOURCE_LABELS.get(source, "异常")}</span></div>',
                unsafe_allow_html=True)
            st.markdown(
                f'<div class="anomaly-meta">{html.escape(spend_date)} · '
                f'来源 {_SOURCE_LABELS.get(item.get("source"), item.get("source") or "—")}'
                f'</div>',
                unsafe_allow_html=True)
            if reason:
                st.markdown(
                    f'<div class="anomaly-reason">⚠️ {html.escape(reason)}</div>',
                    unsafe_allow_html=True)
        with amount_col:
            st.markdown(
                f'<div class="flow-amount">-¥{amount:,.2f}</div>',
                unsafe_allow_html=True)

        with st.expander("查看详情"):
            detail_rows = [
                f"分类：{html.escape(category)}",
                f"金额：¥{amount:,.2f}",
                f"消费时间：{html.escape(spend_date)}",
                f"备注：{html.escape(str(item.get('note') or '—'))}",
                f"账目来源：{_SOURCE_LABELS.get(item.get('source'), item.get('source') or '—')}",
                f"异常来源：{_ANOMALY_SOURCE_LABELS.get(source, source)}",
                f"异常原因：{html.escape(reason or '—')}",
            ]
            if item.get("raw_text"):
                detail_rows.append(
                    f"原始文本：{html.escape(str(item['raw_text']))}")
            if item.get("image_path"):
                detail_rows.append(
                    f"小票路径：{html.escape(str(item['image_path']))}")
            if item.get("marked_at"):
                detail_rows.append(
                    f"标记时间：{html.escape(_display_date(item['marked_at']))}")
            st.markdown(
                '<div class="anomaly-detail">' + "<br>".join(detail_rows) + "</div>",
                unsafe_allow_html=True)

            if st.button("取消异常标记", key=f"anomaly_unmark_{expense_id}",
                         use_container_width=True):
                with st.spinner("正在取消异常标记..."):
                    try:
                        api_client.unmark_anomaly(expense_id)
                    except Exception as exc:
                        st.error(f"⚠️ {to_error_message(exc)}")
                    else:
                        st.session_state["_anomaly_notice"] = (
                            f"已取消流水 #{expense_id} 的异常标记。")
                        st.rerun()


def _render_anomaly_section():
    """异常支出清单板块：自动检测开关 + 按月清单。

    清单优先使用后端返回的标记结果（含自动检测），前端只负责渲染；
    开关状态通过 PUT /anomalies/settings 同步到后端。
    """
    st.markdown('<div class="flow-section-title">⚠️ 异常支出清单</div>',
                unsafe_allow_html=True)
    st.caption("自动检测规则：单笔支出超过该分类预算的 80% 即标记为异常；"
               "也可以在下方的流水里手动标记 / 取消。")

    # 先读后端开关，保证页面展示的是已保存状态
    try:
        with st.spinner("正在加载异常检测设置..."):
            settings = api_client.fetch_anomaly_settings() or {}
    except Exception as exc:
        st.error(f"⚠️ 异常检测设置加载失败：{to_error_message(exc)}")
        return
    server_enabled = bool(settings.get("auto_detect_enabled", True))
    if "anomaly_auto_toggle" not in st.session_state:
        st.session_state["anomaly_auto_toggle"] = server_enabled

    month_key = current_month_key()
    month_options = [shift_month_key(month_key, -2),
                     shift_month_key(month_key, -1), month_key]

    toggle_col, month_col = st.columns([2.2, 1.2], vertical_alignment="center")
    with toggle_col:
        st.toggle(
            "开启自动异常检测",
            key="anomaly_auto_toggle",
            on_change=_on_anomaly_toggle_change,
            help="开启后由后端按「单笔支出 > 分类预算 80%」自动标记异常",
        )
    with month_col:
        month = st.selectbox(
            "查看月份", month_options, index=len(month_options) - 1,
            format_func=lambda m: f"{m[:4]} 年 {int(m[5:7])} 月",
            key="anomaly_month",
        )

    notice = st.session_state.pop("_anomaly_notice", None)
    if notice:
        st.success(notice)
    error = st.session_state.pop("_anomaly_error", None)
    if error:
        st.error(f"⚠️ {error}")

    first, last = month_range(month)
    try:
        with st.spinner("正在加载异常支出清单..."):
            data = api_client.fetch_anomalies(
                first.isoformat(), last.isoformat()) or {}
    except Exception as exc:
        st.error(f"⚠️ 异常支出清单加载失败：{to_error_message(exc)}")
        return

    items = data.get("items") or []
    manual_count = int(data.get("manual_count") or 0)
    auto_count = int(data.get("auto_count") or 0)
    if not items:
        st.info("当前月份没有检测到异常支出。")
        return

    st.caption(
        f"共 {len(items)} 笔异常 · 自动检测 {auto_count} 笔 · 人工标记 {manual_count} 笔")
    for item in items:
        _render_anomaly_item(item)


def _render_edit_form(item, category_names, category_ids, demo_mode):
    tx_id = item["id"]
    if item["category"] not in category_names:
        category_names = [item["category"]] + category_names
    with st.container(border=True):
        st.markdown(f"**✏️ 编辑流水 #{tx_id}**")
        st.caption(f"来源：{_SOURCE_LABELS.get(item['source'], item['source'] or '—')}")
        with st.form(f"flow_edit_form_{tx_id}"):
            c1, c2 = st.columns([1, 1])
            amount = c1.number_input(
                "金额（元）", min_value=0.01, step=0.01, format="%.2f",
                value=float(item["amount"]), key=f"flow_edit_amount_{tx_id}")
            spent_date = c2.date_input(
                "消费日期", value=_date_value(item["spent_at"]),
                key=f"flow_edit_date_{tx_id}")
            category = st.selectbox(
                "分类", category_names, key=f"flow_edit_category_{tx_id}",
                index=category_names.index(item["category"]))
            note = st.text_input(
                "备注", value=item["note"], key=f"flow_edit_note_{tx_id}")
            b1, b2, _ = st.columns([1, 1, 3])
            save = b1.form_submit_button(
                "保存修改", type="primary", use_container_width=True)
            cancel = b2.form_submit_button("取消", use_container_width=True)

        if cancel:
            st.session_state.pop("_flow_edit_id", None)
            st.rerun()

        if save:
            if amount is None or amount <= 0:
                st.error("金额必须大于 0。")
                return

            if demo_mode:
                payload = {
                    "amount_cents": int(round(float(amount) * 100)),
                    "occurred_at": spent_date.isoformat(),
                    "category_id": category_ids.get(category, item["category_id"]),
                    "note": (note or "").strip(),
                    "direction": item["direction"],
                }
            else:
                payload = {
                    "amount": f"{float(amount):.2f}",
                    "category": category,
                    "spent_at": f"{spent_date.isoformat()}T{_time_part(item['spent_at'])}",
                    "note": (note or "").strip() or None,
                }

            with st.spinner("正在保存修改..."):
                try:
                    api_client.update_transaction(tx_id, payload)
                except Exception as exc:
                    st.error(f"⚠️ {to_error_message(exc)}")
                else:
                    st.session_state["_flow_notice"] = f"流水 #{tx_id} 已更新。"
                    st.session_state.pop("_flow_edit_id", None)
                    st.rerun()


@st.dialog("确认删除流水")
def _confirm_delete(item):
    sign = "+" if item["direction"] == "income" else "-"
    st.write("确定删除这笔流水吗？")
    st.markdown(
        f"**{item['category']}**　{sign}¥{item['amount']:,.2f}　"
        f"{_display_date(item['spent_at'])}")
    if item["note"]:
        st.caption(item["note"])
    st.warning("删除后不可恢复。")

    c1, c2 = st.columns(2)
    if c1.button("取消", key=f"flow_del_cancel_{item['id']}"):
        st.rerun()
    if c2.button("确认删除", key=f"flow_del_confirm_{item['id']}",
                 type="primary"):
        with st.spinner("正在删除..."):
            try:
                api_client.delete_transaction(item["id"])
            except Exception as exc:
                st.error(f"⚠️ {to_error_message(exc)}")
            else:
                st.session_state["_flow_notice"] = f"流水 #{item['id']} 已删除。"
                st.rerun()


def _render_list(demo_mode):
    st.markdown('<div class="flow-divider"></div>', unsafe_allow_html=True)
    st.markdown('<div class="flow-section-title">🧾 流水明细</div>',
                unsafe_allow_html=True)

    notice = st.session_state.pop("_flow_notice", None)
    if notice:
        st.success(notice)

    with st.spinner("正在加载流水..."):
        try:
            data = api_client.fetch_transactions(limit=200, offset=0)
        except Exception as exc:
            st.error(f"⚠️ {to_error_message(exc)}")
            return

    rows, total = _normalize_transactions(data)
    if not rows:
        st.info("暂无流水记录，先在对话里记一笔吧。")
        return

    category_names, category_ids = _category_data()
    for item in rows:
        if item["category"] not in category_names:
            category_names.append(item["category"])

    # ── 指南 F4：时间范围 / 分类 / 方向筛选 ──
    f1, f2, f3 = st.columns(3)
    with f1:
        preset = st.selectbox("时间范围", ("本月", "上月", "近3月", "全部", "自定义"),
                              key="flow_filter_preset")
    with f2:
        category_filter = st.selectbox("分类", ["全部分类"] + category_names,
                                       key="flow_filter_category")
    with f3:
        direction_filter = st.selectbox("方向", ["全部", "支出", "收入"],
                                        key="flow_filter_direction")

    start = end = None
    today_key = current_month_key()
    if preset == "本月":
        start, end = month_range(today_key)
    elif preset == "上月":
        start, end = month_range(shift_month_key(today_key, -1))
    elif preset == "近3月":
        start = month_range(shift_month_key(today_key, -2))[0]
        end = month_range(today_key)[1]
    elif preset == "自定义":
        this_start, this_end = month_range(today_key)
        d1, d2 = st.columns(2)
        start = d1.date_input("开始日期", value=this_start,
                              key="flow_filter_start")
        end = d2.date_input("结束日期", value=this_end,
                            key="flow_filter_end")
        if start > end:
            st.warning("开始日期不能晚于结束日期。")
            return

    filtered = []
    for item in rows:
        day = str(item.get("spent_at") or "")[:10]
        if start is not None and not (start.isoformat() <= day <= end.isoformat()):
            continue
        if category_filter != "全部分类" and item["category"] != category_filter:
            continue
        if direction_filter != "全部" and (
                _DIRECTION_LABELS.get(item["direction"], item["direction"]) != direction_filter):
            continue
        filtered.append(item)

    st.caption(f"当前筛选 {len(filtered)} 笔 / 接口返回 {total} 笔（最多 200 笔）")
    if not filtered:
        st.info("当前筛选条件下没有流水。")
        return

    page_size = 20
    page_count = max(1, (len(filtered) + page_size - 1) // page_size)
    page = st.session_state.get("_flow_page", 0)
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 0
    page = min(max(page, 0), page_count - 1)
    st.session_state["_flow_page"] = page

    if page_count > 1:
        p1, p2, p3 = st.columns([1, 2, 1])
        if p1.button("← 上一页", key="flow_page_prev",
                     disabled=page <= 0, use_container_width=True):
            st.session_state["_flow_page"] = page - 1
            st.rerun()
        p2.caption(f"第 {page + 1} / {page_count} 页")
        if p3.button("下一页 →", key="flow_page_next",
                     disabled=page >= page_count - 1, use_container_width=True):
            st.session_state["_flow_page"] = page + 1
            st.rerun()

    page_rows = filtered[page * page_size:(page + 1) * page_size]

    # 当前筛选范围内的异常账单 id：用于每行展示「标为异常 / 取消异常」按钮。
    # 「全部」没有具体起止日期时传一个足够宽的范围，避免漏掉历史标记。
    anomaly_start = start.isoformat() if start is not None else "2000-01-01"
    anomaly_end = end.isoformat() if end is not None else "2099-12-31"
    anomaly_ids, anomaly_error = _fetch_anomaly_ids(anomaly_start, anomaly_end)
    if anomaly_error:
        st.caption(f"异常标记状态加载失败：{anomaly_error}")

    edit_id = st.session_state.get("_flow_edit_id")
    edit_item = next((item for item in rows if item["id"] == edit_id), None)
    if edit_item:
        _render_edit_form(edit_item, category_names, category_ids, demo_mode)
    elif edit_id is not None:
        st.session_state.pop("_flow_edit_id", None)

    for item in page_rows:
        with st.container(border=True):
            c1, c2, c3, c4, c5 = st.columns([3.9, 1.15, .7, .7, 1.2])
            with c1:
                st.markdown(
                    f"**{item['category']}**　"
                    f"{_DIRECTION_LABELS.get(item['direction'], item['direction'])}")
                st.caption(
                    f"{_display_date(item['spent_at'])} · "
                    f"{_SOURCE_LABELS.get(item['source'], item['source'] or '—')}"
                    + (f" · {item['note']}" if item["note"] else ""))
            with c2:
                sign = "+" if item["direction"] == "income" else "-"
                st.markdown(
                    f'<div class="flow-amount">{sign}¥{item["amount"]:,.2f}</div>',
                    unsafe_allow_html=True)
            with c3:
                if st.button("编辑", key=f"flow_edit_btn_{item['id']}",
                             use_container_width=True):
                    st.session_state["_flow_edit_id"] = item["id"]
                    st.rerun()
            with c4:
                if st.button("删除", key=f"flow_delete_btn_{item['id']}",
                             use_container_width=True):
                    _confirm_delete(item)
            with c5:
                is_anomaly = item["id"] in anomaly_ids
                label = "取消异常" if is_anomaly else "标为异常"
                if st.button(label, key=f"flow_anomaly_btn_{item['id']}",
                             use_container_width=True,
                             help="标记动作会调用接口同步到后端"):
                    with st.spinner("正在同步异常标记..."):
                        try:
                            if is_anomaly:
                                api_client.unmark_anomaly(item["id"])
                            else:
                                api_client.mark_anomaly(item["id"])
                        except Exception as exc:
                            st.error(f"⚠️ {to_error_message(exc)}")
                        else:
                            st.session_state["_flow_notice"] = (
                                f"流水 #{item['id']} 已取消异常标记。"
                                if is_anomaly
                                else f"流水 #{item['id']} 已标记为异常。")
                            st.rerun()


def render(demo_mode: bool) -> None:
    """渲染流水页；由 app.py 的模式切换调用。"""
    st.markdown(_CSS, unsafe_allow_html=True)
    st.markdown('<div class="flow-title">🧾 流水</div>', unsafe_allow_html=True)
    st.markdown('<div class="flow-sub">查账、核对和修改每一笔消费。</div>',
                unsafe_allow_html=True)

    _render_query()
    # 异常支出清单依赖后端标记接口；放在流水明细之前，异常更醒目
    _render_anomaly_section()
    _render_list(demo_mode)
