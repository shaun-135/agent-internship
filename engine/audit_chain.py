"""稽核紀錄的 hash chain：每個事件存前一筆事件的 hash，任何一筆被改過，從那一筆開始驗證就會失敗。

計算方式（web/sha256.js 與 web/app.js 用同一套規則在瀏覽器重算）：
    record    = 事件的 {id, seq, case_id, task_type, type, level_before, level_after, note, prev_hash}
    canonical = JSON，key 依字母排序、不加空白、不轉義中文
                （Python：json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))）
    hash      = SHA-256(canonical 的 UTF-8 bytes)，小寫十六進位
    第一筆的 prev_hash = 64 個 "0"

用法（在 repo 根目錄）：
    python3 -m engine.audit_chain data/timeline.json    # 驗證，印出結果

只用標準函式庫。全部為合成資料，「示範銀行」為虛構銀行。
"""
import hashlib
import json
import sys
from pathlib import Path

GENESIS = "0" * 64
FIELDS = ("id", "seq", "case_id", "task_type", "type", "level_before", "level_after", "note")


def record(row: dict, prev_hash: str) -> dict:
    """timeline 的一列（含 event）→ 要 hash 的紀錄。"""
    e = row["event"]
    rec = {"id": e["id"], "seq": row["seq"], "case_id": row["case_id"], "task_type": row["task_type"],
           "type": e["type"], "level_before": row["level_before"], "level_after": row["level_after"],
           "note": e["note"], "prev_hash": prev_hash}
    return rec


def canonical(rec: dict) -> str:
    return json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def hash_record(rec: dict) -> str:
    return hashlib.sha256(canonical(rec).encode("utf-8")).hexdigest()


def chain(timeline: list[dict]) -> list[dict]:
    """依 timeline 順序，替每個 event 填入 prev_hash 與 hash（就地修改並回傳）。"""
    prev = GENESIS
    for row in timeline:
        e = row.get("event")
        if not e:
            continue
        h = hash_record(record(row, prev))
        e["prev_hash"], e["hash"] = prev, h
        prev = h
    return timeline


def verify(timeline: list[dict]) -> dict:
    """回傳 {"ok", "count", "broken_at", "reason"}。broken_at 是第一筆對不上的事件 id。"""
    prev, n = GENESIS, 0
    for row in timeline:
        e = row.get("event")
        if not e:
            continue
        n += 1
        if e.get("prev_hash") != prev:
            return {"ok": False, "count": n, "broken_at": e.get("id"), "reason": "prev_hash 與前一筆的 hash 不符"}
        if hash_record(record(row, prev)) != e.get("hash"):
            return {"ok": False, "count": n, "broken_at": e.get("id"), "reason": "內容與 hash 不符（紀錄被改過）"}
        prev = e["hash"]
    return {"ok": True, "count": n, "broken_at": None, "reason": "", "head": prev}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    path = Path(argv[0] if argv else "data/timeline.json")
    r = verify(json.loads(path.read_text(encoding="utf-8")))
    if r["ok"]:
        print(f"✓ {path}：{r['count']} 筆事件，hash chain 完整，最後一筆 hash {r['head'][:16]}…")
    else:
        print(f"✗ {path}：在 {r['broken_at']} 驗證失敗（{r['reason']}）")
        sys.exit(1)


if __name__ == "__main__":
    main()
