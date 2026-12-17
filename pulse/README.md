# Pulse Console

直播数据监听 + **匿名观众身份识别** + 话术中台（Web 控制台）。

![Pulse Console 数据监听](../docs/pulse-dashboard.png)

点开任意一个观众就是身份卡（真名 / 来场次数 / 消费等级 / 最近发言 / 3 条话术，可一键打开他的抖音主页）：

![身份卡](../docs/pulse-identity-card.png)

## 快速开始

**桌面快捷方式**：双击桌面上的 **「Pulse 直播控制台」** 即可 —— 服务没在跑时它会最小化启动服务、等端口就绪再打开浏览器；服务已经在跑时只开页面（约 1 秒）。想停服务就关掉那个最小化的「Pulse Server」窗口。

```bash
# 或者手动
启动Pulse控制台.bat
.venv\Scripts\python -m pulse.server    # 只想要服务、不打开浏览器
# 浏览器打开 http://localhost:8765

# 没在播的时候
# 页面是真空态（不造数据）；点右栏「快捷打开」可以直接打开某个用户主页 / 直播间
```

## 端口

| 端口 | 用途 |
| --- | --- |
| 8765 | 静态前端页面（`pulse/static`） |
| 8766 | WebSocket（实时事件 + 观众/身份/话术指令 + 私信 + 采集） |

## 这版新增了什么

核心问题：直播间里认不出刷客是谁。实测结论（详见 `docs/live-identity-findings.md`）：

| 场景 | 实测结果 | 产品动作 |
| --- | --- | --- |
| 普通房间 | chat/gift/member/like/follow 事件 **100% 带 uid + sec_uid + 未脱敏昵称** | `sec_uid → 主页接口` 拿真实资料，永久入库 |
| 神秘人房间 | `uid=111111`、`sec_uid` 空、昵称 `小***`，只剩 `webcast_uid` | 用 `webcast_uid` 建匿名身份证（来场/送礼/发言/话术照常） |
| 榜单 | 贡献榜 200 条，`pay_grade.level` 最高 58 级，普通房间带 sec_uid | 每 60 秒轮询，抓"从没发过弹幕的大R" |

## 场上人名单的口径

- **本场来过**（默认）：这场直播里出现过的所有人，含已经离开的；按贡献排序，最多列前 300。
- **当前在线**：来自平台「在线观众」列表（`/webcast/ranklist/audience/`，每 20 秒刷新），
  和抖音页面上的在线观众完全一致；离开的人会自动掉出，行首有绿点。
- **1000贡献用户 / 高等级用户**：对应平台在线观众面板的另两个 tab
  （`/webcast/ranklist/paygrade_seats/` 的 `seats_type=2` / `1`），带人数，分组按等级区间。
- **贡献列**：优先显示平台贡献榜（`WebcastRoomRankMessage` 字段 3）给的真实贡献值，
  含开始监听之前送的礼物；平台榜单只给前 N 名，不在榜上的人显示 `≈本次监听累计`。

## 数据流

```
dy_live/server.py（DouyinLive：事件归一化 + 退避重连 + 未解码消息回调）
        │
        ▼
pulse/server.py（LiveHub）
        ├── pulse/store.py     SQLite：rooms / visits / viewers / events / speech_templates
        ├── pulse/identity.py  uid/sec_uid/匿名 webcast_uid 三态解析 + 榜单解析 + 限速查主页
        ├── pulse/rules.py     六类标签（新客/常客/大R/话痨/潜水/黑粉，阈值可配）
        └── pulse/speech.py    3 条欢迎 / Q人 / 维护话术（带最近话题与礼物）
        │  WebSocket
        ▼
pulse/static/app.js（KPI / 场上人名单 / 身份卡抽屉 / 大R榜 / 弹幕流 / 趋势图）
```

## WebSocket 指令

| 方向 | 指令 | 说明 |
| --- | --- | --- |
| → | `{"type":"start","live_id":"…"}` | 监听直播间（19 位内部 room_id 也直接支持） |
| → | `{"type":"stop","live_id":"…"}` | 停止 |
| → | `{"type":"viewers","live_id":"…"}` | 拉场上人名单 |
| → | `{"type":"viewer_detail","viewer_key":"…"}` | 拉身份卡（含 3 条话术） |
| → | `{"type":"history","viewer_key":"…","days":30}` | 来场历史 |
| → | `{"type":"speech","viewer_key":"…"}` | 换一批话术 |
| → | `{"type":"identity","viewer_key":"…","payload":{…}}` | 手工标注真实身份 |
| → | `{"type":"resolve","viewer_key":"…"}` | 主动查一次主页 |
| → | `{"type":"export"}` | 导出身份表 CSV 到 `datas/identity_export.csv` |
| ← | `event` / `viewers` / `viewer_detail` / `identity_found` / `rank` / `auth` / `pk` / `status` | 推送 |

## 本地数据

- SQLite：`datas/pulse.db`（`.gitignore` 已忽略 `datas/`）
- 身份导出：`datas/identity_export.csv`
- 探针报告：`datas/captures/<时间>/report.json`

## 取证工具

```bash
# 抓 18 秒事件：方法计数 + uid/sec_uid/脱敏 覆盖率 + 结论
.venv\Scripts\python tests\live_capture.py --search 游戏 --seconds 18

# 盲解未定义消息（RoomUserSeq / RoomRank / 房间公告…）
.venv\Scripts\python tests\live_capture.py --search 游戏 --dump-unknown

# 榜单探针：贡献榜 / 千票榜 有没有消费等级、脱敏比例
.venv\Scripts\python tests\rank_probe.py --search 游戏
```

## 功能面板

| 面板 | 说明 |
| --- | --- |
| 数据监听 | ① 实时概览 KPI ② 场上人名单（点人开身份卡）③ 身份卡（真名/来场/消费等级/最近发言/3 条话术/标注）④ 大R榜 ⑤ 弹幕流 ⑥ 趋势图 |
| 数据采集 | 搜索作品 / 用户 / 直播 / 用户全部作品 |
| 私信 | WebSocket 实时接收 + 主动发送（对方 uid 或主页链接） |
| 设置 | 协议 / 端口信息 |

## 说明与边界

- 未配置 `.env` 的 `DY_COOKIES` 时页面为空态，顶部会挂红条提示；配置后重启即可。
- 所有数据只落本机 SQLite，不对外传输。
- 默认不做账号自动化：不自动关注 / 点赞 / 送礼 / 发私信（私信只有手动点发送）。
  唯一例外是「直播巡场」：**必须由你手动点开始**，才会用已登录浏览器在直播间里发一句固定弹幕。
- 神秘人房间的真实身份公开接口拿不到，需要在主播后台确认后点「标注身份」一次性记录；下次他再来会自动匹配。

## 直播巡场（自动发弹幕）

用途：像真人一样一间间进直播间，在弹幕输入框里发一句固定话术，把结果打回控制台。

- 入口：数据监听页 KPI 下方「直播巡场」卡片（话术 / 目标间数 / 间隔秒数 / 范围 / 排除词 / 开始 / 停止 + 实时日志）。
- **只走「推荐流」**：首页推荐是账号大数据推的（个播 · 颜值 · 聊天），不再跨到舞蹈/游戏等分类；
  可选「推荐流 + 聊天分类」多拿一些房间。团播、连麦、PK、游戏等按「排除词」过滤（默认已填）。
- 实现：`pulse/livebot.py`，CDP 驱动**同一个已登录浏览器**（登录态就是私信那个账号）：
  按坐标点输入框 → 注入文字 → 回车 → 读弹幕区确认回显 → 下一间。
- 浏览器：复用 `~/.dsh/douyin-browser/cli-profile`（Edge），没调试端口时自动拉起；端口 9222。
- WS：`livebot_start {text, max_rooms, interval_min, interval_max, mode, exclude}` / `livebot_stop` / `livebot_status`。
  `mode=recommend`（默认）或 `chat`；`exclude` 是逗号分隔的排除词。
- 命令行：`python -m pulse.livebot --discover`（列房间）、`--send "话术" --confirm`（当前房间发一条）。

边界与风险（务必读）：

1. 发出去的是**真实公开弹幕**，用你自己的账号，平台可能判营销/刷屏并限流、禁言。
2. 建议间隔 ≥ 12 秒、每轮 ≤ 20 间、话术别硬广；只在自家公会主播房间跑更安全。
3. 页面出现登录失效 / 人机验证会立即停止并写进日志，不会硬撞。
4. 本模块不读取、不保存账号密码；cookie 仍在浏览器 profile 里。

## 单场报告（自动归档）— 2026-12-17

- 触发：手动停止监听 / 换房间 / 下播或断线结束 → `LiveHub.archive_report()` → 写 `datas/reports/<room_id>.md`（Markdown）+ `<room_id>.json`（索引元数据）。同一场重复触发是覆盖刷新。
- 历史页「房间记录」每行有「📄 查看报告 / 📄 生成报告」→ 弹窗看 Markdown，可复制、可重新生成。
- 命令行：`.venv\Scripts\python.exe -m pulse.report --room <room_id>`（打印）、`--save`（归档）、`--list`（已归档）。
- 内容全部来自真实库数据：概览（观众 / 弹幕 / 礼物钻 / 点赞 / 峰值在线）、新/老观众、分层计数、贡献 Top、活跃 Top、弹幕热词、礼物构成、话术使用、下播建议。
- 「话术使用」来自身份卡里点「复制」的真实点击（新增 `speech_usage` 表）；没点过就是 0，不编。
- WS：`rooms_history` 每行带 `has_report` / `report_generated_at`；`report_get {room_id}`；`report_generate {room_id}`；`reports_list`；归档成功推 `report_ready`。

## 实时提词（事件驱动，规则版）— 2026-12-17

- `pulse/cues.py` + `pulse/intent.py`：进场(member) / 送礼(gift) / 关注(follow) / 弹幕意图(chat) / PK 开始·结束 → WebSocket `cue` → 数据监听页「实时提词」卡片（带「为什么现在说」和「复制」按钮）。
- 弹幕意图（规则）：问价 / 求关注 / 夸赞 / 调侃 / 接梗 / 提问；没命中不硬凑。
- 只推建议，**不会自动发送**；同类提词有节流（进场 8s / 送礼 1.5s / 关注 2s / 弹幕 1s / PK 1s）。
- 连麦 / 展馆 / 首车未完成：还没有可靠 WS 字段，暂不推（别拿猜测当数据）。
- 测试：`tests/test_report.py`、`tests/test_cues.py`；全量 57 个通过。
