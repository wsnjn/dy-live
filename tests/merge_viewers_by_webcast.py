# -*- coding: utf-8 -*-
"""把「同一个人多行」合并到 w:<webcast_uid> 一个 key，并迁移 visits / events。

用法：
    python tests/merge_viewers_by_webcast.py --db datas/pulse.db --dry-run
    python tests/merge_viewers_by_webcast.py --db datas/pulse.db --apply
"""
import argparse
import shutil
import sqlite3
import sys
import time


def merge(db_path: str, apply: bool) -> None:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    groups = con.execute("""
        select webcast_uid, count(*) n, group_concat(viewer_key, '|') keys
        from viewers
        where webcast_uid <> ''
        group by webcast_uid
        having n > 1
    """).fetchall()
    print(f"重复 webcast_uid 组: {len(groups)}")
    if not groups:
        con.close()
        return

    merged_rows = 0
    repointed_visits = 0
    repointed_events = 0
    deleted = 0

    for g in groups:
        wc = g["webcast_uid"]
        canon = "w:" + wc
        rows = con.execute("select * from viewers where webcast_uid = ?", (wc,)).fetchall()
        if not rows:
            continue

        def best(field, default=""):
            for r in rows:
                v = r[field]
                if v not in (None, "", -1):
                    return v
            return default

        def mx(field):
            return max(int(r[field] or 0) for r in rows)

        data = {
            "viewer_key": canon,
            "uid": "" if best("uid") == "111111" else best("uid"),
            "sec_uid": best("sec_uid"),
            "webcast_uid": wc,
            "nickname": best("nickname", "匿名"),
            "masked": mx("masked"),
            "real_nickname": best("real_nickname"),
            "identity_source": best("identity_source"),
            "identity_json": best("identity_json"),
            "pay_grade_level": mx("pay_grade_level"),
            "honor_level": mx("honor_level"),
            "fan_club_level": mx("fan_club_level"),
            "follower_count": max((int(r["follower_count"] or -1) for r in rows), default=-1),
            "signature": best("signature"),
            "note": best("note"),
            "first_seen": min(int(r["first_seen"] or 0) for r in rows),
            "last_seen": max(int(r["last_seen"] or 0) for r in rows),
            "seen_days": mx("seen_days"),
        }
        if data["real_nickname"]:
            data["masked"] = 0

        old_keys = [r["viewer_key"] for r in rows if r["viewer_key"] != canon]

        # 1) visits 迁移（同房间冲突就合并计数）
        for old in old_keys:
            for v in con.execute("select * from visits where viewer_key = ?", (old,)).fetchall():
                clash = con.execute("select * from visits where room_id = ? and viewer_key = ?",
                                    (v["room_id"], canon)).fetchone()
                if clash:
                    con.execute("""
                        update visits set
                            first_seen = min(first_seen, ?),
                            last_seen  = max(last_seen, ?),
                            event_count = event_count + ?,
                            chat_count  = chat_count + ?,
                            gift_count  = gift_count + ?,
                            diamond     = diamond + ?,
                            like_count  = like_count + ?,
                            last_text   = case when ? <> '' then ? else last_text end,
                            rank_no     = case when rank_no = 0 then ? else rank_no end,
                            rank_score  = max(rank_score, ?)
                        where room_id = ? and viewer_key = ?
                    """, (v["first_seen"], v["last_seen"], v["event_count"], v["chat_count"],
                          v["gift_count"], v["diamond"], v["like_count"], v["last_text"], v["last_text"],
                          v["rank_no"], v["rank_score"], v["room_id"], canon))
                    con.execute("delete from visits where room_id = ? and viewer_key = ?",
                                (v["room_id"], old))
                else:
                    con.execute("update visits set viewer_key = ? where room_id = ? and viewer_key = ?",
                                (canon, v["room_id"], old))
                repointed_visits += 1

        # 2) events 迁移
        for old in old_keys:
            cur = con.execute("update events set viewer_key = ? where viewer_key = ?", (canon, old))
            repointed_events += cur.rowcount or 0

        # 3) upsert 合并行 + 删旧行
        cols = ",".join(data.keys())
        marks = ",".join("?" * len(data))
        con.execute(f"insert or replace into viewers ({cols}) values ({marks})", tuple(data.values()))
        for old in old_keys:
            con.execute("delete from viewers where viewer_key = ?", (old,))
            deleted += 1
        merged_rows += 1

    print(f"合并组: {merged_rows} | 迁移 visits: {repointed_visits} | 迁移 events: {repointed_events} | 删除旧行: {deleted}")
    left = con.execute("""
        select count(*) c from (
            select webcast_uid from viewers where webcast_uid <> ''
            group by webcast_uid having count(*) > 1)
    """).fetchone()["c"]
    total = con.execute("select count(*) c from viewers").fetchone()["c"]
    visits = con.execute("select count(*) c from visits").fetchone()["c"]
    orphan = con.execute("""
        select count(*) c from visits v
        where not exists (select 1 from viewers w where w.viewer_key = v.viewer_key)
    """).fetchone()["c"]
    print(f"检查：仍有重复的 webcast_uid 组 {left} | viewers 总行 {total} | visits 总行 {visits} | 孤儿 visits {orphan}")

    if apply:
        con.commit()
        print("已提交")
    else:
        con.rollback()
        print("dry-run：已回滚，未改动")
    con.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="datas/pulse.db")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup", action="store_true")
    args = ap.parse_args()
    if args.apply and args.backup:
        dst = f"{args.db}.bak.{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copyfile(args.db, dst)
        print("已备份到", dst)
    merge(args.db, args.apply)


if __name__ == "__main__":
    main()
