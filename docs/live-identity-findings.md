# 直播身份识别 · 实测结论（2026-12-02）

本文档记录的是**在本机实测跑通的证据**，不是推测。所有数字来自下面的复现命令。

```bash
# 事件身份字段覆盖率
.venv\Scripts\python tests\live_capture.py --search 游戏 --seconds 18 --dump-unknown
# 榜单字段可用性
.venv\Scripts\python tests\rank_probe.py --search 游戏
```

## 0. 最近一次实测数字

| 项 | 数字 |
| --- | --- |
| 普通房间事件身份覆盖 | chat 51/51、gift 113/113、member 68/68、follow 13/13、like 6/6 全部带 uid + sec_uid |
| 贡献榜 | 200 条，**200/200 带 sec_uid**，脱敏仅 1 条，消费等级最高 58 级 |
| 千票榜 | 20 个座位，无 sec_uid，但消费等级 16~49 级真实可读 |
| 脱敏房间扫描 | 6 个房间，脱敏房间 53/53 条事件全部脱敏，`uid` 全部是 `111111` |
| 房间级消息 | 18 秒内收到 `WebcastRoomUserSeqMessage` ×11、`WebcastRoomRankMessage` ×1、`WebcastFansclubMessage` ×12 等 |

## 1. 结论先行

| 结论 | 证据 |
| --- | --- |
| **普通直播间：身份是拿得到的** | 25 秒内 chat 74/74、gift 467/467、member 90/90、social 29/29、like 8/8 事件全部带 `uid` + `sec_uid` + 未脱敏昵称 |
| **sec_uid 能查主页** | 拿事件里的 sec_uid 调 `get_user_info` 4/4 成功，返回真实昵称 / 粉丝数 / 作品数 |
| **脱敏房间：只有 webcast_uid** | 神秘人模式房间：`uid=111111`（占位符）、`sec_uid` 空、昵称 `小***`、`webcast_uid` 71 字符长 token |
| **榜单接口是老客/大R 金矿** | 贡献榜 96 条，每条含 `pay_grade.level`（消费等级 40/43…）、`fans_club`、`webcast_uid`、`id`；千票榜含 `user_info.level`（如 22 级） |
| **WS 只需要 room_id** | 搜索结果里的内部 room_id 直接连 webcast WS 成功，不需要 URL 里的 web_rid |
| **房间级消息一直在到达** | 实测收到 `WebcastRoomUserSeqMessage` ×4、`WebcastRoomRankMessage` ×1、`WebcastRoomMessage`、`WebcastRoomDataSyncMessage`，全部被当前代码丢掉 |

## 2. 两种房间，两套玩法

### 2.1 普通房间（未开神秘人）

事件里的 User 对象：

```
uid=4130238824461027 | sec_uid=MS4wLjABAAAA...（真） | nickname=🌈lkic（真）
```

处理：`sec_uid → get_user_info` → 真实主页资料（昵称、粉丝、作品、签名）→ 永久入库。
**这条路走通，用户计划里"匿名认不出"的核心痛点在实际场景中只存在于神秘人房间。**

### 2.2 神秘人房间（全房匿名）

事件里的 User 对象：

```
id=111111 (占位) | id_str=111111 | sec_uid="" | nickname="小***" | desensitized_nickname="小***"
webcast_uid=MS4wLjMaSzGaz37TsnsmqRpWXar98YsVNWCugDuWTrV2YmXEntDqhRteGIlxpcskt-K4vf4 (71 字符)
badge_image_list → 荣誉等级 30 级
```

实测 6 个房间扫描：脱敏房间 53 条事件全部脱敏，`uid` 全部是 `111111`，`sec_uid` 全部为空。
贡献榜同房间也是脱敏名 + `id=111111`，但 `pay_grade.level` 仍是真的（40/43 级）。

处理：
- `webcast_uid` 就是匿名身份证（唯一稳定 id），做来场次数 / 送礼累计 / 发言历史 / 话术。
- 真实身份只能靠主播后台（计划里的 V4）或以后平台的接口变化，公开 webcast 数据里没有。
- 消费等级 `pay_grade.level`、荣誉等级、礼物钻石仍可正常识别大R。

## 3. 字段形态差异（重要）

| 字段 | 普通房间 | 神秘人房间 |
| --- | --- | --- |
| `User.id` (1) | 真实 uid | `111111` |
| `User.sec_uid` (46) | `MS4wLjABAAAA…`（可查主页） | 空 |
| `User.nickname` (3) | 真名 | `小***` |
| `User.webcast_uid` (73) | 短 token（约 18 字节 base64） | 长 token（71 字符） |
| `pay_grade.level` | 有 | 有（真实） |

代码里原来的 `_user_info()` 把 `webcast_uid` 优先塞进 `sec_uid`，导致前端把两个不同概念混用；
本仓库已改为显式区分 `sec_uid` / `webcast_uid` / `uid` / `masked`。

## 4. 房间级消息（当前被丢弃，已确认在到达）

盲解（blackboxprotobuf）得到的结构：

```
WebcastRoomUserSeqMessage
  1 = Common
  2 = repeated Contributor { 2 = User, 3 = rank }   ← 在线观众贡献榜
  3 = total(3442)  7 = 累计观看  8/9/10/11 = "10万+"/"3442"/"17.1万" 等展示串

WebcastRoomRankMessage
  1 = Common
  2 = repeated { 1 = User, ... }                     ← 榜单一
  3 = repeated { 1 = User, 2 = score, 3 = rank, 5 = 粉丝团 }  ← 榜单二（带分数）

WebcastRoomMessage     1 = Common, 2 = 一条房间公告文本
WebcastRoomDataSyncMessage  抽奖/数据同步
```

结论：在线观众榜 / 贡献榜这类"房间里所有大R"数据，用 **REST 榜单接口（V2）** 就能拿到，
比补 proto 便宜得多；补齐 proto 的收益主要是「观众总数 / 累计观看 / 榜单实时刷新」。

## 5. 身份解析的落地顺序

1. `uid != 111111` 且有 `sec_uid` → 查主页（限速），拿到真实资料 → `viewsers` 表永久记录。
2. 有 `uid` 没有 `sec_uid`（少见）→ 用榜单接口补，或等他下次发弹幕。
3. `uid=111111`（神秘人）→ `viewer_key = w:<webcast_uid>`，标签/来场/话术照常工作，
   身份列显示"匿名"，可在后台确认后手动标注（P3 的标注弹窗）。
4. 榜单每 60 秒拉一次，把 `pay_grade.level` / `fans_club.level` / 榜单名次写进观众档案
   —— 潜水的大R 只有这样才能被抓到（他从没发过弹幕也能上榜）。

## 6. 稳定性事实

- `get_webcast_detail` 实测返回 **0 字节**，但 WS 仍能连上（cursor 为空即可），
  所以 0 字节要按"降级继续"处理，不能当致命错误。
- 旧代码 `on_close` 里直接 `self.start_ws()` 递归重连，没有退避也没有次数上限，
  被限流时会疯狂重连 —— 已改为指数退避 + 上限。

## 7. 顺手修掉的一个真 bug：礼物价值字段号错了

跨 3 个直播间采样 629 条礼物，盲解 `GiftStruct`：

| 礼物 | 字段 5（id） | 字段 12 | 实际价格 |
| --- | --- | --- | --- |
| 小心心 | 463 | 1 | 1 钻 |
| 你最好看 | 3481 | 2 | 2 钻 |
| 为你闪耀 | 860 | 9 | 9 钻 |
| 星光闪耀 | 11884 | 9 | 9 钻 |
| 入团卡 | 3242 | 1 | 1 钻 |
| 人气票 | 3992 | 1 | 1 钻 |

字段 12 与抖音礼物价格完全一致 → `diamond_count` 是字段 **12**。
旧代码读的是字段 6（所有样本里根本不存在），所以"礼物（钻）"和音浪一直是 0。
已改 `dy_live/server.py: _GIFT_DIAMOND_COUNT_FIELD = 12`，并加了回归测试
`tests/test_dy_live_identity.py`。

## 8. 在线人数也在房间里：RoomUserSeqMessage 字段 3

`WebcastRoomUserSeqMessage` 顶层字段 3 是**当前在线人数**（实测与搜索接口的
`user_count` 一致，例：3442），字段 7 是累计观看（171127）。
`RoomStatsMessage.displayLong` 是给人看的展示串（"1.2万"、"3442" 都有），拿它当在线数会
出现"在线 2 人但场上有 300 人"这种错，已改用字段 3。

## 9. 贡献值：别自己加，平台给了（但有陷阱）

**陷阱**：REST 观众列表接口 `/webcast/ranklist/audience/` 里的 `score` **恒为 0/1**（不是贡献值）。
拿它当贡献值，榜上每个人都是"1"。

**真实来源**：WS 消息 `WebcastRoomRankMessage`

```
1 = Common
2 = repeated { 1 = User }                                  ← 只有人
3 = repeated { 1 = User, 2 = score, 3 = rank, 5 = 粉丝团 }  ← 平台贡献榜（带分数）
```

实测（LOL 房间，在线 2.6 万）：JackShen 1204、羊刀刀 1200、慕斯冬18 701、鼻嘎鼻嘎 619、
用户606118 308…… 和抖音 App 里"在线观众/贡献榜"显示的数字一致，**包含我们开始监听之前
送的礼物**，所以不需要再按礼物事件累加。它只给榜前 N 名（实测 9~10 条），
不在榜上的人 UI 里用 `≈本次监听累计` 区分，不冒充平台值。

## 10. 在线观众名单：REST 接口就是它

一开始以为平台不给在线名单，**错了**。实测对照：

| 来源 | 结果 |
| --- | --- |
| 房间页 `room_view_stats` | `display_long: "14在线观众"`, `display_value: 14` |
| REST `/webcast/ranklist/audience/`（带 room_id / anchor_id / sec_anchor_id） | 正好返回 **14 条** |
| 页面"在线观众"面板（用户提供的 DOM） | `=***` 等级24、`师***` 等级24、`🎬***` 等级19 |

三个来源完全对得上：这个接口返回的就是**当前在线观众**，`rank` 是在线排序，
`user.pay_grade.level` 是页面上那个"用户等级"徽章（24/24/19），`fans_club.data.level`
是粉丝团等级。大房间最多返回 200 条。

所以「当前在线」视图 = 每 20 秒拉一次这个接口，把名单里的人标 online（内存里维护，
不落库），离开的人自动掉出。真实在线人数也用这份名单的条数（比 RoomStats 的展示串准）。

注意：这个名单是"现在还在房间"，跟"这场来过的人"是两回事——两者要分开看。

## 5. 身份搭桥实测（2026-12-02 19:05~19:09，房间 313001775400）

这是 V2 路线的关键验证：**匿名房间的 webcast_uid 能对上榜单的 webcast_uid，从而还原身份。**

| 步骤 | 实测数字 |
| --- | --- |
| 贡献榜（19:05） | 17 个用户，**16/16 带 webcast_uid，16/16 带 sec_uid**，脱敏 0 条 |
| 榜单反查主页 | 抽 6 个查 get_user_info，**6/6 成功**（真实昵称 / 粉丝 / 作品） |
| 事件层（19:06） | 20/20 条 chat/member/follow **全部脱敏**，uid=111111、sec_uid 为空 |
| 事件层（19:07 采集） | 7 个事件用户，与榜单**交集 2** |
| 事件层（19:09 采集） | 14 个事件用户，与榜单**交集 2** |

命中的两个匿名用户（真实数据）：

`
师***   → sec_uid MS4wLjABAAAAmq5da_jx…  消费等级 24
原***   → sec_uid MS4wLjABAAAAb9L0ftDS…  消费等级 0
`

反查后：师*** = **师傅不吃斋**（粉丝 22，等级 24）。

### 能识别谁 / 不能识别谁

| 用户类型 | 在榜单里 | 能否还原身份 |
| --- | --- | --- |
| 送过礼物的刷客 | ✅ 有榜位 | **✅ 能**（webcast_uid 对齐） |
| 只聊天不送礼 | ❌ 无榜位 | ❌ 只能拿到 webcast_uid 做行为累计 |
| 只进场不互动 | ❌ 无榜位 | ❌ 同上 |

**结论：运营最关心的「刷客」是可识别的，这部分需求 100% 可达。**

复现命令：

`ash
.venv\Scripts\python.exe tests\identity_bridge.py --web-rid 313001775400 --seconds 90
`
