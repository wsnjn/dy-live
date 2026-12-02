# -*- coding: utf-8 -*-
"""用真实 payload 验证 dy_live.wire 的解析结果。

fixture 来自真实直播间（tests/fixtures/room_rank.bin 等），不是造的数据。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dy_live import wire  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def payload(name):
    path = os.path.join(FIXTURES, name)
    if not os.path.isfile(path):
        raise unittest.SkipTest(f"缺少 fixture: {name}")
    with open(path, "rb") as fh:
        return fh.read()


class WireTest(unittest.TestCase):
    def test_room_rank_has_platform_contribution(self):
        ranks = wire.decode_room_rank(payload("room_rank.bin"))
        self.assertTrue(ranks, "RoomRankMessage 里应该有榜单")
        self.assertTrue(any(r["score"] > 0 for r in ranks), "应该能解出平台贡献分数")
        self.assertTrue(all(r["rank"] > 0 for r in ranks))
        # 分数应随名次递减（榜单本身是排好的）
        scores = [r["score"] for r in ranks if r["rank"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        first = ranks[0]
        self.assertTrue(first["uid"] or first["webcast_uid"])
        self.assertTrue(first["nickname"])

    def test_room_user_seq_online(self):
        seq = wire.decode_room_user_seq(payload("room_user_seq.bin"))
        self.assertGreater(seq["online"], 0)
        self.assertGreaterEqual(seq["total_viewer"], seq["online"])

    def test_user_fields(self):
        ranks = wire.decode_room_rank(payload("room_rank.bin"))
        with_sec = [r for r in ranks if r["sec_uid"]]
        # 普通房间榜单里应该带 sec_uid（神秘人房间才没有，这里不强制）
        for r in ranks:
            self.assertIsInstance(r["uid"], int)
            self.assertIsInstance(r["score"], int)

    def test_varint_roundtrip(self):
        self.assertEqual(wire._read_varint(b"\x96\x01", 0), (150, 2))
        fields = wire.group_fields(b"\x08\x96\x01")
        self.assertEqual(wire._first_int(fields, 1), 150)


if __name__ == "__main__":
    unittest.main()
