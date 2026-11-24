"""生成 DataPilot 样例业务库数据 data/seed.sql。

纯标准库实现，random.Random(42) 固定种子，重复运行输出完全一致。
用法：python data/generate_seed.py

数据覆盖 2026-08-01 至 2026-11-23，埋入的归因分析故事：
- 华东 2026-10 GMV 环比 9 月下降约 20%-30%，其他地区持平或上涨（国庆秒杀 10-01 至 10-07 拉动）；
- 根因 (a)：华东仓数码类目销量前 3 的商品在 2026-10-08 至 2026-10-26 库存为 0；
- 根因 (b)：华东 APP 渠道 10 月访客数比 9 月下降约 35%，APP 订单随之下降；
- 干扰项：华西服饰 10 月因"质量问题"退款明显增多，但华西 GMV 不降；
- 11-01 至 11-11 全国"双11预售"，11 月 GMV 上涨。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

SEED = 42
START_DATE = date(2026, 8, 1)
END_DATE = date(2026, 11, 23)
OUTPUT_PATH = Path(__file__).resolve().parent / "seed.sql"
BATCH_SIZE = 1000
CENT = Decimal("0.01")

REGIONS = ["华东", "华南", "华北", "华西"]
REGION_WEIGHTS = [0.32, 0.26, 0.24, 0.18]
CHANNELS = ["APP", "小程序", "PC官网", "直播"]
CHANNEL_TRAFFIC_SHARE = [0.40, 0.27, 0.15, 0.18]
CHANNEL_CONVERSION = [0.034, 0.030, 0.020, 0.042]
CHANNEL_PV_RANGE = [(4.0, 6.5), (2.5, 4.0), (3.0, 5.0), (1.8, 3.0)]
BASE_DAILY_VISITORS = 1150

HUADONG = 1
WEST = 4
APP = 1
DIGITAL = "数码"
CLOTHING = "服饰"

# 每个类目 10 个商品：(名称, 标准单价, 热度权重)。数码前 3 个是华东缺货的畅销品。
PRODUCT_CATALOG: dict[str, list[tuple[str, str, float]]] = {
    "数码": [
        ("降噪蓝牙耳机", "399.00", 12.0),
        ("智能手表", "899.00", 10.0),
        ("智能手环", "249.00", 9.0),
        ("平板电脑", "1599.00", 0.5),
        ("机械键盘", "399.00", 1.8),
        ("无线鼠标", "99.00", 2.2),
        ("移动电源", "129.00", 2.4),
        ("蓝牙音箱", "299.00", 1.6),
        ("运动相机", "999.00", 0.5),
        ("电子阅读器", "599.00", 1.2),
    ],
    "家居": [
        ("四件套床品", "299.00", 6.0),
        ("记忆棉枕头", "159.00", 7.0),
        ("超声波加湿器", "189.00", 5.0),
        ("空气净化器", "499.00", 2.5),
        ("收纳箱三件套", "79.00", 6.5),
        ("不粘锅套装", "259.00", 4.0),
        ("落地台灯", "219.00", 2.5),
        ("珊瑚绒毛毯", "129.00", 4.5),
        ("香薰蜡烛", "59.00", 3.5),
        ("电动拖把", "399.00", 2.5),
    ],
    "服饰": [
        ("休闲卫衣", "199.00", 7.0),
        ("直筒牛仔裤", "229.00", 6.5),
        ("纯棉T恤", "79.00", 8.0),
        ("轻薄羽绒服", "399.00", 4.0),
        ("运动跑鞋", "329.00", 4.5),
        ("羊毛针织衫", "259.00", 3.5),
        ("商务衬衫", "189.00", 3.5),
        ("休闲运动裤", "149.00", 4.0),
        ("帆布双肩包", "169.00", 3.0),
        ("羊绒围巾", "259.00", 2.0),
    ],
    "食品": [
        ("坚果礼盒", "129.00", 7.0),
        ("有机大米5kg", "69.00", 6.0),
        ("挂耳咖啡30包", "89.00", 6.5),
        ("进口牛奶整箱", "79.00", 6.0),
        ("五常鲜米面礼包", "159.00", 2.5),
        ("手工牛肉干", "59.00", 5.0),
        ("精品茶叶礼盒", "199.00", 3.0),
        ("每日混合果仁", "99.00", 5.5),
        ("黑芝麻丸", "39.00", 4.0),
        ("阳澄湖大闸蟹券", "239.00", 2.5),
    ],
}
CATEGORY_ITEM_WEIGHTS = {"数码": 0.24, "家居": 0.23, "服饰": 0.27, "食品": 0.26}
CATEGORY_QTY_CHOICES = {
    "数码": ([1, 2], [0.95, 0.05]),
    "家居": ([1, 2], [0.80, 0.20]),
    "服饰": ([1, 2, 3], [0.70, 0.25, 0.05]),
    "食品": ([1, 2, 3, 4], [0.45, 0.30, 0.15, 0.10]),
}
STOCKOUT_ABANDON_RATE = 0.8
# 华东用户更偏好数码
REGION_CATEGORY_TILT = {1: {"数码": 1.3}}
ITEMS_PER_ORDER = ([1, 2, 3], [0.55, 0.30, 0.15])


@dataclass
class Promotion:
    id: int
    name: str
    promo_type: str
    discount_rate: Decimal
    region_id: int | None
    start: date
    end: date
    traffic_boost: float
    conversion_boost: float
    join_rate: float


PROMOTIONS = [
    Promotion(1, "华南夏日会员日", "折扣", Decimal("0.90"), 2, date(2026, 8, 8), date(2026, 8, 10), 1.15, 1.15, 0.6),
    Promotion(2, "华北开学季满减", "满减", Decimal("0.92"), 3, date(2026, 8, 25), date(2026, 8, 31), 1.10, 1.10, 0.5),
    Promotion(3, "中秋满减", "满减", Decimal("0.95"), None, date(2026, 9, 23), date(2026, 9, 26), 1.10, 1.10, 0.5),
    Promotion(4, "国庆秒杀", "秒杀", Decimal("0.80"), None, date(2026, 10, 1), date(2026, 10, 7), 1.45, 1.25, 0.75),
    Promotion(5, "华西周年庆", "折扣", Decimal("0.88"), 4, date(2026, 11, 15), date(2026, 11, 17), 1.15, 1.15, 0.6),
    Promotion(6, "双11预售", "折扣", Decimal("0.85"), None, date(2026, 11, 1), date(2026, 11, 11), 1.70, 1.40, 0.8),
]

STOCKOUT_PRODUCTS = [1, 2, 3]
STOCKOUT_START = date(2026, 10, 8)
STOCKOUT_END = date(2026, 10, 26)
HUADONG_APP_OCT_FACTOR = 0.56

REFUND_REASONS = (["质量问题", "不想要了", "发货慢", "描述不符"], [0.22, 0.38, 0.20, 0.20])
CANCEL_RATE = 0.04
BASE_REFUND_RATE = 0.045
WEST_CLOTHING_OCT_REFUND_RATE = 0.24

SURNAMES = "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史黎贺顾毛郝龚邵万钱覃武戴孔汤庞樊兰殷施陶洪翟安颜倪严牛温芦季俞章鲁葛伍申尤毕聂柴焦向柳邢岳齐沿梅莫庄辛管祝左涂谷祁时舒耿牟卜路詹关苗凌费纪靳盛童欧甄项曲成游阳裴席卫查屈鲍位覃霍翁隋植甘景薄单包司柏宁柯阮桂闵"
GIVEN_CHARS = "伟芳娜敏静丽强磊军洋勇艳杰娟涛明超秀霞平刚桂英华玉萍红鹏辉建文波宁欣怡晨雪婷宇浩然子轩梓涵一诺思远佳琪雨萱博文俊杰嘉怡欣妍"


@dataclass
class OrderRow:
    id: int
    user_id: int
    region_id: int
    channel_id: int
    promotion_id: int | None
    order_date: date
    total_amount: Decimal
    status: str
    items: list[tuple[int, int, Decimal]] = field(default_factory=list)


def _dates() -> list[date]:
    days = (END_DATE - START_DATE).days + 1
    return [START_DATE + timedelta(days=i) for i in range(days)]


def _stochastic_round(rng: random.Random, expected: float) -> int:
    # 只做随机取整而不用泊松抽样：样本量小，泊松噪声会盖过埋入的环比信号
    base = math.floor(expected)
    return base + (1 if rng.random() < expected - base else 0)


def _active_promotion(day: date, region_id: int) -> Promotion | None:
    for promo in PROMOTIONS:
        if promo.start <= day <= promo.end and promo.region_id in (None, region_id):
            return promo
    return None


def _sql_value(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, date):
        return f"'{value.isoformat()}'"
    return "'" + str(value).replace("'", "''") + "'"


def _insert_statements(table: str, columns: list[str], rows: list[tuple]) -> list[str]:
    statements = []
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        values = ",\n".join("    (" + ", ".join(_sql_value(v) for v in row) + ")" for row in batch)
        statements.append(f"INSERT INTO {table} ({', '.join(columns)}) VALUES\n{values};")
    return statements


def build_products() -> list[tuple[int, str, str, Decimal, float]]:
    products = []
    pid = 1
    for category, entries in PRODUCT_CATALOG.items():
        for name, price, weight in entries:
            products.append((pid, name, category, Decimal(price), weight))
            pid += 1
    return products


def build_users(rng: random.Random) -> list[tuple[int, str, int, str, date]]:
    region_counts = [96, 78, 72, 54]
    old_start, old_end = date(2023, 1, 1), date(2026, 7, 31)
    old_span = (old_end - old_start).days
    new_span = (date(2026, 11, 15) - START_DATE).days
    used_names: set[str] = set()
    users = []
    uid = 1
    for region_id, count in enumerate(region_counts, start=1):
        for _ in range(count):
            while True:
                given = "".join(rng.choice(GIVEN_CHARS) for _ in range(rng.choice([1, 2, 2])))
                name = rng.choice(SURNAMES) + given
                if name not in used_names:
                    used_names.add(name)
                    break
            if rng.random() < 0.85:
                register = old_start + timedelta(days=rng.randint(0, old_span))
            else:
                register = START_DATE + timedelta(days=rng.randint(0, new_span))
            tenure_years = (END_DATE - register).days / 365
            gold = 0.04 + 0.05 * tenure_years
            silver = 0.18 + 0.06 * tenure_years
            roll = rng.random()
            level = "金卡" if roll < gold else ("银卡" if roll < gold + silver else "普通")
            users.append((uid, name, region_id, level, register))
            uid += 1
    return users


def generate() -> dict[str, list[tuple]]:
    rng = random.Random(SEED)
    days = _dates()
    products = build_products()
    users = build_users(rng)

    product_by_id = {p[0]: p for p in products}
    products_by_category: dict[str, list[tuple]] = {}
    for p in products:
        products_by_category.setdefault(p[2], []).append(p)
    categories = list(CATEGORY_ITEM_WEIGHTS)
    region_category_weights = {
        region_id: [CATEGORY_ITEM_WEIGHTS[c] * REGION_CATEGORY_TILT.get(region_id, {}).get(c, 1.0) for c in categories]
        for region_id in range(1, len(REGIONS) + 1)
    }

    level_weight = {"普通": 1.0, "银卡": 1.8, "金卡": 2.8}
    users_by_region: dict[int, list[tuple]] = {r: [] for r in range(1, len(REGIONS) + 1)}
    for u in users:
        users_by_region[u[2]].append(u)

    # 日均需求估算，用来设定每个仓的备货上限和补货点，保证非计划缺货日的期初库存不为 0
    avg_conversion = sum(s * c for s, c in zip(CHANNEL_TRAFFIC_SHARE, CHANNEL_CONVERSION))
    avg_items = sum(n * w for n, w in zip(*ITEMS_PER_ORDER))
    demand: dict[tuple[int, int], float] = {}
    for region_id, rw in enumerate(REGION_WEIGHTS, start=1):
        region_orders = BASE_DAILY_VISITORS * rw * avg_conversion
        for category, plist in products_by_category.items():
            total_w = sum(p[4] for p in plist)
            qty_values, qty_weights = CATEGORY_QTY_CHOICES[category]
            avg_qty = sum(q * w for q, w in zip(qty_values, qty_weights))
            for p in plist:
                demand[(p[0], region_id)] = (
                    region_orders * avg_items * CATEGORY_ITEM_WEIGHTS[category]
                    * REGION_CATEGORY_TILT.get(region_id, {}).get(category, 1.0) * p[4] / total_w * avg_qty
                )
    capacity = {key: max(40, math.ceil(d * 18 * rng.uniform(0.9, 1.3))) for key, d in demand.items()}
    reorder_point = {key: max(12, math.ceil(d * 6)) for key, d in demand.items()}
    stock = {key: capacity[key] for key in capacity}

    planned_zero: set[tuple[int, int, date]] = set()
    day = STOCKOUT_START
    while day <= STOCKOUT_END:
        for pid in STOCKOUT_PRODUCTS:
            planned_zero.add((pid, HUADONG, day))
        day += timedelta(days=1)
    # 少量零星缺货（避开华东 9-10 月和数码前 3），让库存表看起来更真实而不干扰归因故事
    incidents = 0
    while incidents < 8:
        pid = rng.randint(4, len(products))
        region_id = rng.randint(1, len(REGIONS))
        start = days[rng.randint(0, len(days) - 4)]
        if region_id == HUADONG and start.month in (9, 10, 11) and start <= date(2026, 11, 1):
            continue
        for offset in range(rng.randint(1, 3)):
            planned_zero.add((pid, region_id, start + timedelta(days=offset)))
        incidents += 1

    traffic_rows: list[tuple] = []
    inventory_rows: list[tuple] = []
    orders: list[OrderRow] = []
    order_id = 1
    item_id = 1

    for day_index, day in enumerate(days):
        out_of_stock: set[tuple[int, int]] = set()
        for (pid, region_id), qty in list(stock.items()):
            if (pid, region_id, day) in planned_zero:
                stock[(pid, region_id)] = 0
                out_of_stock.add((pid, region_id))
                opening = 0
            else:
                if qty < reorder_point[(pid, region_id)]:
                    qty = capacity[(pid, region_id)] + rng.randint(-5, 15)
                    stock[(pid, region_id)] = qty
                opening = qty
            inventory_rows.append((pid, region_id, day, opening))

        weekend = 1.22 if day.weekday() >= 5 else 1.0
        growth = 1.0 + 0.0012 * day_index
        for region_id, rw in enumerate(REGION_WEIGHTS, start=1):
            promo = _active_promotion(day, region_id)
            traffic_boost = promo.traffic_boost if promo else 1.0
            conversion_boost = promo.conversion_boost if promo else 1.0
            if day == date(2026, 11, 11):
                traffic_boost *= 1.6
                conversion_boost *= 1.2
            region_users = [u for u in users_by_region[region_id] if u[4] <= day]
            user_weights = [level_weight[u[3]] for u in region_users]

            for channel_id, share in enumerate(CHANNEL_TRAFFIC_SHARE, start=1):
                special = 1.0
                if region_id == HUADONG and channel_id == APP and day.month == 10:
                    special = HUADONG_APP_OCT_FACTOR
                visitors = round(
                    BASE_DAILY_VISITORS * rw * share * weekend * growth * traffic_boost * special
                    * rng.uniform(0.9, 1.1)
                )
                pv_low, pv_high = CHANNEL_PV_RANGE[channel_id - 1]
                page_views = round(visitors * rng.uniform(pv_low, pv_high))
                traffic_rows.append((day, region_id, channel_id, visitors, page_views))

                lam = visitors * CHANNEL_CONVERSION[channel_id - 1] * conversion_boost * rng.uniform(0.92, 1.08)
                for _ in range(_stochastic_round(rng, lam)):
                    joins_promo = promo is not None and rng.random() < promo.join_rate
                    rate = promo.discount_rate if joins_promo else Decimal("1")
                    n_items = rng.choices(*ITEMS_PER_ORDER)[0]
                    chosen: list[tuple[int, int, Decimal]] = []
                    picked: set[int] = set()
                    abandoned = False
                    for _ in range(n_items):
                        category = rng.choices(categories, region_category_weights[region_id])[0]
                        plist = products_by_category[category]
                        product = rng.choices(plist, [p[4] for p in plist])[0]
                        pid = product[0]
                        if pid in picked:
                            continue
                        picked.add(pid)
                        # 想买的商品缺货：多数顾客直接放弃整单，其余只是少买这一件
                        if (pid, region_id) in out_of_stock:
                            if rng.random() < STOCKOUT_ABANDON_RATE:
                                abandoned = True
                                break
                            continue
                        qty = rng.choices(*CATEGORY_QTY_CHOICES[category])[0]
                        if qty > stock[(pid, region_id)]:
                            continue
                        stock[(pid, region_id)] -= qty
                        unit_price = (product[3] * rate).quantize(CENT, rounding=ROUND_HALF_UP)
                        chosen.append((pid, qty, unit_price))
                    if abandoned:
                        for pid, qty, _ in chosen:
                            stock[(pid, region_id)] += qty
                        continue
                    if not chosen:
                        continue
                    user = rng.choices(region_users, user_weights)[0]
                    total = sum((Decimal(q) * up for _, q, up in chosen), Decimal("0")).quantize(CENT)
                    orders.append(
                        OrderRow(
                            id=order_id,
                            user_id=user[0],
                            region_id=region_id,
                            channel_id=channel_id,
                            promotion_id=promo.id if joins_promo else None,
                            order_date=day,
                            total_amount=total,
                            status="completed",
                            items=chosen,
                        )
                    )
                    order_id += 1

    refund_rows: list[tuple] = []
    for order in orders:
        if rng.random() < CANCEL_RATE:
            order.status = "cancelled"
            continue
        has_clothing = any(product_by_id[pid][2] == CLOTHING for pid, _, _ in order.items)
        west_clothing_oct = order.region_id == WEST and has_clothing and order.order_date.month == 10
        refund_rate = WEST_CLOTHING_OCT_REFUND_RATE if west_clothing_oct else BASE_REFUND_RATE
        if rng.random() >= refund_rate:
            continue
        order.status = "refunded"
        if west_clothing_oct and rng.random() < 0.85:
            reason = "质量问题"
        else:
            reason = rng.choices(*REFUND_REASONS)[0]
        refund_date = min(order.order_date + timedelta(days=rng.randint(1, 14)), END_DATE)
        if len(order.items) > 1 and rng.random() < 0.3:
            pid, qty, unit_price = rng.choice(order.items)
            amount = (Decimal(qty) * unit_price).quantize(CENT)
        elif rng.random() < 0.15:
            amount = (order.total_amount * Decimal(str(round(rng.uniform(0.3, 0.9), 2)))).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
        else:
            amount = order.total_amount
        refund_rows.append((len(refund_rows) + 1, order.id, refund_date, min(amount, order.total_amount), reason))

    item_rows: list[tuple] = []
    for order in orders:
        for pid, qty, unit_price in order.items:
            item_rows.append((item_id, order.id, pid, qty, unit_price))
            item_id += 1

    return {
        "regions": [(i, name) for i, name in enumerate(REGIONS, start=1)],
        "channels": [(i, name) for i, name in enumerate(CHANNELS, start=1)],
        "users": users,
        "products": [(p[0], p[1], p[2], p[3]) for p in products],
        "promotions": [
            (p.id, p.name, p.promo_type, p.discount_rate, p.region_id, p.start, p.end) for p in PROMOTIONS
        ],
        "orders": [
            (o.id, o.user_id, o.region_id, o.channel_id, o.promotion_id, o.order_date, o.total_amount, o.status)
            for o in orders
        ],
        "order_items": item_rows,
        "refunds": refund_rows,
        "inventory": [(i, *row) for i, row in enumerate(inventory_rows, start=1)],
        "daily_traffic": [(i, *row) for i, row in enumerate(traffic_rows, start=1)],
    }


TABLE_COLUMNS = {
    "regions": ["id", "name"],
    "channels": ["id", "name"],
    "users": ["id", "name", "region_id", "member_level", "register_date"],
    "products": ["id", "name", "category", "price"],
    "promotions": ["id", "name", "promo_type", "discount_rate", "region_id", "start_date", "end_date"],
    "orders": ["id", "user_id", "region_id", "channel_id", "promotion_id", "order_date", "total_amount", "status"],
    "order_items": ["id", "order_id", "product_id", "quantity", "unit_price"],
    "refunds": ["id", "order_id", "refund_date", "refund_amount", "reason"],
    "inventory": ["id", "product_id", "region_id", "snapshot_date", "stock_qty"],
    "daily_traffic": ["id", "stat_date", "region_id", "channel_id", "visitors", "page_views"],
}

HEADER = """-- DataPilot 样例电商业务库数据（由 data/generate_seed.py 生成，请勿手工修改）
-- 挂载到 docker-entrypoint-initdb.d/ 后自动执行，紧随 schema.sql 之后运行。
-- 数据覆盖 2026-08-01 至 2026-11-23，埋入的归因分析故事：
--   华东 2026-10 GMV 环比 9 月下降约 20%-30%，其他地区持平或上涨（国庆秒杀 10-01 至 10-07）；
--   根因 (a)：华东仓数码类目销量前 3 的商品在 2026-10-08 至 2026-10-26 缺货（库存为 0）；
--   根因 (b)：华东 APP 渠道 10 月访客数比 9 月下降约 35%；
--   干扰项：华西服饰 10 月"质量问题"退款增多，但华西 GMV 不降；
--   11-01 至 11-11 全国"双11预售"，11 月 GMV 上涨。
"""


def render_sql(data: dict[str, list[tuple]]) -> str:
    parts = [HEADER, "BEGIN;"]
    for table, columns in TABLE_COLUMNS.items():
        parts.append(f"\n-- ===== {table}：{len(data[table])} 行 =====")
        parts.extend(_insert_statements(table, columns, data[table]))
    parts.append("\n-- ===== 重置序列 =====")
    for table in TABLE_COLUMNS:
        parts.append(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), (SELECT MAX(id) FROM {table}));")
    parts.append("\nCOMMIT;\n")
    return "\n".join(parts)


def main() -> None:
    data = generate()
    OUTPUT_PATH.write_text(render_sql(data), encoding="utf-8", newline="\n")
    summary = ", ".join(f"{table}={len(rows)}" for table, rows in data.items())
    print(f"已生成 {OUTPUT_PATH}：{summary}")


if __name__ == "__main__":
    main()
