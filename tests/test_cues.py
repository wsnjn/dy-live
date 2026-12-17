# -*- coding: utf-8 -*-
"""弹幕意图分类 + 事件驱动提词（规则版）的离线回归。

跑法：
    .venv\\Scripts\\python.exe -m unittest tests.test_cues -v
"""
import os
import sys
import shutil
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pulse import cues, identity, intent  # noqa: E402

RAW_USER = {
    "uid": 4130238824461027, "uid_str": "4130238824461027",
    "sec_uid": "MS4wLjABAAAAnormaluser", "webcast_uid": "MS4wLjPEExYSSFR1co",
    "nickname": "🌈lkic", "masked": False, "pay_grade_level": 0,
}
VIEWER = identity.normalize_user(dict(RAW_USER))


class IntentTest(unittest.TestCase):
    def test_primary_intents(self):
        self.assertEqual(intent.classify("主播这个多少钱？")["primary"], "问价")
        self.assertEqual(intent.classify("大家帮我点个关注")["primary"], "求关注")
        self.assertEqual(intent.classify("主播今天好漂亮")["primary"], "夸赞")
        self.assertEqual(intent.classify("哈哈哈笑死我了")["primary"], "接梗")
        self.assertEqual(intent.classify("几点下播呀")["primary"], "提问")
        self.assertEqual(intent.classify("就这？你行不行")["primary"], "调侃")

    def test_no_match_is_empty_not_guessed(self):
        out = intent.classify("今天天气不错")
        self.assertIsNone(out["primary"])
        self.assertEqual(out["intents"], [])
        self.assertEqual(intent.classify("")["primary"], None)

    def test_secondary_intents_include_question(self):
        out = intent.classify("主播这个多少钱？")
        self.assertEqual(out["primary"], "问价")
        self.assertIn("提问", out["intents"])


class CueTest(unittest.TestCase):
    def test_gift_cue_uses_real_event_fields(self):
        cue = cues.from_event({"type": "gift", "gift_name": "小心心",
                               "gift_count": 2, "diamond_count": 1}, VIEWER)
        self.assertEqual(cue["kind"], "gift")
        self.assertIn("小心心", cue["text"])
        self.assertIn("🌈lkic", cue["text"])
        self.assertIn("2 钻", cue["why"])
        big = cues.from_event({"type": "gift", "gift_name": "跑车",
                               "gift_count": 1, "diamond_count": 1200}, VIEWER)
        self.assertIn("跑车", big["text"])
        self.assertIn("1200 钻", big["why"])

    def test_member_and_follow_cues(self):
        member = cues.from_event({"type": "member"}, VIEWER)
        self.assertEqual(member["kind"], "member")
        self.assertIn("进直播间", member["text"])
        follow = cues.from_event({"type": "follow"}, VIEWER)
        self.assertEqual(follow["kind"], "follow")
        self.assertIn("关注", follow["text"])

    def test_chat_needs_a_recognised_intent(self):
        cue = cues.from_event({"type": "chat", "content": "主播这个多少钱？"}, VIEWER)
        self.assertEqual(cue["kind"], "chat")
        self.assertEqual(cue["intent"], "问价")
        self.assertIn("价格", cue["text"])
        self.assertIsNone(cues.from_event({"type": "chat", "content": "今天天气不错"}, VIEWER))

    def test_pk_start_and_finish_only(self):
        start = cues.from_pk({"type": "start", "duration": 300})
        self.assertEqual(start["kind"], "pk")
        self.assertIn("5 分钟", start["why"])
        finish = cues.from_pk({"type": "finish"})
        self.assertIn("PK 结束", finish["why"])
        self.assertIsNone(cues.from_pk({"type": "armies"}))
        self.assertIsNone(cues.from_pk({"type": "scores"}))

    def test_hub_emit_cue_is_throttled_and_never_sends(self):
        from pulse import server as pulse_server
        hub = pulse_server.LiveHub.__new__(pulse_server.LiveHub)
        hub._cue_seen = {}
        events = []
        hub._enqueue = events.append
        cue = cues.from_event({"type": "member"}, VIEWER)
        self.assertTrue(hub._emit_cue("room-a", cue))
        self.assertFalse(hub._emit_cue("room-a", cue))  # 8 秒内同类节流
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "cue")
        self.assertEqual(events[0]["cue"]["kind"], "member")
        self.assertTrue(hub._emit_cue("room-b", cue))  # 另一个房间不受影响

    def test_on_live_event_records_then_emits_cue(self):
        """接线回归：事件先入库，再推一条 cue（同时保留原来的 event 推送）。"""
        from pulse import server as pulse_server
        from pulse.store import Store
        d = tempfile.mkdtemp(prefix="pulse-cue-")
        try:
            store = Store(os.path.join(d, "pulse.db"), autostart=False)
            store.ensure_room("r-cue", title="提词测试")

            class FakeResolver:
                def consider(self, *a, **k):
                    return None

            hub = pulse_server.LiveHub.__new__(pulse_server.LiveHub)
            hub.store = store
            hub.seq = 0
            hub.room_ids = {"lid": "r-cue"}
            hub._enqueue = lambda payload: events.append(payload)
            hub.resolver = FakeResolver()
            hub.viewer_push_ts = {"lid": time.time()}
            hub._cue_seen = {}
            events = []
            hub.on_live_event("lid", {
                "type": "gift", "ts": int(time.time()), "user": dict(RAW_USER),
                "gift_name": "小心心", "gift_count": 1, "diamond_count": 1})
            kinds = [e["type"] for e in events]
            self.assertIn("event", kinds)
            self.assertIn("cue", kinds)
            cue_evt = next(e for e in events if e["type"] == "cue")
            self.assertEqual(cue_evt["cue"]["kind"], "gift")
            self.assertIn("小心心", cue_evt["cue"]["text"])
            store.flush()
            self.assertEqual(len(store.room_viewers("r-cue")), 1)
            store.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
