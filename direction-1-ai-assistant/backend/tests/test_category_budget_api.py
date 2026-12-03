"""分类月度预算接口回归测试。"""

import pytest

from app.modules.budget.models import CategoryBudget

BASE = "/api/v1"


def add_expense(client, amount, spent_at, category="餐饮"):
    response = client.post(
        f"{BASE}/expenses",
        json={"amount": amount, "category": category, "spent_at": spent_at},
    )
    assert response.status_code == 201
    return response.json()


def set_category_budget(client, month, category, amount):
    return client.put(
        f"{BASE}/budgets/{month}/categories/{category}",
        json={"amount": amount},
    )


def test_set_and_get_category_budget(client):
    """设置分类预算后，查询应返回金额、支出和正常状态。"""
    response = set_category_budget(client, "2026-11", "餐饮", "300.00")
    assert response.status_code == 200
    body = response.json()
    assert body["month"] == "2026-11"
    assert body["category"] == "餐饮"
    assert body["amount"] == "300.00"
    assert body["spent"] == "0.00"
    assert body["remaining"] == "300.00"
    assert body["usage_percent"] == 0.0
    assert body["status"] == "normal"

    detail = client.get(f"{BASE}/budgets/2026-11/categories/餐饮")
    assert detail.status_code == 200
    assert detail.json()["amount"] == "300.00"


def test_repeat_set_updates_same_category(client):
    """同月同类别重复设置应更新金额，而不是新增记录。"""
    set_category_budget(client, "2026-11", "餐饮", "300.00")
    response = set_category_budget(client, "2026-11", "餐饮", "400.00")
    assert response.status_code == 200
    assert response.json()["amount"] == "400.00"


def test_list_returns_only_set_categories(client):
    """列表只返回已设置的分类，并按类别排序。"""
    set_category_budget(client, "2026-11", "餐饮", "300.00")
    set_category_budget(client, "2026-11", "交通", "200.00")

    response = client.get(f"{BASE}/budgets/2026-11/categories")
    assert response.status_code == 200
    body = response.json()
    assert body["month"] == "2026-11"
    assert {item["category"] for item in body["items"]} == {"餐饮", "交通"}
    assert len(body["items"]) == 2


def test_unset_category_returns_404(client):
    """未设置分类预算时，查询和删除都返回 404。"""
    assert client.get(
        f"{BASE}/budgets/2099-01/categories/餐饮").status_code == 404
    assert client.delete(
        f"{BASE}/budgets/2099-01/categories/餐饮").status_code == 404


def test_invalid_category_returns_400_without_dirty_row(client, db_session):
    """类别必须来自固定列表，非法类别不能写库。"""
    response = set_category_budget(client, "2026-11", "宠物", "100.00")
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_REQUEST"
    assert db_session.query(CategoryBudget).count() == 0


@pytest.mark.parametrize(
    "month",
    ["2026-13", "2026-00", "2026-1", "abc", "0000-01", "3000-01"],
)
def test_invalid_month_returns_422(client, month):
    """月份必须是补零的 YYYY-MM。"""
    assert set_category_budget(
        client, month, "餐饮", "100.00").status_code == 422


@pytest.mark.parametrize("amount", ["0", "-1", "1.234"])
def test_invalid_amount_returns_422(client, amount):
    """分类预算金额必须大于 0，且最多两位小数。"""
    assert set_category_budget(
        client, "2026-11", "餐饮", amount).status_code == 422


def test_extra_field_rejected(client):
    """严格模式：未定义字段不能被静默忽略。"""
    response = client.put(
        f"{BASE}/budgets/2026-11/categories/餐饮",
        json={"amount": "100.00", "total_budget_cents": 10000},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("budget", "expected_status"),
    [
        ("200.00", "normal"),    # 50%
        ("125.00", "warning"),   # 80%
        ("100.00", "warning"),   # 100%
        ("99.99", "exceeded"),   # 100.01%
    ],
)
def test_status_thresholds(client, budget, expected_status):
    """验证分类预算 80% 预警和 100% 超支的分界。"""
    add_expense(client, "100.00", "2026-11-15T12:00:00", "餐饮")
    body = set_category_budget(
        client, "2026-11", "餐饮", budget).json()
    assert body["spent"] == "100.00"
    assert body["status"] == expected_status


def test_category_expense_isolation(client):
    """不同类别的支出不能互相影响。"""
    add_expense(client, "100.00", "2026-11-10T08:00:00", "餐饮")
    add_expense(client, "50.00", "2026-11-10T09:00:00", "交通")

    food = set_category_budget(client, "2026-11", "餐饮", "300.00").json()
    transport = set_category_budget(client, "2026-11", "交通", "200.00").json()
    assert food["spent"] == "100.00"
    assert transport["spent"] == "50.00"
    assert food["remaining"] == "200.00"
    assert transport["remaining"] == "150.00"


def test_total_and_category_budget_coexist(client):
    """总预算和分类预算互相独立，可以同时设置。"""
    add_expense(client, "100.00", "2026-11-10T08:00:00", "餐饮")

    total = client.put(
        f"{BASE}/budgets/2026-11", json={"amount": "500.00"})
    assert total.status_code == 200
    category = set_category_budget(client, "2026-11", "餐饮", "300.00")
    assert category.status_code == 200

    assert total.json()["spent"] == "100.00"
    assert category.json()["spent"] == "100.00"
    assert total.json()["amount"] == "500.00"
    assert category.json()["amount"] == "300.00"


def test_delete_category_budget(client):
    """已设置的分类预算可以取消，取消后查询返回 404。"""
    assert set_category_budget(
        client, "2026-11", "餐饮", "300.00").status_code == 200
    assert client.delete(
        f"{BASE}/budgets/2026-11/categories/餐饮").status_code == 204
    assert client.get(
        f"{BASE}/budgets/2026-11/categories/餐饮").status_code == 404
    assert client.get(
        f"{BASE}/budgets/2026-11/categories").json()["items"] == []


def test_category_month_boundary(client):
    """月末 23:59:59 计入当月，次日 00:00 计入下月。"""
    add_expense(client, "10.00", "2026-11-30T23:59:59", "餐饮")
    add_expense(client, "20.00", "2026-12-01T00:00:00", "餐饮")

    november = set_category_budget(
        client, "2026-11", "餐饮", "100.00").json()
    december = set_category_budget(
        client, "2026-12", "餐饮", "100.00").json()
    assert november["spent"] == "10.00"
    assert december["spent"] == "20.00"


def test_decimal_sum_without_float_error(client):
    """分类支出 0.10 + 0.20 必须得到 0.30。"""
    add_expense(client, "0.10", "2026-11-10T08:00:00", "餐饮")
    add_expense(client, "0.20", "2026-11-10T09:00:00", "餐饮")
    body = set_category_budget(client, "2026-11", "餐饮", "1.00").json()
    assert body["spent"] == "0.30"
    assert body["remaining"] == "0.70"
