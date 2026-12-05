"""异常支出接口回归测试。"""

BASE = "/api/v1"
DEC = {"start": "2026-12-01", "end": "2026-12-31"}


def add_expense(client, amount, category="餐饮", spent_at="2026-12-10T12:00:00"):
    response = client.post(
        f"{BASE}/expenses",
        json={"amount": amount, "category": category, "spent_at": spent_at},
    )
    assert response.status_code == 201, response.text
    return response.json()


def set_category_budget(client, category, amount, month="2026-12"):
    response = client.put(
        f"{BASE}/budgets/{month}/categories/{category}",
        json={"amount": amount},
    )
    assert response.status_code == 200, response.text
    return response.json()


def get_anomalies(client, **params):
    query = {**DEC, **params}
    return client.get(f"{BASE}/anomalies", params=query)


def test_auto_detection_threshold(client):
    """刚好 80% 不触发，超过 80% 才触发。"""
    set_category_budget(client, "餐饮", "100.00")
    add_expense(client, "80.00")
    add_expense(client, "80.01")

    body = get_anomalies(client).json()
    assert body["total"] == 1
    assert body["auto_count"] == 1
    assert body["manual_count"] == 0
    assert body["items"][0]["amount"] == "80.01"
    assert body["items"][0]["anomaly_source"] == "auto"
    assert "80%" in body["items"][0]["anomaly_reason"]


def test_no_category_budget_does_not_trigger(client):
    """没有分类预算时不自动标记。"""
    add_expense(client, "999.00")
    body = get_anomalies(client).json()
    assert body["total"] == 0


def test_settings_disable_auto_detection(client):
    """关闭自动检测后只剩人工标记。"""
    set_category_budget(client, "餐饮", "100.00")
    expense = add_expense(client, "90.00")
    assert client.put(
        f"{BASE}/anomalies/settings",
        json={"auto_detect_enabled": False},
    ).status_code == 200

    assert get_anomalies(client).json()["total"] == 0
    assert client.post(
        f"{BASE}/anomalies/{expense['id']}",
        json={"reason": "人工确认异常"},
    ).status_code == 200
    body = get_anomalies(client).json()
    assert body["total"] == 1
    assert body["manual_count"] == 1
    assert body["items"][0]["anomaly_source"] == "manual"


def test_manual_mark_and_unmark(client):
    """手动标记与取消标记。"""
    expense = add_expense(client, "50.00")
    marked = client.post(
        f"{BASE}/anomalies/{expense['id']}",
        json={"reason": "可疑支出"},
    )
    assert marked.status_code == 200
    assert marked.json()["anomaly_source"] == "manual"
    assert marked.json()["anomaly_reason"] == "可疑支出"

    body = get_anomalies(client).json()
    assert body["manual_count"] == 1
    assert body["items"][0]["note"] is None

    assert client.delete(
        f"{BASE}/anomalies/{expense['id']}").status_code == 204
    assert get_anomalies(client).json()["total"] == 0
    assert client.delete(
        f"{BASE}/anomalies/{expense['id']}").status_code == 404


def test_manual_mark_without_reason_uses_default(client):
    """不传原因时使用默认文案。"""
    expense = add_expense(client, "66.00")
    response = client.post(
        f"{BASE}/anomalies/{expense['id']}", json={})
    assert response.status_code == 200
    assert response.json()["anomaly_reason"].startswith("手动标记异常")


def test_manual_overrides_auto(client):
    """自动异常被人工标记后按人工来源展示。"""
    set_category_budget(client, "餐饮", "100.00")
    expense = add_expense(client, "90.00")
    assert get_anomalies(client).json()["auto_count"] == 1

    assert client.post(
        f"{BASE}/anomalies/{expense['id']}",
        json={"reason": "人工确认"},
    ).status_code == 200
    body = get_anomalies(client).json()
    assert body["manual_count"] == 1
    assert body["auto_count"] == 0
    assert body["items"][0]["anomaly_source"] == "manual"


def test_unmark_manual_that_also_triggers_auto_stays_hidden(client):
    """人工标记同时满足自动规则时，取消后不应立刻以自动异常重新出现。"""
    set_category_budget(client, "餐饮", "100.00")
    expense = add_expense(client, "90.00")
    assert client.post(
        f"{BASE}/anomalies/{expense['id']}", json={"reason": "人工确认"}
    ).status_code == 200

    assert client.delete(
        f"{BASE}/anomalies/{expense['id']}").status_code == 204
    assert get_anomalies(client).json()["total"] == 0
    assert client.delete(
        f"{BASE}/anomalies/{expense['id']}").status_code == 404


def test_auto_anomaly_can_be_dismissed(client):
    """自动异常取消后写入忽略记录，不再出现。"""
    set_category_budget(client, "餐饮", "100.00")
    expense = add_expense(client, "90.00")
    assert get_anomalies(client).json()["auto_count"] == 1

    assert client.delete(
        f"{BASE}/anomalies/{expense['id']}").status_code == 204
    assert get_anomalies(client).json()["total"] == 0
    assert client.delete(
        f"{BASE}/anomalies/{expense['id']}").status_code == 404


def test_settings_default_and_update(client):
    """设置默认开启，可关闭并持久化。"""
    default = client.get(f"{BASE}/anomalies/settings")
    assert default.status_code == 200
    assert default.json()["auto_detect_enabled"] is True

    updated = client.put(
        f"{BASE}/anomalies/settings",
        json={"auto_detect_enabled": False},
    )
    assert updated.status_code == 200
    assert updated.json()["auto_detect_enabled"] is False
    assert client.get(
        f"{BASE}/anomalies/settings").json()["auto_detect_enabled"] is False


def test_range_and_pagination(client):
    """按时间范围过滤，并支持 limit/offset。"""
    set_category_budget(client, "餐饮", "100.00")
    set_category_budget(client, "餐饮", "100.00", month="2026-11")
    add_expense(client, "90.00", spent_at="2026-11-10T12:00:00")
    add_expense(client, "90.00", spent_at="2026-12-10T12:00:00")
    add_expense(client, "90.00", spent_at="2026-12-11T12:00:00")

    body = get_anomalies(client).json()
    assert body["total"] == 2
    page = get_anomalies(client, limit=1, offset=1).json()
    assert page["total"] == 2
    assert len(page["items"]) == 1


def test_invalid_range_rejected(client):
    """开始时间晚于结束时间返回 400。"""
    assert client.get(
        f"{BASE}/anomalies",
        params={"start": "2026-12-31", "end": "2026-12-01"},
    ).status_code == 400


def test_invalid_expense_and_extra_fields(client):
    """不存在账目返回 404，多余字段返回 422。"""
    assert client.post(
        f"{BASE}/anomalies/999", json={}).status_code == 404
    assert client.delete(f"{BASE}/anomalies/999").status_code == 404
    assert client.put(
        f"{BASE}/anomalies/settings",
        json={"auto_detect_enabled": True, "foo": 1},
    ).status_code == 422
    expense = add_expense(client, "10.00")
    assert client.post(
        f"{BASE}/anomalies/{expense['id']}",
        json={"reason": "x", "foo": 1},
    ).status_code == 422
