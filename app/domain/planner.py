"""三孔托架配片规划。

覆盖语义与 :mod:`app.domain.optics` 保持一致：标号为 ``c`` 的滤片可以印
``[c-1, c+1]`` 内的相邻三级（与查询区间取交集）。

旧实现先按质量排序再截取 ``policy["pool"]`` 张候选，然后枚举组合。当库里
涌入大量同标号“同款”片（例如补进的十张 12 级片，或 2000 张同盘径片里的
重复标号）时，截断后的候选池会被同一反差等级占满，其余覆盖段的代表片根本
进不了枚举，配单于是退化成只能覆盖一小段（题面中的 11–16 级）。

这里改为**按反差等级归组**：覆盖能力只由等级决定，同一等级的重复片共享同
一段覆盖区间，因此每个等级只保留质量排序最靠前的一张代表片。搜索空间随之
从“全部候选的组合”收缩为“不同等级的组合”（反差域只有 0–50，至多 51 个
等级、托架至多 5 卡位），规划过程只保留少量元组，峰值新增内存与候选总数
无关的组合爆炸，适合 2000 张同盘径片的库。
"""

from itertools import combinations

#: 单片可覆盖的相邻半宽：标号本身加左右各一级。
COVER_HALF_WIDTH = 1


def coverage_mask(contrast, low, high):
    """返回 ``contrast`` 片在 ``[low, high]`` 内覆盖点的位掩码。

    第 ``p - low`` 位置 1 表示等级 ``p`` 可印。用整数位集做并集与计数，避免
    在每次评分时反复扫描区间。
    """
    left = max(low, contrast - COVER_HALF_WIDTH)
    right = min(high, contrast + COVER_HALF_WIDTH)
    if left > right:
        return 0
    mask = 0
    for point in range(left, right + 1):
        mask |= 1 << (point - low)
    return mask


def quality_key(item):
    """候选片的质量排序键，与旧候选池排序一致：漂移、检验到期、编号。"""
    return item.drift, item.expires, item.key


def _internal_gap_count(covered_mask, low, high):
    """统计已覆盖区间两端之间的内部缺口级数。

    覆盖点数相同的两组配片，连续铺满一段比中间留洞更符合“印完整张单”
    的目标；端点之外的缺失（如甲路线缺 20、乙路线缺 11）不算内部洞。
    """
    if covered_mask == 0:
        return high - low + 1
    lowest = (covered_mask & -covered_mask).bit_length() - 1
    highest = covered_mask.bit_length() - 1
    between = ((1 << (highest - lowest + 1)) - 1) << lowest
    missing = between & ~covered_mask
    return missing.bit_count()


def score_selection(items, masks, low, high, today, policy):
    """与旧 ``choose.score`` 同序的字典序评分，返回越小越优的键元组。

    1. 覆盖级数与厂家分散度（覆盖每级权重 10，厂家每个权重
       ``maker_gain``）；
    2. 同覆盖数下优先连续覆盖，内部缺口越少越优；
    3. 临近检验终点（``expires - today <= freshness_window``）的片数越多越优；
    4. 漂移总和越小越优；
    5. 编号元组作为确定性末位平局裁决。
    """
    covered_mask = 0
    brands = set()
    useful = 0
    drift_sum = 0
    keys = []
    for item, mask in zip(items, masks):
        covered_mask |= mask
        brands.add(item.maker)
        if item.expires - today <= policy["freshness_window"]:
            useful += 1
        drift_sum += item.drift
        keys.append(item.key)
    covered = covered_mask.bit_count()
    internal_gaps = _internal_gap_count(covered_mask, low, high)
    return (-(covered * 10 + len(brands) * policy["maker_gain"]),
            internal_gaps, -useful, drift_sum, tuple(keys))


def select_plan(candidates, size, low, high, today, policy):
    """在候选片中选出不超过 ``size`` 张、覆盖最优的一组不同等级滤片。

    返回 :class:`app.domain.optics.Filter` 元组；无可用候选时返回空元组。
    枚举按等级升序、卡位数量升序进行，评分完全相同时保留先遇到的方案，
    保证结果确定性。
    """
    if size is None or size <= 0:
        return ()
    # 单次排序：O(n log n)，只保留对候选对象的引用，不复制滤片数据。
    ranked = sorted(candidates, key=quality_key)
    representatives = {}
    for item in ranked:
        # 排序后同等级第一张即质量最优代表；重复同款片不再挤占覆盖段。
        representatives.setdefault(item.contrast, item)

    levels = sorted(representatives)
    slot_limit = min(int(size), len(levels))
    best_items = ()
    best_score = None
    for card_count in range(1, slot_limit + 1):
        for level_combo in combinations(levels, card_count):
            items = tuple(representatives[level] for level in level_combo)
            masks = tuple(coverage_mask(item.contrast, low, high) for item in items)
            current = score_selection(items, masks, low, high, today, policy)
            if best_score is None or current < best_score:
                best_score = current
                best_items = items
    return best_items
