# -*- coding: utf-8 -*-
"""Pulse 持久化 / 身份 / 标签 / 话术 的离线回归。

跑法：
    .venv\\Scripts\\python.exe -m unittest tests.test_pulse_store -v
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pulse import identity, rules, speech  # noqa: E402
from pulse.store import Store  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def _fixture(name):
    with open(os.path.join(FIXTURES, name), "r", encoding="utf-8") as fh:
        return json.load(fh)


NORMAL_USER = {
    "uid": 4130238824461027, "uid_str": "4130238824461027",
    "sec_uid": "MS4wLjABAAAAnormaluser", "webcast_uid": "MS4wLjPEExYSSFR1co",
    "nickname": "🌈lkic", "desensitized_nickname": "🌈lkic",
    "masked": False, "is_anonymous": False, "mystery_man": 1,
    "badges": [{"name": "", "alt": "荣誉等级30级勋章", "level": 30}],
    "honor_level": 30, "pay_grade_level": 0, "fan_club_level": 0,
}

MASKED_USER = {
    "uid": 111111, "uid_str": "111111",
    "sec_uid": "", "webcast_uid": "MS4wLjMaSzGaz37TsnsmqRpWXar98YsVNWCugDuWTrV2YmXEntDqhRteGIlxpcskt-K4vf4",
    "nickname": "上***", "desensitized_nickname": "上***",
    "masked": True, "is_anonymous": False, "mystery_man": 1,
    "badges": [{"name": "", "alt": "荣誉等级30级勋章", "level": 30}],
    "honor_level": 30, "pay_grade_level": 0, "fan_club_level": 0,
}


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pulse-test-")
        self.store = Store(os.path.join(self.dir, "pulse.db"), autostart=False)
        self.room = "7714367995002243867"

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_event_roundtrip_and_viewers(self):
        self.store.ensure_room(self.room, title="测试直播间", anchor_uid="64461996577")
        now = int(time.time())
        normal = identity.normalize_user(NORMAL_USER, ts=now)
        # 现行规则：无消费等级、无送礼、无 uid/sec_uid 的纯匿名用户不落库，
        # 所以给神秘人一个消费等级（真实场景里榜单会带回来）
        masked = identity.normalize_user(dict(MASKED_USER, pay_grade_level=24), ts=now)
        self.assertFalse(normal["masked"])
        # 主键优先 webcast_uid（同一个人在普通/匿名房间共用一行）
        self.assertTrue(normal["viewer_key"].startswith("w:"))
        self.assertEqual(normal["uid"], "4130238824461027")
        self.assertTrue(masked["masked"])
        self.assertTrue(masked["viewer_key"].startswith("w:"))
        self.assertEqual(masked["uid"], "")

        self.store.record_event(self.room, normal, {"type": "chat", "content": "主播好",
                                                    "ts": now})
        self.store.record_event(self.room, normal, {"type": "gift", "gift_name": "玫瑰",
                                                    "gift_count": 3, "diamond_count": 1,
                                                    "ts": now + 1})
        self.store.record_event(self.room, masked, {"type": "chat", "content": "第一次来",
                                                    "ts": now + 2})
        self.store.flush()

        rows = self.store.room_viewers(self.room)
        self.assertEqual(len(rows), 2)
        by_key = {r["viewer_key"]: r for r in rows}
        row = by_key[normal["viewer_key"]]
        self.assertEqual(row["chat_count"], 1)
        self.assertEqual(row["diamond"], 3)      # 玫瑰 1 钻 × 3
        self.assertEqual(row["visits_30d"], 1)
        self.assertTrue(by_key[masked["viewer_key"]]["masked"])

        detail = self.store.viewer_detail(normal["viewer_key"])
        self.assertEqual(detail["recent_chats"][0]["content"], "主播好")
        self.assertEqual(detail["gift_stats"][0]["name"], "玫瑰")

    def test_manual_identity_sticks(self):
        now = int(time.time())
        # 规则：纯匿名（无等级/无送礼/无 uid）不落库 → 给一个消费等级模拟真实榜单带回的数据
        masked = identity.normalize_user(dict(MASKED_USER, pay_grade_level=24), ts=now)
        self.store.record_event(self.room, masked, {"type": "chat", "content": "hi", "ts": now})
        self.store.flush()
        key = masked["viewer_key"]
        self.store.set_identity(key, real_nickname="上善若水", source="manual",
                                uid="9001", note="主播后台确认")
        row = self.store.viewer(key)
        self.assertEqual(row["real_nickname"], "上善若水")
        self.assertEqual(row["identity_source"], "manual")
        self.assertEqual(row["note"], "主播后台确认")
        self.assertEqual(row["uid"], "9001")

    def test_rank_rows_create_visits(self):
        now = int(time.time())
        row = {"viewer_key": "u:800000000000000001", "uid": "800000000000000001",
               "nickname": "牛***", "masked": True, "pay_grade_level": 40,
               "honor_level": 0, "fan_club_level": 3, "rank_no": 1, "rank_score": 52000}
        self.store.record_rank(self.room, row)
        self.store.flush()
        rows = self.store.room_viewers(self.room)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["rank_no"], 1)
        self.assertEqual(rows[0]["pay_grade_level"], 40)
        self.assertEqual(rows[0]["fan_club_level"], 3)

    def test_identity_export(self):
        masked = identity.normalize_user(dict(MASKED_USER, pay_grade_level=24))
        self.store.record_event(self.room, masked, {"type": "chat", "content": "x"})
        self.store.flush()
        path = os.path.join(self.dir, "export.csv")
        count = self.store.export_csv(path)
        self.assertEqual(count, 1)
        self.assertTrue(os.path.isfile(path))

    def test_identity_survives_later_events(self):
        """先解析出真名，再来弹幕，不能把真名冲掉（DEMO 里踩过的坑）。"""
        now = int(time.time())
        normal = identity.normalize_user(NORMAL_USER, ts=now)
        self.store.record_viewer({
            "viewer_key": normal["viewer_key"], "uid": normal["uid"],
            "sec_uid": normal["sec_uid"], "nickname": normal["nickname"],
            "real_nickname": "晚风知意", "identity_source": "profile",
            "follower_count": 1234, "identity_json": "{}", "masked": False,
            "pay_grade_level": 0, "honor_level": 30, "fan_club_level": 0,
            "first_seen": now, "last_seen": now,
        })
        for i in range(3):
            self.store.record_event(self.room, normal, {"type": "chat",
                                                        "content": f"消息{i}", "ts": now + i})
        self.store.flush()
        row = self.store.viewer(normal["viewer_key"])
        self.assertEqual(row["real_nickname"], "晚风知意")
        self.assertEqual(row["identity_source"], "profile")
        self.assertEqual(row["follower_count"], 1234)


class RankParseTest(unittest.TestCase):
    def test_contribution_rank(self):
        rows = identity.parse_contribution_rank(_fixture("rank_contribution.json"))
        self.assertTrue(rows)
        first = rows[0]
        self.assertEqual(first["rank_no"], 1)
        self.assertTrue(first["viewer_key"])
        self.assertIn("pay_grade_level", first)
        self.assertGreater(first["pay_grade_level"], 0)
        # 脱敏房间里 uid 是 111111 → 必须退到 webcast_uid
        masked_rows = [r for r in rows if r["masked"]]
        self.assertTrue(masked_rows)
        self.assertTrue(masked_rows[0]["viewer_key"].startswith(("w:", "n:", "s:")))

    def test_thousand_ticket(self):
        rows = identity.parse_thousand_ticket(_fixture("rank_thousand_ticket.json"))
        self.assertTrue(rows)
        self.assertTrue(any(r["pay_grade_level"] > 0 for r in rows))


class TagSpeechTest(unittest.TestCase):
    def test_tags(self):
        cfg = rules.DEFAULTS
        bigr = {"visits_30d": 5, "diamond_30d": 8000, "pay_grade_level": 0,
                "honor_level": 0, "chat_count": 0, "event_count": 1, "masked": True,
                "identity_source": "", "real_nickname": "", "last_text": ""}
        tags = [t["key"] for t in rules.tag_row(bigr, cfg)]
        self.assertIn("big_r", tags)
        self.assertIn("regular", tags)
        self.assertIn("lurker", tags)
        self.assertIn("masked", tags)
        hater = dict(bigr, last_text="再不换主播我就取关了")
        self.assertIn("hater", [t["key"] for t in rules.tag_row(hater, cfg, hater=True)])

    def test_speech_three_lines(self):
        detail = {
            "real_nickname": "晚风知意", "nickname": "晚***", "visits_30d": 4,
            "tags": [{"key": "big_r", "label": "大R", "cls": "tag-bigr"}],
            "recent_chats": [{"content": "这个游戏我也在玩", "ts": 1},
                             {"content": "游戏几点开始", "ts": 2}],
            "gift_stats": [{"name": "跑车", "count": 1, "diamond": 1200}],
        }
        templates = Store.__dict__  # 占位，避免依赖真实库
        from pulse.store import DEFAULT_TEMPLATES
        tpls = [{"scene": s, "tag": t, "template": x} for s, t, x in DEFAULT_TEMPLATES]
        result = speech.recommend(detail, tpls)
        for scene in ("welcome", "qi", "maintain"):
            self.assertEqual(len(result[scene]), 3, scene)
            for line in result[scene]:
                self.assertIn("晚风知意", line)
        self.assertTrue(any("跑车" in line for line in result["maintain"]), result["maintain"])

    def test_topic_extraction(self):
        topics = speech.extract_topics(["这个游戏我也在玩", "游戏几点开始", "哈哈哈"])
        self.assertIn("游戏", topics)


if __name__ == "__main__":
    unittest.main()
