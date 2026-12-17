# -*- coding: utf-8 -*-
"""单场直播报告：分析 / 渲染 / 归档 / 自动归档钩子的离线回归。

跑法：
    .venv\\Scripts\\python.exe -m unittest tests.test_report -v
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pulse import identity, report  # noqa: E402
from pulse.store import Store  # noqa: E402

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


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pulse-report-")
        self.store = Store(os.path.join(self.dir, "pulse.db"), autostart=False)
        self.out = os.path.join(self.dir, "reports")
        self.room = "7714367995002243867"
        self.other = "7714367995002243999"
        now = int(time.time())
        self.now = now
        self.store.ensure_room(self.room, title="测试直播间", anchor_name="小测试",
                               anchor_uid="64461996577", web_rid="12345678")
        self.normal = identity.normalize_user(dict(NORMAL_USER), ts=now)
        self.masked = identity.normalize_user(dict(MASKED_USER, pay_grade_level=24), ts=now)
        self.store.record_event(self.room, self.normal,
                                {"type": "chat", "content": "主播唱歌真好听", "ts": now})
        self.store.record_event(self.room, self.normal,
                                {"type": "chat", "content": "唱歌太好听了吧", "ts": now + 1})
        self.store.record_event(self.room, self.normal,
                                {"type": "gift", "gift_name": "玫瑰", "gift_count": 3,
                                 "diamond_count": 1, "ts": now + 2})
        self.store.record_event(self.room, self.masked,
                                {"type": "chat", "content": "第一次来 唱歌好听", "ts": now + 3})
        self.store.record_room_stat(self.room, online=50)
        self.store.flush()

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_analyze_uses_real_rows(self):
        data = report.analyze(self.room, db=self.store.path, now=self.now)
        self.assertEqual(data["overview"]["people"], 2)
        self.assertEqual(data["overview"]["diamond"], 3)
        self.assertEqual(data["overview"]["gifts"], 3)
        self.assertEqual(data["overview"]["chats"], 3)
        self.assertEqual(data["overview"]["peak_online"], 50)
        self.assertEqual(data["overview"]["title"], "测试直播间")
        self.assertEqual(data["top_spenders"][0]["name"], "🌈lkic")
        self.assertEqual(data["top_spenders"][0]["diamond"], 3)
        self.assertEqual(data["top_chatty"][0]["chats"], 2)
        words = [w["word"] for w in data["hot_words"]]
        self.assertIn("唱歌", words)
        self.assertEqual(data["speech_usage"]["total"], 0)
        self.assertEqual(data["new_returning"], {"new": 2, "returning": 0})
        # 没有礼物/弹幕的场，不能编数据
        self.assertEqual(report.analyze("no-such-room", db=self.store.path), {})

    def test_new_vs_returning_counts_prior_visits(self):
        self.store.ensure_room(self.other, title="上一场")
        self.store.record_event(self.other, self.normal,
                                {"type": "chat", "content": "上次来过", "ts": self.now - 100})
        self.store.flush()
        data = report.analyze(self.room, db=self.store.path)
        self.assertEqual(data["new_returning"], {"new": 1, "returning": 1})

    def test_render_and_archive_and_read(self):
        data = report.analyze(self.room, db=self.store.path)
        text = report.render(data)
        for marker in ("单场直播报告", "新老观众", "贡献 Top", "弹幕热词", "话术使用", "唱歌"):
            self.assertIn(marker, text)
        meta = report.archive(self.room, db=self.store.path, out_dir=self.out, reason="ended")
        self.assertTrue(meta)
        self.assertTrue(os.path.isfile(os.path.join(self.out, self.room + ".md")))
        self.assertTrue(os.path.isfile(os.path.join(self.out, self.room + ".json")))
        self.assertEqual(meta["reason"], "ended")
        listed = report.list_reports(out_dir=self.out)
        self.assertEqual([m["room_id"] for m in listed], [self.room])
        got = report.read_report(self.room, out_dir=self.out)
        self.assertIn("单场直播报告", got["text"])
        self.assertEqual(got["meta"]["room_id"], self.room)
        self.assertIsNone(report.read_report("missing", out_dir=self.out))

    def test_speech_usage_recorded(self):
        key = self.normal["viewer_key"]
        self.assertTrue(self.store.record_speech_use(self.room, key, "welcome", "欢迎你呀"))
        self.assertTrue(self.store.record_speech_use(self.room, key, "welcome", "再来一句"))
        data = report.analyze(self.room, db=self.store.path)
        self.assertEqual(data["speech_usage"]["total"], 2)
        self.assertEqual(data["speech_usage"]["by_scene"]["welcome"], 2)
        text = report.render(data)
        self.assertIn("欢迎 2 次", text)
        self.assertEqual(self.store.latest_room_for_viewer(key), self.room)

    def test_hub_archive_report_enqueues_ready(self):
        from pulse import server as pulse_server
        hub = pulse_server.LiveHub.__new__(pulse_server.LiveHub)
        hub.store = self.store
        hub._report_dir = lambda: self.out
        events = []
        hub._enqueue = events.append
        meta = hub.archive_report(self.room, reason="ended")
        self.assertTrue(meta)
        self.assertTrue(any(e.get("type") == "report_ready" and e.get("room_id") == self.room
                            for e in events))
        self.assertTrue(os.path.isfile(os.path.join(self.out, self.room + ".md")))

    def test_stop_auto_archives_once(self):
        """手动停止监听会触发自动归档；重复 stop 不会报错 / 重复归档。"""
        from pulse import server as pulse_server

        class FakeLive:
            def __init__(self):
                self.stopped = False

            def stop(self):
                self.stopped = True

        hub = pulse_server.LiveHub.__new__(pulse_server.LiveHub)
        hub.store = self.store
        lid = "12345678"
        live = FakeLive()
        hub.lives = {lid: live}
        hub.room_ids = {lid: self.room}
        hub.threads = {}
        hub.states = {lid: "connected"}
        hub.msgs = {}
        hub.rank_threads = {}
        hub.labels = {lid: "小测试"}
        hub.anchor_info = {}
        hub.pending_meta = {}
        hub.anchors = {}
        hub.active_live = lid
        hub.viewer_push_ts = {}
        hub.online = {}
        hub.audience_tabs = {}
        hub.lock = __import__("threading").Lock()
        hub.clients = set()
        hub._report_dir = lambda: self.out
        events = []
        hub._enqueue = events.append
        hub.stop(lid)
        self.assertTrue(live.stopped)
        self.assertTrue(os.path.isfile(os.path.join(self.out, self.room + ".md")))
        self.assertTrue(any(e.get("type") == "report_ready" for e in events))
        # 第二次 stop：没有 live 了，不应抛异常
        hub.stop(lid)


if __name__ == "__main__":
    unittest.main()
