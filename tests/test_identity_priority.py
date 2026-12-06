# -*- coding: utf-8 -*-
"""解析队列优先级回归：当前直播间的人必须排在历史回填前面。"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pulse.identity import IdentityResolver  # noqa: E402
from pulse.store import Store  # noqa: E402


def viewer(key, sec):
    return {"viewer_key": key, "sec_uid": sec, "nickname": key, "masked": False}


class PriorityQueueTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pulse-pri-")
        self.store = Store(os.path.join(self.dir, "t.db"), autostart=False)
        self.resolver = IdentityResolver(self.store, auth_getter=lambda: object())
        # 不启动后台线程，直接检查队列结构
        self.resolver._ensure_thread = lambda: None

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_live_room_jumps_ahead_of_backfill(self):
        r = self.resolver
        r.consider(viewer("backfill-1", "sec-b1"), priority=3)
        r.consider(viewer("backfill-2", "sec-b2"), priority=3)
        r.consider(viewer("chat-1", "sec-c1"), priority=2)
        r.consider(viewer("online-1", "sec-o1"), priority=1)
        r.consider(viewer("bigr-1", "sec-g1"), priority=0)

        order = []
        while True:
            item = r._pop_high()
            if item is None:
                break
            order.append(item[0])
        # 高优先队列：0 → 1 → 2，回填不应出现在里面
        self.assertEqual(order, ["bigr-1", "online-1", "chat-1"])
        # 回填还在低优先队列里，等空档才做（高优先入队时会塞 None 哨兵，不算任务）
        low = []
        while not r._q.empty():
            item = r._q.get_nowait()
            if item is not None:
                low.append(item)
        self.assertEqual(len(low), 2)
        self.assertEqual(sorted(k for k, _ in low), ["backfill-1", "backfill-2"])
        self.assertEqual(len(r._heap), 0)

    def test_dedupe_and_trim_low(self):
        r = self.resolver
        r.consider(viewer("dup", "sec-d"), priority=1)
        r.consider(viewer("dup", "sec-d"), priority=1)
        self.assertEqual(len(r._heap), 1)          # 同一个人只排一次
        for i in range(5):
            r.consider(viewer(f"old-{i}", "sec-x"), priority=3)
        before = r._q.qsize()
        dropped = r._trim_low(3)
        self.assertEqual(dropped, 3)
        self.assertLess(r._q.qsize(), before)


if __name__ == "__main__":
    unittest.main()
