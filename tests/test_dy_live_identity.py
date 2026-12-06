# -*- coding: utf-8 -*-
"""dy_live 用户字段归一化 + 礼物价值字段的回归。

跑法：
    .venv\\Scripts\\python.exe -m unittest tests.test_dy_live_identity -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import static.Live_pb2 as Live_pb2  # noqa: E402
from dy_live.server import _gift_diamond_count, _read_varint_field, _user_info  # noqa: E402


def _badge(alt, level):
    image = Live_pb2.Image()
    image.content.alternative_text = alt
    image.content.level = level
    return image


class GiftValueTest(unittest.TestCase):
    def test_field_12_is_diamond_count(self):
        """实测 GiftStruct.diamond_count 在字段 12（旧代码读字段 6 → 音浪永远是 0）。"""

        class FakeGift:
            def SerializeToString(self):
                # field 12, wire type 0 → tag 0x60；值 9（星光闪耀）
                return b"\x60\x09"

        self.assertEqual(_gift_diamond_count(FakeGift()), 9)
        self.assertEqual(_read_varint_field(b"\x60\x01", 12), 1)
        self.assertEqual(_read_varint_field(b"\x28\x01", 12), 0)   # 只有字段 5

    def test_real_gift_struct_roundtrip(self):
        gift = Live_pb2.GiftStruct()
        gift.id = 3992
        gift.name = "人气票"
        # 手工把 unknown field 12 拼进去，模拟抖音真实响应
        raw = gift.SerializeToString() + b"\x60\x01"
        self.assertEqual(_read_varint_field(raw, 12), 1)

    def test_room_user_seq_online_is_field_3(self):
        """在线人数取 RoomUserSeqMessage 字段 3（实测与搜索接口 user_count 一致）。"""
        # field 3, wire 0 → tag 0x18; 3442 → varint f2 1a
        self.assertEqual(_read_varint_field(b"\x18\xf2\x1a", 3), 3442)
        # 混进字段 7（累计观看 171127）也不能读错
        payload = b"\x18\xf2\x1a" + b"\x38\xf7\xb8\x0a"
        self.assertEqual(_read_varint_field(payload, 3), 3442)
        self.assertEqual(_read_varint_field(payload, 7), 171127)


class UserInfoTest(unittest.TestCase):
    def test_normal_user_keeps_sec_uid(self):
        user = Live_pb2.User()
        user.id = 4130238824461027
        user.nickname = "🌈lkic"
        user.sec_uid = "MS4wLjABAAAAnormal"
        user.webcast_uid = "MS4wLjPEExYSSFR1co"
        user.badge_image_list.append(_badge("荣誉等级30级勋章", 30))
        info = _user_info(user)
        self.assertFalse(info["masked"])
        self.assertEqual(info["uid"], 4130238824461027)
        self.assertEqual(info["sec_uid"], "MS4wLjABAAAAnormal")
        self.assertEqual(info["webcast_uid"], "MS4wLjPEExYSSFR1co")
        # 主键优先用 webcast_uid：同一个人从普通房间到匿名房间不会拆成两行
        self.assertEqual(info["viewer_key"], "w:MS4wLjPEExYSSFR1co")
        self.assertEqual(info["honor_level"], 30)
        self.assertEqual(info["display_name"], "🌈lkic")

    def test_masked_user_falls_back_to_webcast_uid(self):
        user = Live_pb2.User()
        user.id = 111111
        user.nickname = "小***"
        user.desensitized_nickname = "小***"
        user.webcast_uid = "MS4wLjMaSzGaz37TsnsmqRpWXar98YsVNWCugDuWTrV2YmXEntDqhRteGIlxpcskt-K4vf4"
        info = _user_info(user)
        self.assertTrue(info["masked"])
        self.assertEqual(info["sec_uid"], "")
        self.assertTrue(info["viewer_key"].startswith("w:"))
        self.assertEqual(info["display_name"], "小***")
        self.assertEqual(info["honor_level"], 0)


if __name__ == "__main__":
    unittest.main()
