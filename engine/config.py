"""統計引擎參數。兩人尚未定案的數字都集中在這裡，切換只要改 preset 名稱。"""
from dataclasses import dataclass
import math

LEVELS = ["A0", "A1", "A2"]


@dataclass(frozen=True)
class SPRTParams:
    """升等用 SPRT。H1：好的 agent（錯誤率 p1）；H0：不合格（錯誤率 p0）。"""
    p1: float = 0.02
    p0: float = 0.10
    alpha: float = 0.05
    beta: float = 0.05

    @property
    def upper(self) -> float:  # 接受 H1 → 升等
        return math.log((1 - self.beta) / self.alpha)

    @property
    def lower(self) -> float:  # 接受 H0 → 判不合格
        return math.log(self.beta / (1 - self.alpha))

    def llr(self, is_error: bool) -> float:
        if is_error:
            return math.log(self.p1 / self.p0)
        return math.log((1 - self.p1) / (1 - self.p0))


@dataclass(frozen=True)
class CUSUMParams:
    """降級用 CUSUM，只在 A2 累積。"""
    p_normal: float = 0.02
    p_bad: float = 0.10
    h: float = 2.5

    def llr(self, is_error: bool) -> float:
        if is_error:
            return math.log(self.p_bad / self.p_normal)
        return math.log((1 - self.p_bad) / (1 - self.p_normal))


@dataclass(frozen=True)
class RetestPolicy:
    """SPRT 判不合格後的處理（12/3 定案）。

    - 判不合格 → 留在原等級，接下來 cooldown 件（不含 pending）不計入 SPRT，之後 Λ 從 0 重考。
    - 每個等級最多重考 max_retakes 次（總共考 max_retakes + 1 次）；再判不合格就鎖定在該等級，
      SPRT 停止累積，需主管覆核。max_retakes=None 代表不限次數（舊規則，只供模擬對照）。
    """
    cooldown: int = 50
    max_retakes: int | None = 2


@dataclass(frozen=True)
class EngineConfig:
    gate_a0_a1: SPRTParams
    gate_a1_a2: SPRTParams
    cusum: CUSUMParams
    retest: RetestPolicy = RetestPolicy()
    max_level: tuple = ()  # ((任務, 最高等級), ...)；沒列的任務上限為 A2

    def cap_for(self, task: str) -> str:
        return dict(self.max_level).get(task, LEVELS[-1])

    def gate_for(self, level: str) -> SPRTParams:
        return self.gate_a0_a1 if level == "A0" else self.gate_a1_a2


PRESETS = {
    # 定案（12/3）：兩道關卡都用 2% / 10%（35 件無錯升等），判不合格後冷卻 50 件、最多重考 2 次
    "strict": EngineConfig(SPRTParams(), SPRTParams(), CUSUMParams()),
    # 舊交接摘要：A0→A1 用 5% / 25%（13 件無錯升等）。已不採用，只留著做模擬對照
    "handoff": EngineConfig(SPRTParams(p1=0.05, p0=0.25), SPRTParams(), CUSUMParams()),
}
DEFAULT_PRESET = "strict"


# ---------- 風險分級（示範假設，非監理規定） ----------
# 參考金管會《金融業運用代理 AI 安全諮詢文件》（2026/10/13）第四章：以「應用場景」為單位，
# 依資料敏感度、動作影響、能力邊界／可擴散性分 L1–L4（示意），就高不就低；自動化程度變更時重新分級。
# 這裡把分級對應到 SPRT 參數與自主等級上限：風險越高，α 越小、p0 越嚴、上限越低。數字為示範假設。

@dataclass(frozen=True)
class RiskTier:
    name: str
    label: str
    gate: SPRTParams
    max_level: str  # 這個風險等級允許的最高自主等級
    example: str

RISK_TIERS = {
    "L1": RiskTier("L1", "低", SPRTParams(p1=0.02, p0=0.15, alpha=0.10, beta=0.10), "A2",
                   "公開或非敏感資訊、低影響輔助輸出"),
    "L2": RiskTier("L2", "中低", SPRTParams(p1=0.02, p0=0.10, alpha=0.05, beta=0.05), "A2",
                   "查詢、摘要、草稿；由人員採用後才送出"),
    "L3": RiskTier("L3", "中高", SPRTParams(p1=0.02, p0=0.08, alpha=0.025, beta=0.025), "A1",
                   "客戶互動、受控外送或正式紀錄"),
    "L4": RiskTier("L4", "高", SPRTParams(p1=0.02, p0=0.06, alpha=0.01, beta=0.01), "A0",
                   "交易付款、額度權限、不可逆處置"),
}

# 主線的風險對應：L2 的參數就是 strict，所以兩條線都對應 L2，劇本（E01–E05）不變。
# 諮詢文件指出自動化程度變更時宜重新分級，對應引擎「每次升等提示 L 等級需重新評估」。
# 「爭議處理改列 L3」只在參數頁以 what-if 顯示（見 web/build_data.py），不改主線。
TASK_RISK = {"inquiry": "L2", "dispute": "L2"}
WHAT_IF_TIER = ("dispute", "L3")


def config_with_tier(task: str, tier: str, base: EngineConfig | None = None) -> EngineConfig:
    """what-if：只有 task 這條線改用 tier 的參數與上限。
    引擎的關卡參數是共用的，所以這裡回傳的設定只適合拿來跑「只含該任務」的案件。"""
    import dataclasses
    base = base or PRESETS[DEFAULT_PRESET]
    t = RISK_TIERS[tier]
    caps = tuple((k, v) for k, v in base.max_level if k != task) + ((task, t.max_level),)
    return dataclasses.replace(base, gate_a0_a1=t.gate, gate_a1_a2=t.gate, max_level=caps)


def config_for_tier(tier: str, base: EngineConfig | None = None) -> EngineConfig:
    """兩道關卡都用該風險等級的 SPRT 參數（what-if 與模擬用）。"""
    import dataclasses
    base = base or PRESETS[DEFAULT_PRESET]
    t = RISK_TIERS[tier]
    return dataclasses.replace(base, gate_a0_a1=t.gate, gate_a1_a2=t.gate)
