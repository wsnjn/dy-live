# -*- coding: utf-8 -*-
"""按用户要求清理「等级为 0」的用户：不解析、不入库，并删除已有的。

规则（用户原话）：
  待解析里 等级为 0 的已有用户 → 不解析、删除
  以后进房 没有等级的用户 → 不解析、不入库

安全措施：删除前先把待删行导出到 datas/deleted_level0_backup.jsonl，可回溯。
"""
import json
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "datas" / "pulse.db"
BACKUP = ROOT / "datas" / "deleted_level0_backup.jsonl"

# 「没等级」的认定：pay_grade_level 为 0/空，且没有任何付费痕迹（无钻石、无 uid）
NO_VALUE = ("ifnull(pay_grade_level,0)=0 and ifnull(diamond,0)=0"
            " and ifnull(uid,'')='' and ifnull(webcast_uid,'')=''")


def main(dry=False):
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        f"select viewer_key, nickname, uid, webcast_uid, pay_grade_level,"
        f" identity_source, first_seen from viewers where {NO_VALUE}").fetchall()
    print(f"  命中「等级0且无任何付费痕迹」: {len(rows)} 人")
    if dry or not rows:
        con.close()
        return len(rows)

    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    with BACKUP.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(dict(r), ensure_ascii=False) + "\n")
    keys = [r["viewer_key"] for r in rows]
    ph = ",".join("?" * len(keys))
    con.execute(f"delete from visits where viewer_key in ({ph})", keys)
    con.execute(f"delete from viewers where viewer_key in ({ph})", keys)
    con.commit()
    left = con.execute("select count(*) from viewers").fetchone()[0]
    print(f"  已删除 {len(keys)} 人，剩余 viewers {left}｜备份 {BACKUP.name}")
    con.close()
    return len(keys)


if __name__ == "__main__":
    import sys
    dry = "--dry" in sys.argv
    main(dry=dry)
    print("  完成", time.strftime("%H:%M:%S"))
