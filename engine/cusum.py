"""CUSUM 單步更新（純函式）。"""
from .config import CUSUMParams


def step(s: float, is_error: bool, p: CUSUMParams) -> tuple[float, bool]:
    """回傳 (新的 S, 是否觸發降級)。S 下限為 0。"""
    s = max(0.0, s + p.llr(is_error))
    return s, s > p.h
