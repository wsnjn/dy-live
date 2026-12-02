# -*- coding: utf-8 -*-
"""一次性修复：把「同一 webcast_uid 下已经识别出的真实身份」回填到还显示匿名的行。

根因：同一个人会存在两行
    w:MS4wLjOR_dfYLO…（匿名房间来的，只有 webcast_uid，real_nickname 空）
    u:86338370694    （普通房间来的，已解析出真实昵称 + sec_uid）
两行的 webcast_uid 相同，但身份只写了 u: 那行，所以界面上 w: 那行一直显示匿名。
"""
import sqlite3
import sys

DB = sys.argv[1] if len(sys.argv) > 1 else "datas/pulse.db"

FIELDS = ("real_nickname", "identity_source", "signature", "sec_uid", "uid")


def main() -> None:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    before = con.execute(
        "select count(*) c from viewers where (real_nickname is null or real_nickname='') "
        "and webcast_uid<>'' and exists (select 1 from viewers v2 where v2.webcast_uid=viewers.webcast_uid "
        "and v2.real_nickname<>'')").fetchone()["c"]
    print(f"可回填的匿名行: {before}")

    for field in FIELDS:
        col = field
        con.execute(f"""
            update viewers set {col} = coalesce((
                select v2.{col} from viewers v2
                where v2.webcast_uid = viewers.webcast_uid and v2.webcast_uid <> ''
                  and v2.real_nickname <> '' and v2.{col} <> ''
                limit 1), {col})
            where ({col} is null or {col} = '') and webcast_uid <> ''
        """)
    con.execute("""
        update viewers set follower_count = coalesce((
            select v2.follower_count from viewers v2
            where v2.webcast_uid = viewers.webcast_uid and v2.real_nickname <> ''
              and v2.follower_count >= 0
            limit 1), follower_count)
        where (follower_count is null or follower_count < 0) and webcast_uid <> ''
    """)
    con.execute("""
        update viewers set pay_grade_level = max(pay_grade_level, coalesce((
            select v2.pay_grade_level from viewers v2
            where v2.webcast_uid = viewers.webcast_uid and v2.real_nickname <> ''
            limit 1), 0))
        where webcast_uid <> ''
    """)
    con.commit()

    after = con.execute(
        "select count(*) c from viewers where (real_nickname is null or real_nickname='') "
        "and webcast_uid<>'' and exists (select 1 from viewers v2 where v2.webcast_uid=viewers.webcast_uid "
        "and v2.real_nickname<>'')").fetchone()["c"]
    total_real = con.execute("select count(*) c from viewers where real_nickname<>''").fetchone()["c"]
    print(f"回填后剩余可回填: {after} | 全库有真实名的行数: {total_real}")
    print("\n抽查（之前显示匿名的三个）：")
    for r in con.execute("""select nickname, real_nickname, sec_uid, webcast_uid, pay_grade_level
                            from viewers where nickname in ('师***','=***','J***') and real_nickname<>''
                            order by pay_grade_level desc limit 6"""):
        print("  %-6s → %-12s sec=%s… 等级=%s" % (
            r["nickname"], r["real_nickname"], (r["sec_uid"] or "-")[:18], r["pay_grade_level"]))
    con.close()


if __name__ == "__main__":
    main()
