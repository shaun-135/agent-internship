"""測試共用：快速組出最小 case。"""


def cases_from(severities, task_type="inquiry", start_seq=1):
    return [
        {"id": f"T{start_seq + i:03d}", "seq": start_seq + i, "task_type": task_type,
         "eval": {"severity": s}}
        for i, s in enumerate(severities)
    ]
