"""SPRT 單步更新（純函式）。"""
from .config import SPRTParams


def step(lam: float, is_error: bool, p: SPRTParams) -> tuple[float, str]:
    """回傳 (新的 Λ, 狀態)。狀態為 observing / promoted / rejected。
    歸零由呼叫端負責，這裡回傳的是過門檻當下的 Λ。"""
    lam = lam + p.llr(is_error)
    if lam >= p.upper:
        return lam, "promoted"
    if lam <= p.lower:
        return lam, "rejected"
    return lam, "observing"
