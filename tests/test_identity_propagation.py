# -*- coding: utf-8 -*-
"""匿名身份搭桥的回归：榜单里泄露的 sec_uid 必须能同步到事件那行（w: 开头）。

真实数据依据：tests/fixtures/audience_masked_leak.json
（2026-12-02 19:05 在匿名房间 313001775400 抓的在线观众列表：
 昵称全部脱敏 师***，但 id/id_str/sec_uid/webcast_uid 都是真的）
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pulse import identity  # noqa: E402
from pulse.store import Store  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "audience_masked_leak.json")

WEBCAST_UID = "MS4wLjOR_dfYLOGfRDuoyDeRno8PH3rUCg52bq5zVhEvj2-2D01YkROQSIx2f89xDltKJtE"
SEC_UID = "MS4wLjABAAAAmq5da_jxKZ5bQ1n3jFq8g3J2m8o7Vh2y9k0Zc1n4p6r8s0t2u4v6w"
REAL_UID = "86338370694"


class LeakFixtureTest(unittest.TestCase):
    def test_audience_list_leaks_real_ids(self):
        if not os.path.isfile(FIXTURE):
            raise unittest.SkipTest("缺少 fixture")
        with open(FIXTURE, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        rows = identity.parse_audience_list(payload)
        self.assertGreaterEqual(len(rows), 10)
        # 昵称脱敏，但 sec_uid 和真实 uid 都在 —— 这就是能搭桥的前提
        # （房间里自己的账号 / 主播可能不脱敏，所以允许 1~2 条例外）
        masked = [r for r in rows if "*" in r["nickname"]]
        self.assertGreaterEqual(len(masked), len(rows) - 2)
        self.assertTrue(all(r["sec_uid"] for r in rows), "榜单应该带 sec_uid")
        self.assertTrue(all(r["webcast_uid"] for r in rows), "榜单应该带 webcast_uid")
        self.assertTrue(all(r["uid"] and r["uid"] != "111111" for r in rows),
                        "榜单里的 uid 应该是真实 uid，不是 111111")


class PropagationTest(unittest.TestCase):
    """解析结果要把 w:<webcast_uid> 那行的匿名显示换掉。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pulse-bridge-")
        self.store = Store(os.path.join(self.dir, "t.db"), autostart=False)
        self.room = "7714598118163090212"
        self.wkey = "w:" + WEBCAST_UID
        self.ukey = "u:" + REAL_UID

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)

    def _seed_masked_event(self):
        self.store.record_event(self.room, {
            "viewer_key": self.wkey, "uid": "", "webcast_uid": WEBCAST_UID,
            "sec_uid": "", "nickname": "师***", "masked": True,
            "pay_grade_level": 24,   # 现行规则：无等级/无送礼的纯匿名不落库
            "first_seen": 1, "last_seen": 1,
        }, {"type": "chat", "content": "主播好", "ts": 1})
        self.store.flush()

    def test_identity_propagates_to_masked_row(self):
        self._seed_masked_event()
        # 榜单那一行（带真实 uid/sec_uid）
        self.store.record_viewer({
            "viewer_key": self.ukey, "uid": REAL_UID, "sec_uid": SEC_UID,
            "webcast_uid": WEBCAST_UID, "nickname": "师***", "masked": True,
            "first_seen": 2, "last_seen": 2,
        })
        # 主页解析出来以后，按 webcast_uid 横向同步
        changed = self.store.propagate_identity(
            WEBCAST_UID, real_nickname="师傅不吃斋", sec_uid=SEC_UID,
            uid=REAL_UID, signature="", follower_count=22, identity_source="profile")
        self.assertGreaterEqual(changed, 1)

        row = self.store.viewer(self.wkey)
        self.assertIsNotNone(row, "事件那行应该还在（用于来场/送礼累计）")
        self.assertEqual(row["real_nickname"], "师傅不吃斋")
        self.assertEqual(row["identity_source"], "profile")
        self.assertEqual(row["uid"], REAL_UID)
        self.assertEqual(row["sec_uid"], SEC_UID)
        self.assertEqual(row["follower_count"], 22)

        # 前端读的是 room_viewers，也要能看到真名
        viewers = self.store.room_viewers(self.room)
        hit = [v for v in viewers if v["viewer_key"] == self.wkey]
        self.assertTrue(hit)
        self.assertEqual(hit[0]["real_nickname"], "师傅不吃斋")

    def test_masked_row_without_identity_stays_anonymous(self):
        self._seed_masked_event()
        row = self.store.viewer(self.wkey)
        self.assertEqual(row["real_nickname"], "")
        self.assertEqual(row["identity_source"], "")


if __name__ == "__main__":
    unittest.main()
