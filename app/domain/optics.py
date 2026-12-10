from dataclasses import dataclass

from .planner import select_plan


def grid_number(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label}无效")
    return value


@dataclass(frozen=True)
class Filter:
    key: str
    tray: int
    maker: str
    contrast: int
    expires: int
    drift: int

    @classmethod
    def from_row(cls, row):
        maker = row["maker"]
        if not isinstance(maker, str) or not maker.strip():
            raise ValueError("厂家资料缺失")
        return cls(row["id"], grid_number(row["tray"], "盘径", 20, 200), maker,
                   grid_number(row["contrast"], "反差", 0, 50), grid_number(row["expires"], "检验期", 0, 3650),
                   grid_number(row["drift"], "漂移", 0, 50))


def choose(candidates, size, low, high, today, policy):
    """三孔托架配片入口：覆盖优先、厂家分散、临期优先、漂移最小。

    具体的有界等级归组与枚举见 :mod:`app.domain.planner`。旧的“先截断
    pool 再枚举组合”会被大量同标号重复片淹没候选池，导致整段等级无人覆盖；
    新实现按反差等级归组，保证每个覆盖段都有代表片参与优化。
    """
    return select_plan(candidates, size, low, high, today, policy)
