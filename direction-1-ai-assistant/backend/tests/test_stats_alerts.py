"""异常支出提示（环比 / 同比）回归测试。"""

from datetime import datetime

from app.modules.stats import service as stats_service

BASE = "/api/v1/stats"


def add_expense(client, amount, category, spent_at):
    response = client.post(
        "/api/v1/expenses",
        json={"amount": amount, "category": category, "spent_at": spent_at},
    )
    assert response.status_code == 201, response.text
    return response.json()


def freeze(monkeypatch, now):
    """固定统计模块的“当前时间”，保证跨月/跨年断言稳定。"""
    monkeypatch.setattr(stats_service, "_now", lambda: now)


def get_alerts(client, **params):
    return client.get(f"{BASE}/alerts", params=params)


def test_mom_spike_triggers(client, monkeypatch):
    """环比增长 60% → 触发；相等金额不触发。"""
    freeze(monkeypatch, datetime(2026, 11, 30, 12, 0, 0))
    add_expense(client, "100.00", "餐饮", "2026-10-10T12:00:00")
    add_expense(client, "160.00", "餐饮", "2026-11-10T12:00:00")
    add_expense(client, "50.00", "交通", "2026-10-10T12:00:00")
    add_expense(client, "50.00", "交通", "2026-11-10T12:00:00")

    body = get_alerts(client, month="2026-11").json()
    assert body["month"] == "2026-11"
    assert body["threshold"] == 0.5
    assert body["count"] == 1
    alert = body["alerts"][0]
    assert alert["category"] == "餐饮"
    assert alert["current_amount"] == "160.00"
    assert alert["mom_amount"] == "100.00"
    assert alert["mom_change_rate"] == 0.6
    assert alert["yoy_amount"] is None
    assert alert["yoy_change_rate"] is None
    assert alert["triggers"] == ["mom"]
    assert "60.0%" in alert["message"]
    assert body["current_range"]["start"] == "2026-11-01T00:00:00"
    assert body["current_range"]["end"] == "2026-11-30T12:00:00"


def test_below_threshold_no_alert(client, monkeypatch):
    """环比 40% 低于 50% → 不提示。"""
    freeze(monkeypatch, datetime(2026, 11, 30, 12, 0, 0))
    add_expense(client, "100.00", "餐饮", "2026-10-10T12:00:00")
    add_expense(client, "140.00", "餐饮", "2026-11-10T12:00:00")

    body = get_alerts(client, month="2026-11").json()
    assert body["count"] == 0
    assert body["alerts"] == []


def test_yoy_spike_triggers(client, monkeypatch):
    """同比 60% 且无环比基数 → 只触发同比。"""
    freeze(monkeypatch, datetime(2026, 11, 30, 12, 0, 0))
    add_expense(client, "100.00", "餐饮", "2025-11-10T12:00:00")
    add_expense(client, "160.00", "餐饮", "2026-11-10T12:00:00")

    body = get_alerts(client, month="2026-11").json()
    alert = body["alerts"][0]
    assert alert["mom_amount"] is None
    assert alert["mom_change_rate"] is None
    assert alert["yoy_amount"] == "100.00"
    assert alert["yoy_change_rate"] == 0.6
    assert alert["triggers"] == ["yoy"]
    assert "较去年同期" in alert["message"]


def test_both_dimensions_trigger(client, monkeypatch):
    """环比、同比都超过 50% → 两个维度都标记。"""
    freeze(monkeypatch, datetime(2026, 11, 30, 12, 0, 0))
    add_expense(client, "100.00", "餐饮", "2026-10-10T12:00:00")
    add_expense(client, "100.00", "餐饮", "2025-11-10T12:00:00")
    add_expense(client, "300.00", "餐饮", "2026-11-10T12:00:00")

    body = get_alerts(client, month="2026-11").json()
    alert = body["alerts"][0]
    assert alert["mom_change_rate"] == 2.0
    assert alert["yoy_change_rate"] == 2.0
    assert alert["triggers"] == ["mom", "yoy"]
    assert "较上月同期" in alert["message"]
    assert "较去年同期" in alert["message"]


def test_zero_base_not_alerted(client, monkeypatch):
    """基期为 0 无法计算增长率，不提示（避免第一月全部报警）。"""
    freeze(monkeypatch, datetime(2026, 11, 30, 12, 0, 0))
    add_expense(client, "500.00", "医疗", "2026-11-10T12:00:00")

    body = get_alerts(client, month="2026-11").json()
    assert body["count"] == 0


def test_compare_same_period_only(client, monkeypatch):
    """只和上月 1~N 日比较，不把上月后半月算进基期。"""
    freeze(monkeypatch, datetime(2026, 11, 10, 12, 0, 0))
    add_expense(client, "100.00", "购物", "2026-10-05T12:00:00")
    add_expense(client, "1000.00", "购物", "2026-10-20T12:00:00")
    add_expense(client, "160.00", "购物", "2026-11-03T12:00:00")

    body = get_alerts(client, month="2026-11").json()
    alert = body["alerts"][0]
    assert alert["mom_amount"] == "100.00"
    assert alert["mom_change_rate"] == 0.6
    assert body["mom_range"]["end"] == "2026-10-10T23:59:59"


def test_past_month_uses_full_month(client, monkeypatch):
    """查询历史月份时按整月比较，范围回显为整月。"""
    freeze(monkeypatch, datetime(2026, 12, 5, 12, 0, 0))
    add_expense(client, "100.00", "教育", "2026-09-10T12:00:00")
    add_expense(client, "200.00", "教育", "2026-10-10T12:00:00")

    body = get_alerts(client, month="2026-10").json()
    assert body["current_range"]["end"] == "2026-10-31T23:59:59"
    assert body["mom_range"]["end"] == "2026-09-30T23:59:59"
    assert body["alerts"][0]["mom_change_rate"] == 1.0


def test_short_previous_month_clamped(client, monkeypatch):
    """上月天数不足时基期取月末，不会出现非法日期。"""
    freeze(monkeypatch, datetime(2026, 3, 31, 12, 0, 0))
    add_expense(client, "100.00", "娱乐", "2026-02-10T12:00:00")
    add_expense(client, "160.00", "娱乐", "2026-03-10T12:00:00")

    body = get_alerts(client, month="2026-03").json()
    assert body["mom_range"]["end"] == "2026-02-28T23:59:59"
    assert body["alerts"][0]["mom_change_rate"] == 0.6


def test_threshold_parameter(client, monkeypatch):
    """threshold 可调：0.6 的涨幅在 0.7 阈值下不提示。"""
    freeze(monkeypatch, datetime(2026, 11, 30, 12, 0, 0))
    add_expense(client, "100.00", "餐饮", "2026-10-10T12:00:00")
    add_expense(client, "160.00", "餐饮", "2026-11-10T12:00:00")

    assert get_alerts(client, month="2026-11", threshold=0.7).json()["count"] == 0
    assert get_alerts(client, month="2026-11", threshold=0.5).json()["count"] == 1


def test_invalid_month_format(client):
    """月份格式非法 → 422，字段定位到 query.month。"""
    response = get_alerts(client, month="2026-13")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert any(error["field"] == "query.month" for error in body["errors"])


def test_default_month_and_empty(client, monkeypatch):
    """不传 month 用当前月；没有数据时返回空列表而不是报错。"""
    freeze(monkeypatch, datetime(2026, 11, 15, 12, 0, 0))
    body = get_alerts(client).json()
    assert body["month"] == "2026-11"
    assert body["count"] == 0
    assert body["alerts"] == []
