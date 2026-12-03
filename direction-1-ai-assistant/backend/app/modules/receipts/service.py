"""小票 OCR 业务层：图片落盘、文本结构化解析与待确认账目组装。

视觉识别由 ``vision.py`` 封装为文本行；本层把文本行（可选叠加文本大模型）
结构化拆成待确认账目。金额优先取商品行行尾金额，识别不到时用小票合计总额兜底。
"""

import logging
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Optional

from app.common.categories import CATEGORIES
from app.core.exceptions import AppException
from app.core.llm import LlmClient
from app.modules.receipts.vision import VisionClient

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_SIZE = 10 * 1024 * 1024  # 10MB，与契约一致
UPLOAD_ROOT = Path("data/uploads")

TWO_PLACES = Decimal("0.01")

TIME_RE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}))?")
# 行尾金额：允许千分位逗号、负号、两位小数；把商品名留在前面分组
LINE_TAIL_MONEY_RE = re.compile(
    r"^\s*(?P<name>.*?)\s*(?P<amount>-?\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?)\s*$"
)
# 任意位置提取一个金额（合计行 / 兜底用）
ANY_MONEY_RE = re.compile(r"-?\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?")
QTY_RE = re.compile(r"^[×xX]\s*(\d+)$")

# 合计 / 金额类行，不作为商品名
TOTAL_KEYWORDS = ("合计", "应付", "实付", "优惠", "金额", "总计", "小计",
                  "总额", "找零", "折扣", "减免", "积分", "数量")

# 类别关键词 → 固定类别（规则兜底；口径与 common/categories.CATEGORIES 一致）
CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("餐饮", ("饭", "餐", "面", "米", "奶茶", "咖啡", "喝", "吃", "早餐",
              "午饭", "晚饭", "夜宵", "火锅", "烧烤", "水果", "鸡", "肉", "菜",
              "饮料", "啤酒", "奶")),
    ("交通", ("地铁", "公交", "打车", "出租", "高铁", "火车", "加油", "停车",
              "骑行", "单车", "车票", "滴滴", "高速")),
    ("购物", ("超市", "买", "衣服", "鞋", "用品", "日用品", "百货", "万家",
              "便利店", "超市")),
    ("娱乐", ("电影", "游戏", "KTV", "唱", "歌", "游玩", "门票", "娱乐")),
    ("居住", ("房租", "水电", "物业", "燃气", "水费", "电费", "宽带")),
    ("医疗", ("药", "医院", "看病", "挂号", "体检", "医疗")),
    ("教育", ("书", "课", "学费", "培训", "文具", "教育")),
)

# 无金额的头部 / 尾部噪音行关键词，不作为商品入账
NOISE_KEYWORDS = ("电话", "地址", "欢迎", "光临", "收银", "单号", "流水", "会员",
                  "积分", "门店", "连锁", "有限", "公司", "热线", "Tel", "tel",
                  "小票", "抬头", "店员", "收款员", "备注", "谢谢", "惠顾")


def _format_amount(value: Decimal) -> str:
    return str(value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP))


def _to_decimal(text: str | None) -> Optional[Decimal]:
    if text is None:
        return None
    match = ANY_MONEY_RE.search(str(text))
    if not match:
        return None
    try:
        value = Decimal(match.group().replace(",", ""))
        return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ArithmeticError):
        return None


def _guess_category(text: str) -> Optional[str]:
    """按关键词命中固定类别；未命中返回 None。"""
    for category, keywords in CATEGORY_KEYWORDS:
        if any(k in text for k in keywords):
            return category
    return None


def _is_store_header(text: str) -> bool:
    """判断是否为门店抬头（无金额的店名行），不作为商品入账。"""
    if not text:
        return False
    suffixes = ("超市", "便利店", "百货", "商场", "购物中心", "商店", "门店", "分店")
    return any(text.endswith(s) for s in suffixes)


def _parse_time(lines: list[str]) -> datetime | None:
    """从小票文本行提取日期时间；识别不出返回 None。"""
    for line in lines:
        match = TIME_RE.search(line)
        if match:
            date_part = match.group(1)
            time_part = match.group(2) or "12:00"
            try:
                return datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H:%M")
            except ValueError:
                continue
    return None


class ReceiptService:
    """小票识别业务层。"""

    def __init__(self, vision: VisionClient | None = None,
                 llm: LlmClient | None = None) -> None:
        self.vision = vision or VisionClient()
        self.llm = llm or LlmClient()

    def recognize(self, content: bytes, filename: str) -> dict:
        # 1. 校验类型与大小
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise AppException(
                code="BAD_REQUEST",
                message="仅支持 jpg / jpeg / png / webp 格式的小票图片",
                status_code=400,
            )
        if len(content) > MAX_SIZE:
            raise AppException(
                code="BAD_REQUEST",
                message="图片大小不能超过 10MB",
                status_code=400,
            )

        # 2. 图片落盘到 data/uploads/YYYYMMDD/，路径写相对路径
        image_path = self._save_upload(content, filename, ext)

        # 3. 调视觉模型取文本行（未配置 / 未接入时抛 503）
        lines = self.vision.recognize_lines(content, filename)
        raw_text = "\n".join(line for line in lines if line.strip())

        # 4. 结构化：优先文本大模型，失败 / 为空回退规则解析
        spent_at = _parse_time(lines)
        items, warnings = self._structured_items(raw_text, lines, spent_at)

        if not items:
            warnings.append("未能从小票识别出可入账的商品或金额，请手动录入")

        return {
            "image_path": image_path,
            "raw_text": raw_text,
            "items": items,
            "warnings": warnings,
        }

    def _save_upload(self, content: bytes, filename: str, ext: str) -> str:
        """保存图片并返回 data/uploads/ 下的相对路径；文件名做防穿越清洗。"""
        safe_name = Path(filename).name.replace("/", "_").replace("\\", "_")
        day_dir = UPLOAD_ROOT / datetime.now().strftime("%Y%m%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%H%M%S%f")
        dest = day_dir / f"{stamp}_{safe_name}"
        dest.write_bytes(content)
        return dest.as_posix()

    # ── 大模型结构化 ──────────────────────────────────────────────

    def _structured_items(
        self, raw_text: str, lines: list[str], spent_at: datetime | None
    ) -> tuple[list[dict], list[str]]:
        """优先 LLM 结构化，失败或无有效条目时回退规则解析。"""
        warnings: list[str] = []

        llm_items: list[dict] = []
        if self.llm.is_configured:
            llm_result = self.llm.parse_receipt(raw_text)
            llm_items = self._coerce_llm_items(llm_result, spent_at)

        if llm_items:
            return llm_items, warnings

        return self._rule_parse_items(lines, spent_at, warnings)

    def _coerce_llm_items(
        self, result: dict[str, Any] | None, spent_at: datetime | None
    ) -> list[dict]:
        """把 LLM 返回的 items 规整为契约条目；无效返回空列表。"""
        if not isinstance(result, dict):
            return []
        raw_items = result.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            return []

        items: list[dict] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            amount = _to_decimal(str(raw.get("amount")))
            note = str(raw.get("name") or raw.get("note") or "").strip()[:255]
            category = raw.get("category")
            category = str(category).strip() if category else None
            if category not in CATEGORIES:
                category = _guess_category(note)
            if amount is None and not note:
                continue
            items.append(
                {
                    "amount": _format_amount(amount) if amount is not None else None,
                    "category": category,
                    "spent_at": spent_at,
                    "note": note or None,
                    "source": "ocr",
                    "confidence": 0.9,
                }
            )
        return items

    # ── 规则结构化兜底 ──────────────────────────────────────────────

    def _rule_parse_items(
        self, lines: list[str], spent_at: datetime | None,
        warnings: list[str],
    ) -> tuple[list[dict], list[str]]:
        """把文本行拆成待确认账目；金额取商品行行尾金额，合计总额兜底。"""
        cleaned = [line.strip() for line in lines if line.strip()]

        current: dict | None = None
        parsed: list[dict] = []
        total_amount: Decimal | None = None

        for line in cleaned:
            # 日期 / 时间行：不作为商品
            if TIME_RE.search(line) and not re.search(r"[一-龥]", line.split(":", 1)[0]):
                continue

            # 电话 / 地址 / 单号 / 会员等噪音行：无论是否带数字都不入账
            if any(k in line for k in NOISE_KEYWORDS):
                continue

            # 合计 / 优惠 / 找零等行：只提取正数总额，不作为商品
            if any(k in line for k in TOTAL_KEYWORDS):
                amount = _to_decimal(line)
                if amount is not None and amount > 0:
                    total_amount = amount
                continue

            qty = QTY_RE.match(line)
            if qty and current is not None:
                current["quantity"] = int(qty.group(1))
                continue

            match = LINE_TAIL_MONEY_RE.match(line)
            if match:
                name = match.group("name").strip(" ￥¥:：")
                amount = _to_decimal(match.group("amount"))
                # 去掉日期 / 纯编号误判：名称为空且金额像编号时跳过
                if name and TIME_RE.search(name):
                    continue
                # 门店抬头类无金额行跳过
                if amount is None and _is_store_header(name):
                    continue
                current = {"name": name, "amount": amount}
                parsed.append(current)
            else:
                # 纯文本门店抬头 / 续行：门店抬头跳过，否则挂到当前商品名
                if _is_store_header(line):
                    continue
                if current is not None and not current.get("name"):
                    current["name"] = line[:255]
                else:
                    current = {"name": line, "amount": None}
                    parsed.append(current)

        # 组装契约条目
        result: list[dict] = []
        for item in parsed:
            name = item.get("name")
            amount = item.get("amount")
            category = _guess_category(name or "")
            result.append(
                {
                    "amount": _format_amount(amount) if amount is not None else None,
                    "category": category,
                    "spent_at": spent_at,
                    "note": name or None,
                    "source": "ocr",
                    "confidence": 0.8,
                }
            )

        # 商品行都没解析出金额，但小票有合计总额 → 用总额记一笔
        if not any(i["amount"] is not None for i in result) and total_amount is not None:
            result = [
                {
                    "amount": _format_amount(total_amount),
                    "category": None,
                    "spent_at": spent_at,
                    "note": None,
                    "source": "ocr",
                    "confidence": 0.75,
                }
            ]

        if result and any(i["amount"] is None for i in result):
            warnings.append("部分商品金额未能识别，请在确认卡片中补填")

        return result, warnings
