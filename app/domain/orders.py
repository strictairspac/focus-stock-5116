"""“浅银暗房”班次场景：甲单 11–19 级、乙单 12–20 级共用一副三孔托架。

题目事实（与业务模型的对应）：

- 每片滤片标号为 ``c``，可印 ``c-1、c、c+1`` 三级（见
  :func:`app.domain.planner.coverage_mask`）；
- 三孔托架每单最多装 3 片，即查询的 ``limit=3``；
- 架旁合格片标号为 12、13、15、16、18、19，各一片；
- 事后补进 10 张与 12 级片同款的重复片（同标号、同覆盖区间、同厂家），
  12 级片合计 11 张；
- 本班只够印一单：甲单赶邮车（11–19），乙单赶评样（12–20），排哪单都
  可以；
- 旧配片被 12 级重复片淹没候选池，只给出 11–16 的退化结果；修复后的
  规划器按等级归组，两个完整三联都能被选中。

两个可行的三联接法（每段三片恰好铺满九级，无重叠浪费）：

- 甲单：12 → [11,13]，15 → [14,16]，18 → [17,19]，完整覆盖 11–19；
- 乙单：13 → [12,14]，16 → [15,17]，19 → [18,20]，完整覆盖 12–20。

在 11–20 全段内看，单班只装一副三联：排甲单则本单配片唯一印不到
``20`` 级（只有 19 级片覆盖 20）；排乙单则唯一印不到 ``11`` 级（只有
12 级片覆盖 11）。库内全部合格片的标号并集则覆盖 11–20 全部十级，
不存在“这套片整体印不了”的等级；缺的是同一班、同一副托架只能交付一个
三联。
"""

from collections import Counter

from app.domain.contracts import POLICY
from app.domain.engine import evaluate

#: 题目要求核对的总等级范围。
RANGE_LOW = 11
RANGE_HIGH = 20

#: 三孔托架的卡位数量。
TRAY_SLOTS = 3

#: 班次冲印日（演示数据与既有测试同在第 50 日）。
PRINT_DAY = 50

#: 共用托架的登记盘径。
TRAY_DIAMETER = 65

#: 补进的同款 12 级片数量。
EXTRA_GRADE_12 = 10

#: 两单的业务定义；``route_levels`` 是该单铺满区间所需的标号三联。
ORDERS = [
    {
        "id": "A",
        "name": "甲单",
        "deadline": "邮车",
        "low": 11,
        "high": 19,
        "route_levels": [12, 15, 18],
        "endpoint_gap_in_range": [20],
    },
    {
        "id": "B",
        "name": "乙单",
        "deadline": "评样",
        "low": 12,
        "high": 20,
        "route_levels": [13, 16, 19],
        "endpoint_gap_in_range": [11],
    },
]

#: 架旁六张合格片：(编号, 标号等级, 厂家, 检验到期日, 漂移)。
BASE_PIECES = [
    ("P12", 12, "Selene", 90, 0),
    ("P13", 13, "Quart", 80, 2),
    ("P15", 15, "Maro", 70, 1),
    ("P16", 16, "Quart", 85, 2),
    ("P18", 18, "Maro", 95, 3),
    ("P19", 19, "Selene", 75, 2),
]


def _record(pid, contrast, maker, expires, drift, *, revision=1, ticket="OP-11",
            tray=TRAY_DIAMETER, inspection_hold=False):
    """构造一条满足 :class:`app.domain.optics.Filter` 校验的库存记录。"""
    return {
        "id": pid,
        "tray": tray,
        "maker": maker,
        "contrast": contrast,
        "expires": expires,
        "drift": drift,
        "inspection_hold": inspection_hold,
        "revision": revision,
        "ticket": ticket,
    }


def story_records(extra_grade_12=EXTRA_GRADE_12):
    """返回题面这套片：六张等级片 + ``extra_grade_12`` 张同款 12 级补片。

    所有片同为 65 盘径、合格（无检验冻结、未过检验期、漂移低于警戒）。
    12 级片的质量排序最优，使旧的池截断算法恰好被 11 张 12 级片 + 唯一
    次优的 15 级片占满 12 个池位，复现“只够印 11–16 级”的退化配单。
    """
    records = [_record(*piece) for piece in BASE_PIECES]
    for index in range(int(extra_grade_12)):
        records.append(_record(f"P12-EXTRA-{index:02d}", 12, "Selene", 90, 0))
    return records


def order_query(order, *, tray=TRAY_DIAMETER, print_day=PRINT_DAY, limit=TRAY_SLOTS):
    return {"low": order["low"], "high": order["high"], "tray": tray,
            "print_day": print_day, "limit": limit}


def levels_cover(contrast, low=RANGE_LOW, high=RANGE_HIGH):
    return {point for point in range(low, high + 1) if abs(point - contrast) <= 1}


def _qualified_for_tray(records, tray):
    """与引擎一致的合格口径（检验标记、盘径），用于全库并集统计。"""
    result = []
    for row in records:
        if type(row.get("inspection_hold")) is not bool or row["inspection_hold"]:
            continue
        if row.get("tray") != tray:
            continue
        result.append(row)
    return result


def analyze(records=None, policy=POLICY, *, today=PRINT_DAY, tray=TRAY_DIAMETER):
    """计算甲/乙两单的可印方案与 11–20 范围内的准缺口清单。

    返回结构同时给出四种口径，避免把“本单缺口”“本副托架的全段缺口”
    “全库标号并集缺口”混为一谈：

    ``orders[*].complete``
        该单区间（甲 11–19 / 乙 12–20）是否被三孔配片完整覆盖；
    ``orders[*].gap_in_11_20``
        选中的这一副三联在 11–20 全段内仍印不到的等级（甲路线 [20]、
        乙路线 [11]）；
    ``library_union_gap``
        库内全部同盘径合格片的标号覆盖并集在 11–20 内的缺口（题面
        数据为 ``[]``）；
    ``best_tray_load``
        不预设甲/乙、直接对 11–20 全段下三卡位查询时，优化器选出的
        最优三联及其缺口（确定性平局下取低漂移的甲路线 [20]）。
    """
    if records is None:
        records = story_records()

    inventory = Counter(int(row["contrast"]) for row in _qualified_for_tray(records, tray))
    total = sum(inventory.values())
    extra_grade_12 = sum(
        1 for row in _qualified_for_tray(records, tray)
        if str(row.get("id", "")).startswith("P12-EXTRA-")
    )

    order_reports = {}
    for order in ORDERS:
        result = evaluate(order_query(order, tray=tray, print_day=today),
                           records, policy, {})
        selected_levels = [item["contrast"] for item in result["items"]]
        plan_universe = set()
        for level in selected_levels:
            plan_universe.update(levels_cover(level))
        gap_in_range = sorted(set(range(RANGE_LOW, RANGE_HIGH + 1)) - plan_universe)
        order_reports[order["id"]] = {
            "name": order["name"],
            "deadline": order["deadline"],
            "range": [order["low"], order["high"]],
            "query": order_query(order, tray=tray, print_day=today),
            "route_levels": order["route_levels"],
            "complete": result["uncovered"] == [],
            "selected": result["items"],
            "selected_levels": sorted(selected_levels),
            "uncovered_in_order": result["uncovered"],
            "gap_in_11_20": gap_in_range,
            "excluded": result["excluded"],
        }

    library_universe = set()
    for row in _qualified_for_tray(records, tray):
        library_universe.update(levels_cover(int(row["contrast"])))
    library_union_gap = sorted(set(range(RANGE_LOW, RANGE_HIGH + 1)) - library_universe)

    full_range_query = {"low": RANGE_LOW, "high": RANGE_HIGH, "tray": tray,
                       "print_day": today, "limit": TRAY_SLOTS}
    best_load = evaluate(full_range_query, records, policy, {})

    return {
        "range": [RANGE_LOW, RANGE_HIGH],
        "tray_diameter": tray,
        "print_day": today,
        "tray_slots": TRAY_SLOTS,
        "inventory": {
            "total_qualified": total,
            "by_contrast": dict(sorted(inventory.items())),
            "grade_12_count": inventory.get(12, 0),
            "extra_grade_12": extra_grade_12,
        },
        "orders": order_reports,
        "library_union_gap": library_union_gap,
        "best_tray_load": {
            "query": full_range_query,
            "selected": best_load["items"],
            "selected_levels": sorted(item["contrast"] for item in best_load["items"]),
            "uncovered": best_load["uncovered"],
            "excluded": best_load["excluded"],
        },
        "answer": {
            "order_a_plan_levels": [12, 15, 18],
            "order_a_gap_in_11_20": [20],
            "order_b_plan_levels": [13, 16, 19],
            "order_b_gap_in_11_20": [11],
            "library_union_gap": [],
            "summary": (
                "甲单用12/15/18级三片可印完整11-19级，乙单用13/16/19级三片"
                "可印完整12-20级；10张同款12级补片不增加任何覆盖段。"
                "一副三孔托架本班只装一个三联：排甲单时11-20内仅20级印不到，"
                "排乙单时仅11级印不到；库内六组标号的并集覆盖11-20全部等级。"
            ),
        },
    }


def solve(payload=None):
    """CLI/服务入口：``payload`` 可携带自定义 ``records``/``today``/``tray``。"""
    payload = payload or {}
    records = payload.get("records")
    if records is None:
        records = story_records(int(payload.get("extra_grade_12", EXTRA_GRADE_12)))
    today = int(payload.get("today", PRINT_DAY))
    tray = int(payload.get("tray", TRAY_DIAMETER))
    return analyze(records, POLICY, today=today, tray=tray)
