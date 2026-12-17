/* ============================================================
   Pulse Console · 前端逻辑（多直播间 / 真实数据）
   ============================================================ */
"use strict";

const $ = (id) => document.getElementById(id);
// 浅色主题调色板（与 theme-light.css 一致）。深色主题下原来的紫蓝在白色背景上对比度不足，
// 这里统一换成设计系统里的语义色，图表/徽章/Tag 都从这里取色。
const C = {
  primary: "#2563eb", primary2: "#3b82f6", cyan: "#0891b2",
  coral: "#dc2626", amber: "#d97706", muted: "#6b7280", dim: "#9ca3af", rose: "#db2777",
};
const EVENT_COLOR = { chat: C.primary, gift: C.amber, member: C.muted, like: C.cyan, follow: C.amber, room: C.primary2 };

// 礼物价值（钻石数 diamond_count）由后端从 WebSocket 原始 protobuf 的
// GiftStruct.diamond_count（字段号 12，实测：小心心=1 / 你最好看=2 / 星光闪耀=9）提取，
// 不再本地硬编码价格表。

function hexToRgba(hex, a) {
  const h = hex.replace("#", "");
  return `rgba(${parseInt(h.slice(0, 2), 16)},${parseInt(h.slice(2, 4), 16)},${parseInt(h.slice(4, 6), 16)},${a})`;
}
function hashStr(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
  return Math.abs(h >>> 0);
}
function esc(s) { return String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function timeStr(ts) { const d = new Date(ts); const p = n => String(n).padStart(2, "0"); return p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds()); }
function fmtDur(sec) { const p = n => String(n).padStart(2, "0"); return p(Math.floor(sec / 3600)) + ":" + p(Math.floor(sec / 60) % 60) + ":" + p(sec % 60); }

// ---------------- 状态（多直播间） ----------------
const State = {
  connected: false, activeId: null, rooms: {}, order: [], startTs: Date.now(),
  viewMode: "all",
  viewerPage: 0,   // 观众榜当前页（一页 20 条）
};
function newRoom(id) {
  return {
    liveId: id, state: "idle", message: "", online: 0, lastOnlineTs: 0,
    counters: { chat: 0, gift: 0, giftValue: 0, like: 0, follow: 0, member: 0 },
    buckets: [], words: {}, viewers: {}, timeline: [], danmaku: [], lastDm: null,
    pkEvents: [], pkLatest: null,
    serverViewers: [], kpi: {}, rankTop: [], cues: [],
  };
}
function getRoom(id) {
  if (!State.rooms[id]) { State.rooms[id] = newRoom(id); State.order.push(id); }
  return State.rooms[id];
}
function activeRoom() { return State.activeId ? State.rooms[State.activeId] : null; }

function ensureBucket(room) {
  const now = Math.floor(Date.now() / 1000);
  const last = room.buckets[room.buckets.length - 1];
  if (!last || last.t < now) {
    room.buckets.push({ t: now, chat: 0, gift: 0, like: 0, member: 0, online: 0 });
    if (room.buckets.length > 120) room.buckets.shift();
  }
}
function curBucket(room) { ensureBucket(room); return room.buckets[room.buckets.length - 1]; }
function lastN(room, n) { return room.buckets.slice(-n); }
function bucketHeat(b) { return (b.chat || 0) + (b.gift || 0) * 3 + (b.like || 0) + (b.member || 0); }
function ratePerMin(room) { return lastN(room, 60).reduce((s, b) => s + (b.chat || 0), 0); }

function extractWords(text) {
  const words = [];
  const parts = (text || "").split(/[^\u4e00-\u9fa5a-zA-Z0-9]+/);
  for (const p of parts) {
    if (!p) continue;
    if (/^[\u4e00-\u9fa5]+$/.test(p)) {
      if (p.length <= 4) words.push(p);
      else for (let i = 0; i < p.length - 1; i++) words.push(p.slice(i, i + 2));
    } else if (p.length >= 2) words.push(p.toLowerCase());
  }
  return words;
}

// ---------------- 几何头像 / 神秘人 ----------------
const SHAPES = ["circle", "square", "triangle", "diamond", "hex", "ring"];
function avatarSVG(key, isAnonymous) {
  if (isAnonymous) {
    return '<svg width="30" height="30" viewBox="0 0 30 30" xmlns="http://www.w3.org/2000/svg">' +
      '<rect x="3" y="3" width="24" height="24" rx="7" fill="#232840"/>' +
      '<circle cx="15" cy="14" r="7" fill="#454c6e"/>' +
      '<circle cx="12" cy="13" r="1.4" fill="#0f141e"/><circle cx="18" cy="13" r="1.4" fill="#0f141e"/>' +
      '<path d="M11.5 17.5 Q15 20 18.5 17.5" stroke="#0f141e" stroke-width="1.4" fill="none"/>' +
      '<text x="15" y="27.5" font-size="7" text-anchor="middle" fill="#8a90a6">神秘</text></svg>';
  }
  const h = hashStr(key || "u");
  const shape = SHAPES[h % SHAPES.length];
  const hue = (h * 37) % 360;
  const c1 = `hsl(${hue},72%,62%)`, c2 = `hsl(${(hue + 45) % 360},72%,48%)`;
  const gid = "av" + h;
  const initial = (key || "?").slice(0, 1).toUpperCase();
  let path = "";
  if (shape === "circle") path = '<circle cx="15" cy="15" r="12"/>';
  else if (shape === "square") path = '<rect x="4" y="4" width="22" height="22" rx="4"/>';
  else if (shape === "triangle") path = '<polygon points="15,3 27,27 3,27"/>';
  else if (shape === "diamond") path = '<polygon points="15,2 28,15 15,28 2,15"/>';
  else if (shape === "hex") path = '<polygon points="15,3 26,9.5 26,20.5 15,27 4,20.5 4,9.5"/>';
  else path = '<circle cx="15" cy="15" r="11" fill="none" stroke="url(#' + gid + ')" stroke-width="5"/>';
  return '<svg width="30" height="30" viewBox="0 0 30 30" xmlns="http://www.w3.org/2000/svg">' +
    '<defs><linearGradient id="' + gid + '" x1="0" y1="0" x2="1" y2="1">' +
    '<stop offset="0" stop-color="' + c1 + '"/><stop offset="1" stop-color="' + c2 + '"/>' +
    '</linearGradient></defs>' + path +
    '<text x="15" y="19" font-size="11" text-anchor="middle" fill="#fff" font-family="Inter,sans-serif" font-weight="600">' + initial + '</text></svg>';
}

// ---------------- 粉丝画像 ----------------
function isMystery(u) { return !!(u.is_anonymous || u.mystery_man); }
function displayName(u) { return isMystery(u) ? (u.desensitized_nickname || "神秘人") : (u.nickname || "神秘人"); }
function fanClubLevel(u) {
  for (const b of (u.badges || [])) {
    const t = ((b.name || "") + (b.alt || "")).toLowerCase();
    if (/粉丝团|粉丝牌|灯牌|fans|club|粉丝/.test(t) && b.level) return b.level;
  }
  return null;
}
function roleBadges(u) {
  const out = [];
  const raw = ((u.badges || []).map(b => (b.name || "") + (b.alt || "")).join(" ").toLowerCase());
  if (/舰长|船长/.test(raw)) out.push({ cls: "captain", text: "舰长" });
  else if (/总督/.test(raw)) out.push({ cls: "captain", text: "总督" });
  else if (/提督/.test(raw)) out.push({ cls: "captain", text: "提督" });
  if (/房管|管理|moderator/.test(raw)) out.push({ cls: "moderator", text: "房管" });
  if (/铁粉|iron/.test(raw)) out.push({ cls: "moderator", text: "铁粉" });
  return out;
}
function viewerKey(u) { return u.sec_uid || ("nick:" + (u.nickname || "匿名")); }

function upsertViewer(room, u, score) {
  const key = viewerKey(u);
  let v = room.viewers[key];
  if (!v) {
    v = room.viewers[key] = {
      key, nickname: u.nickname || "", sec_uid: u.sec_uid || "",
      mystery: isMystery(u), desensitized: u.desensitized_nickname || "",
      level: 0, isFollower: false, fanClub: 0, roles: [],
      totalRecharge: 0, payScore: 0, consumeLevel: 0, watchMonth: 0,
      chatCount: 0, giftCount: 0, giftValue: 0, gifts: {}, likeCount: 0, lastEvent: "", lastTs: 0, score: 0,
    };
  }
  v.nickname = u.nickname || v.nickname;
  v.mystery = v.mystery || isMystery(u);
  v.desensitized = u.desensitized_nickname || v.desensitized;
  v.level = u.level || v.level;
  v.isFollower = v.isFollower || !!u.is_follower;
  v.fanClub = fanClubLevel(u) || v.fanClub;
  v.roles = roleBadges(u);
  v.totalRecharge = u.total_recharge_diamond_count || v.totalRecharge;
  v.payScore = u.pay_score || u.pay_scores || v.payScore;
  v.consumeLevel = u.consume_diamond_level || v.consumeLevel;
  v.watchMonth = u.watch_duration_month || v.watchMonth;
  v.score += score;
  v.lastTs = Date.now();
  return v;
}
function importance(v) {
  let s = v.giftValue * 10 + v.score;
  if (v.fanClub) s += 500;
  if (v.isFollower) s += 200;
  return s;
}

// ---------------- 事件摄入 ----------------
function ingest(ev, liveId) {
  ev = ev || {};
  const room = getRoom(liveId);
  const t = ev.type, u = ev.user || {};
  ensureBucket(room);
  if (t === "chat") {
    room.counters.chat++; curBucket(room).chat++;
    for (const w of extractWords(ev.content)) room.words[w] = (room.words[w] || 0) + 1;
    const v = upsertViewer(room, u, 1); v.chatCount++; v.lastEvent = "💬 " + (ev.content || "");
  } else if (t === "gift") {
    const gname = ev.gift_name || "礼物";
    const gcount = ev.gift_count || 1;
    const gval = ev.diamond_count || 0;   // 真实钻石数（价值），来自后端
    room.counters.gift++; room.counters.giftValue += gval * gcount;
    curBucket(room).gift++;
    const v = upsertViewer(room, u, 2 + gcount);
    v.giftCount += gcount;
    v.giftValue += gval * gcount;
    const g = v.gifts[gname] || (v.gifts[gname] = { count: 0, value: gval });
    g.count += gcount; g.value = gval;
    v.lastEvent = "🎁 " + gname + " ×" + gcount;
  } else if (t === "like") {
    room.counters.like++; curBucket(room).like++;
    const v = upsertViewer(room, u, 1); v.likeCount += (ev.count || 1);
    v.lastEvent = "❤️ 点赞 ×" + (ev.count || 0);
  } else if (t === "member") {
    room.counters.member++; curBucket(room).member++;
    upsertViewer(room, u, 1).lastEvent = "👤 进场";
  } else if (t === "follow") {
    room.counters.follow++;
    const v = upsertViewer(room, u, 2); v.isFollower = true; v.lastEvent = "⭐ 关注了主播";
  } else if (t === "room") {
    // 在线人数只认后端从 RoomUserSeqMessage 字段 3 解出来的精确值；
    // RoomStatsMessage 的展示串（"1.2万"）不可靠，不再拿它当在线数。
    if (ev.online) { room.online = Number(ev.online) || room.online; room.lastOnlineTs = Date.now(); }
    if (ev.total_viewer) room.totalViewer = Number(ev.total_viewer) || room.totalViewer;
  }
  pushTimeline(room, ev);
  appendDanmaku(room, ev);
  pulseIsland();
}

// ---------------- 时间线 ----------------
function pushTimeline(room, ev) {
  const u = ev.user || {};
  const nick = displayName(u);
  let text = "", color = EVENT_COLOR[ev.type] || C.muted;
  if (ev.type === "chat") text = `<b>${esc(nick)}</b> : ${esc(ev.content || "")}`;
  else if (ev.type === "gift") text = `<b>${esc(nick)}</b> 送出 💎${esc(ev.gift_name || "礼物")} ×${ev.gift_count || 1}`;
  else if (ev.type === "member") text = `<b>${esc(nick)}</b> 进入直播间`;
  else if (ev.type === "like") text = `<b>${esc(nick)}</b> 点赞 ×${ev.count || 0}`;
  else if (ev.type === "follow") text = `<b>${esc(nick)}</b> 关注了主播 🎉`;
  else if (ev.type === "room") text = `房间：${esc(ev.display || "")}`;
  else return;
  room.timeline.push({ ts: Date.now(), text, color });
  if (room.timeline.length > 120) room.timeline.shift();
}
function renderTimeline(room) {
  const box = $("timelineList");
  if (!box) return;               // 时间线卡片在浅色版里被移除，缺元素时不要抛错打断主循环
  if (!room) { box.innerHTML = ""; return; }
  box.innerHTML = room.timeline.map(it =>
    `<div class="tl-item"><span class="tl-dot" style="background:${it.color};box-shadow:0 0 8px ${it.color}"></span>` +
    `<span class="tl-time">${timeStr(it.ts)}</span><span class="tl-text">${it.text}</span></div>`).join("");
  box.scrollTop = box.scrollHeight;
}

// ---------------- 弹幕流 ----------------
function appendDanmaku(room, ev) {
  const u = ev.user || {}, key = viewerKey(u);
  const last = room.danmaku[room.danmaku.length - 1];
  if (ev.type === "chat" && last && last.key === key && last.content === ev.content && Date.now() - last.ts < 6000) {
    last.count++; return;
  }
  room.danmaku.push({ key, content: ev.content, ev, ts: Date.now(), count: 1 });
  if (room.danmaku.length > 300) room.danmaku.shift();
  appendMini(room, ev);
}
function dmHTML(item) {
  const ev = item.ev, u = ev.user || {};
  const key = viewerKey(u), nick = displayName(u);
  let content = "";
  if (ev.type === "chat") content = `<span class="dm-content">${esc(ev.content || "")}</span>` + (item.count > 1 ? `<span class="dm-count"> ×${item.count}</span>` : "");
  else if (ev.type === "gift") content = `<span class="dm-content gift-txt">💎 ${esc(ev.gift_name || "礼物")} ×${ev.gift_count || 1} → ${esc((ev.to_user || {}).nickname || "主播")}</span>`;
  else if (ev.type === "member") content = `<span class="dm-content">进入直播间</span>`;
  else if (ev.type === "like") content = `<span class="dm-content">点赞 ×${ev.count || 0}</span>`;
  else if (ev.type === "follow") content = `<span class="dm-content">关注了主播 🎉</span>`;
  else if (ev.type === "room") content = `<span class="dm-content">房间热度：${esc(ev.display || "")}</span>`;
  const meta = u.sec_uid ? `<div class="dm-meta">${esc(u.sec_uid)}</div>` : "";
  return `<div class="dm${ev.type === "gift" ? " gift" : ""}"><div class="avatar">${avatarSVG(key, isMystery(u))}</div><div class="dm-body"><div class="dm-line"><span class="dm-nick">${esc(nick)}</span></div>${content}${meta}</div><span class="dm-time">${timeStr(item.ts)}</span></div>`;
}
function renderDanmaku(room) {
  const list = $("danmakuList");
  const follow = $("danmakuFollow").dataset.on === "1";
  const prev = list.scrollTop;
  list.innerHTML = room ? room.danmaku.map(dmHTML).join("") : "";
  if (follow) list.scrollTop = list.scrollHeight; else list.scrollTop = Math.min(prev, list.scrollHeight);
}

// ---------------- 迷你弹幕窗 ----------------
function appendMini(room, ev) {
  const box = $("miniList");
  if ($("miniWindow").hidden) return;
  const u = ev.user || {}, nick = displayName(u);
  let html;
  if (ev.type === "chat") html = `<b>${esc(nick)}</b> : ${esc(ev.content || "")}`;
  else if (ev.type === "gift") html = `<b>${esc(nick)}</b> 送出 <span class="gift">💎${esc(ev.gift_name || "礼物")} ×${ev.gift_count || 1}</span>`;
  else if (ev.type === "member") html = `<b>${esc(nick)}</b> 进入直播间`;
  else if (ev.type === "like") html = `<b>${esc(nick)}</b> 点赞 ×${ev.count || 0}`;
  else if (ev.type === "follow") html = `<b>${esc(nick)}</b> 关注了主播 🎉`;
  else return;
  const n = document.createElement("div");
  n.className = "mini-msg"; n.innerHTML = html;
  box.appendChild(n);
  while (box.children.length > 60) box.removeChild(box.firstChild);
  box.scrollTop = box.scrollHeight;
}

// ---------------- 直播间标签页 ----------------
function renderTabs() {
  const box = $("roomTabs");
  const ids = State.order.filter(id => id && State.rooms[id]);
  if (!ids.length) { box.innerHTML = ""; return; }
  box.innerHTML = ids.map(id => {
    const r = State.rooms[id];
    const st = r.state;
    const label = r.label ? esc(r.label) : ("直播间 " + esc(id));
    // 标签上带人数/已知身份数，多房间时一眼能看出哪个房间有料
    const viewers = (r.serverViewers || []).length;
    const known = (r.serverViewers || []).filter(v => v.real_nickname).length;
    const meta = viewers
      ? `<span class="rt-meta">${viewers}${known ? " · ✅" + known : ""}</span>`
      : "";
    const stateText = st === "listening" ? "监听中" : st === "connecting" ? "连接中" : st === "error" ? "异常" : "";
    return `<div class="room-tab ${id === State.activeId ? "active" : ""} ${st}" data-id="${esc(id)}" title="${esc(label)} · ${esc(stateText)}${viewers ? " · " + viewers + " 人" : ""}">` +
      `<span class="rt-dot"></span><span class="rt-label">${label}</span>${meta}` +
      `<button class="rt-close" data-close="${esc(id)}">✕</button></div>`;
  }).join("");
  renderAnchorChip();
}

// 当前主播：昵称 + 主页链接（内部 room_id 启动时用搜索/页面带回来的信息兜底）
function renderAnchorChip() {
  const el = $("anchorChip");
  if (!el) return;
  const room = State.rooms[State.activeId] || {};
  const a = room.anchor || {};
  if (!a.name) {
    el.hidden = true;
    el.removeAttribute("href");
    return;
  }
  el.hidden = false;
  el.href = a.profile_url || (a.sec_uid ? "https://www.douyin.com/user/" + a.sec_uid : "#");
  el.title = a.profile_url || a.sec_uid ? "打开主播抖音主页" : "没有拿到主播 sec_uid，暂时不能跳转";
  const uid = a.uid ? `<span class="ac-sub">UID ${esc(a.uid)}</span>` : "";
  const go = el.href && el.href !== "#" ? `<span class="ac-go">主页 ↗</span>` : `<span class="ac-sub">无 sec_uid</span>`;
  el.innerHTML = `<span class="ac-ico">🎙</span>主播：<b>${esc(a.name)}</b>${uid}${go}`;
}

// ---------------- KPI ----------------
function easeOutExpo(p) { return p === 1 ? 1 : 1 - Math.pow(2, -10 * p); }
function animateNumber(el, to, dur) {
  const from = parseFloat(el.dataset.v || "0");
  if (from === to) { el.dataset.v = to; return; }
  el.dataset.v = to;
  const t0 = performance.now();
  function step(t) {
    // p 必须夹在 [0,1]：headless/虚拟时间下 rAF 的 t 可能小于 t0，
    // 负的 p 会让 easeOutExpo 指数放大成几百万的负数（截图里那串 -364,619 就是这么来的）
    const p = Math.max(0, Math.min(1, (t - t0) / (dur || 600)));
    const val = from + (to - from) * easeOutExpo(p);
    el.textContent = Math.round(val).toLocaleString("zh-CN");
    if (p < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
  el.parentElement.classList.remove("flash");
  void el.parentElement.offsetWidth;
  el.parentElement.classList.add("flash");
}
function renderKPI(room) {
  if (!room) return;
  const k = room.kpi || {};
  const online = k.online_exact ? (k.online || 0) : (room.online || k.online || 0);
  const viewers = k.viewers || 0;
  const identified = k.identified || 0;
  animateNumber($("kpiOnlineVal"), online, 400);
  animateNumber($("kpiViewerVal"), viewers, 400);
  animateNumber($("kpiGiftVal"), k.diamond || room.counters.giftValue || 0, 400);
  animateNumber($("kpiChatVal"), k.chat || room.counters.chat, 400);
  animateNumber($("kpiIdentVal"), identified, 400);
  animateNumber($("kpiMaskVal"), k.masked || 0, 400);
  $("kpiOnlineSub").textContent = k.online_exact
    ? "● 平台在线观众列表（20s 刷新）"
    : (online ? "● 直播中" : "未取到在线");
  $("kpiViewerSub").textContent = viewers
    ? "已入库 " + viewers + " 人" + (k.listed && k.listed < viewers ? " · 列表显示前 " + k.listed : "")
    : "等待观众事件";
  $("kpiGiftSub").textContent = "本场礼物 " + (k.gift || room.counters.gift) + " 件";
  $("kpiChatSub").textContent = "本场弹幕 " + (k.chat || room.counters.chat);
  $("kpiIdentSub").textContent = viewers
    ? Math.round(identified / viewers * 100) + "% 认出真名"
    : "等待解析";
  $("kpiMaskSub").textContent = (k.masked || 0) ? "匿名身份证 + 后台确认" : "暂无匿名用户";
  $("imsRate").textContent = ratePerMin(room);
  $("imsOnline").textContent = online || "--";
  $("imsGift").textContent = k.gift || room.counters.gift;
  renderKpiLike((room && room.kpi) || {});
  // 「已识别」口径：没真名但有 UID 时改叫「有 UID」，避免看着像 0
  {
    const card = document.querySelector('[data-kpi="identified"] .kpi-label');
    if (card) {
      const real = k.identified || 0, uid = k.with_uid || 0;
      card.textContent = real > 0 ? "已识别真名" : (uid > 0 ? "有 UID" : "已识别真名");
    }
  }
}

// ---------------- 场上人名单（以服务端库里的人为准） ----------------
// 服务端每 2.5 秒推一次 viewers：来场次数、30 天贡献、身份解析结果都在那边算好，
// 前端只负责筛选和渲染，避免"前端一套口径、库里一套口径"。
let selectedKey = null;
let speechScene = "welcome";
const detailCache = {};

function tagHTML(tags) {
  if (!tags || !tags.length) return '<span class="cell-dim">—</span>';
  return '<span class="tag-tags">' +
    tags.map(t => `<span class="tag ${esc(t.cls || "")}">${esc(t.label || t.key)}</span>`).join("") +
    "</span>";
}
function userBadges(v) {
  const out = [];
  if (v.pay_grade_level) out.push(`<span class="badge consume">消费${v.pay_grade_level}</span>`);
  if (v.honor_level) out.push(`<span class="badge level">荣誉${v.honor_level}</span>`);
  if (v.fan_club_level) out.push(`<span class="badge fanclub">灯牌${v.fan_club_level}</span>`);
  if (!out.length && v.follower_count > 0) out.push(`<span class="badge often">粉${v.follower_count}</span>`);
  return out.length ? `<span class="v-badges">${out.join("")}</span>` : "";
}
// 抖音主页链接：只有拿到 sec_uid 才能拼（webcast_uid / uid=111111 都跳不过去）
function profileUrl(v) {
  if (v && v.profile_url) return v.profile_url;
  const sec = (v && (v.sec_uid || (String(v.viewer_key || "").startsWith("s:") ? String(v.viewer_key).slice(2) : ""))) || "";
  return sec ? `https://www.douyin.com/user/${sec}` : "";
}
function profileLink(v, label = "主页") {
  const url = profileUrl(v);
  if (!url) return "";
  return `<a class="profile-link" href="${esc(url)}" target="_blank" rel="noreferrer" title="打开抖音主页" onclick="event.stopPropagation()">${esc(label)} ↗</a>`;
}
function identityCell(v) {
  if (v.identity_status === "known") {
    return `<span class="id-known" title="${esc(v.real_nickname || "")}">✅ ${esc(v.real_nickname || v.name)}</span>${profileLink(v)}`;
  }
  // 有真实 uid（不是 111111）说明平台没把身份证抹掉，只是还没解析出真名
  const realUid = v.uid && String(v.uid) !== "111111" && String(v.uid) !== "0";
  if (realUid) {
    return `<span class="id-uid" title="拿得到真实 uid（${esc(String(v.uid))}），待解析或等主页接口">🔑 有 UID</span>`;
  }
  if (v.masked) return '<span class="id-masked" title="平台只下发脱敏昵称，uid=111111，没有 sec_uid">🔒 真匿名</span>';
  if (v.identity_status === "pending") return '<span class="id-pending">待解析</span>';
  return '<span class="cell-dim">未知</span>';
}
function viewerRow(v) {
  // 有真实昵称就显示真实昵称（真名在上、脱敏名放小字），这样一眼能认人并能跳主页
  const name = v.real_nickname || v.name || "匿名";
  const maskedName = v.real_nickname && v.nickname && v.nickname !== v.real_nickname ? `（${v.nickname}）` : "";
  const visit = `<span class="v-visits">${v.visits_30d > 1 ? "第" + v.visits_30d + "次" : "第1次"}</span>`;
  // 贡献：优先用平台榜单给的贡献值（含开始监听前送的礼物）；
  // 平台没给这个人（不在榜上）时，退回"本次监听累计"，并用 ≈ 标出来
  const contrib = v.contrib || 0;
  const diamond = contrib > 0
    ? `<span class="v-num gold" title="平台贡献榜：${contrib}">${contrib.toLocaleString("zh-CN")}</span>`
    : (v.diamond
      ? `<span class="v-num" title="本次监听累计礼物 ${v.diamond}（平台没给这个人的贡献值）">≈${v.diamond.toLocaleString("zh-CN")}</span>`
      : '<span class="cell-dim">0</span>');
  const chat = v.chat_count ? `<span class="v-num">${v.chat_count}</span>` : '<span class="cell-dim">0</span>';
  const last = v.last_text
    ? `<span class="v-last" title="${esc(v.last_text)}">${esc(v.last_text)}</span>`
    : '<span class="cell-dim">—</span>';
  const online = !!v.online;
  const tip = [
    v.real_nickname ? "真名：" + v.real_nickname : "",
    v.uid ? "uid：" + v.uid : "",
    v.webcast_uid ? "webcast_uid：" + v.webcast_uid : "",
    v.rank_no ? "本场榜单第 " + v.rank_no + " 名" : "",
    contrib ? "平台贡献：" + contrib : "",
    v.diamond_30d ? "近30天 " + v.diamond_30d + " 钻" : "",
    online ? "近 5 分钟在房间里" : "",
  ].filter(Boolean).join("\n");
  return `<div class="viewer-row${selectedKey === v.viewer_key ? " selected" : ""}" data-key="${esc(v.viewer_key)}" title="${esc(tip)}">` +
    `<div class="v-user"><span class="avatar">${v.avatar ? `<img class="avatar-img" src="${esc(v.avatar)}" loading="lazy" alt="">` : avatarSVG(v.viewer_key || name, v.masked && !v.real_nickname)}</span>` +
    `<div class="v-names"><span class="v-name">${online ? '<i class="online-dot"></i>' : ""}${esc(name)}<i class="v-masked-alias">${esc(maskedName)}</i></span>` +
    `<span class="v-short" title="${esc(v.uid ? "uid " + v.uid : "")}${esc(v.webcast_uid ? " webcast_uid " + v.webcast_uid : "")}">${esc(v.short_id || "")}${v.rank_no ? " · 榜" + v.rank_no : ""}</span></div>${userBadges(v)}</div>` +
    `<span>${identityCell(v)}</span><span>${visit}</span><span>${diamond}</span>` +
    `<span>${chat}</span>${last}<span>${tagHTML(v.tags)}</span></div>`;
}
function filteredViewers(room) {
  let list = (room && room.serverViewers) || [];
  if (State.viewMode === "contrib1000" || State.viewMode === "high_level") {
    // 平台两个 tab 的名单（1000贡献用户 / 高等级用户），按 viewer_key 过滤
    const tab = (room && room.tabs && room.tabs[State.viewMode]) || {};
    const keys = new Set(tab.keys || []);
    list = list.filter(v => keys.has(v.viewer_key));
  } else if (State.viewMode === "online") {
    // 平台在线观众列表（每 20 秒刷新）才是"真的还在房间里"；
    // 还没拉到过这份名单时，退回"最近 5 分钟有动作"的近似。
    const exact = !!(room && room.kpi && room.kpi.online_exact);
    if (exact) {
      list = list.filter(v => v.online);
    } else {
      const now = Date.now() / 1000;
      list = list.filter(v => now - (v.last_seen || 0) <= 300);
    }
  }
  const q = ($("viewerSearch") && $("viewerSearch").value || "").trim().toLowerCase();
  const f = ($("viewerFilter") && $("viewerFilter").value) || "active";
  if (q) {
    list = list.filter(v => [v.name, v.real_nickname, v.nickname, v.short_id, v.uid]
      .some(x => (x || "").toString().toLowerCase().includes(q)));
  }
  // 默认只看「有互动」的：只进场不说话不送礼的人默认隐藏，避免列表拉得太长
  const hasAction = v => (v.chat_count || 0) > 0 || (v.gift_count || 0) > 0 ||
    (v.diamond || 0) > 0 || (v.contrib || 0) > 1 || (v.like_count || 0) > 0;
  if (f === "active") list = list.filter(hasAction);
  else if (f === "lurker") list = list.filter(v => !hasAction(v) || (v.tags || []).some(t => t.key === "lurker"));
  else if (f === "masked") list = list.filter(v => v.masked);
  else if (f === "identified") list = list.filter(v => v.identity_status === "known");
  else if (f !== "all") list = list.filter(v => (v.tags || []).some(t => t.key === f));
  // 排序：贡献高的在前，其次礼物钻石、弹幕数，最后按最近出现
  list = list.slice().sort((a, b) =>
    (b.contrib || 0) - (a.contrib || 0) ||
    (b.diamond || 0) - (a.diamond || 0) ||
    (b.chat_count || 0) - (a.chat_count || 0) ||
    (b.last_seen || 0) - (a.last_seen || 0));
  return list;
}
function renderViewTabs(room) {
  const tabs = (room && room.tabs) || {};
  const c = tabs.contrib1000 || {};
  const h = tabs.high_level || {};
  const setLabel = (view, base, count) => {
    const btn = $("viewToggle").querySelector(`button[data-view="${view}"]`);
    if (btn) btn.textContent = base + (count === undefined ? "" : " (" + count + ")");
  };
  setLabel("contrib1000", "1000贡献用户", c.count);
    if (c.total_diamond) {
      const lab = $("tabContrib1000") || document.querySelector('[data-tab="contrib1000"]');
      if (lab) lab.title = "合计 " + c.total_diamond.toLocaleString("zh-CN") + " 钻";
    }
  setLabel("high_level", "高等级用户", h.count);
  const hint = $("viewHint");
  if (!hint) return;
  if (State.viewMode === "high_level") {
    const groups = (h.groups || []).filter(g => g.count)
      .map(g => (g.desc || "未分组") + " " + g.count + " 人").join(" · ");
    hint.textContent = groups || "平台这个房间暂时没有高等级用户";
  } else if (State.viewMode === "contrib1000") {
    hint.textContent = (c.count || 0) ? "平台「1000贡献用户」共 " + c.count + " 人" : "平台这个房间暂时没有 1000 贡献用户";
  } else {
    hint.textContent = "";
  }
}
const VIEWER_PAGE_SIZE = 20;
function renderKpiLike(kpi) {
  const el = document.getElementById("kpiLike");
  if (el && kpi) el.textContent = (kpi.like_total || 0).toLocaleString("zh-CN");
}

function renderViewers(room) {
  const box = $("viewerList");
  if (!room) { box.innerHTML = ""; renderViewerPager(0, 0); return; }
  renderViewTabs(room);
  const list = filteredViewers(room);
  if (!list.length) {
    box.innerHTML = '<div class="queue-placeholder">暂无观众 · 等弹幕 / 礼物 / 进场事件，或榜单还没刷新</div>';
    renderViewerPager(0, 0);
    return;
  }
  const pages = Math.max(1, Math.ceil(list.length / VIEWER_PAGE_SIZE));
  if (State.viewerPage >= pages) State.viewerPage = pages - 1;
  if (State.viewerPage < 0) State.viewerPage = 0;
  const start = State.viewerPage * VIEWER_PAGE_SIZE;
  box.innerHTML = list.slice(start, start + VIEWER_PAGE_SIZE).map(viewerRow).join("");
  renderViewerPager(list.length, pages);
}

// 分页器：一页 20 条，避免列表拉到几百条把页面撑爆
function renderViewerPager(total, pages) {
  const el = $("viewerPager");
  if (!el) return;
  if (!total || pages <= 1) {
    el.hidden = true;
    el.innerHTML = "";
    return;
  }
  el.hidden = false;
  const page = State.viewerPage + 1;
  el.innerHTML =
    `<span class="pg-info">共 <b>${total}</b> 人 · 第 <b>${page}</b>/<b>${pages}</b> 页</span>` +
    `<span class="pg-btns">` +
    `<button class="pg-btn" data-pg="first" ${page <= 1 ? "disabled" : ""}>⏮</button>` +
    `<button class="pg-btn" data-pg="prev" ${page <= 1 ? "disabled" : ""}>上一页</button>` +
    `<button class="pg-btn" data-pg="next" ${page >= pages ? "disabled" : ""}>下一页</button>` +
    `<button class="pg-btn" data-pg="last" ${page >= pages ? "disabled" : ""}>⏭</button>` +
    `</span>`;
}
// ---------------- PK 身份卡 ----------------
// PK 名单里 uid 是真实的（只有神秘人才是 111111），这里把「拿到 uid 但还没对上真名」
// 的人单独列出来：等他们在任何会下发 sec_uid 的房间出现，就能自动搭桥。
function renderPkIdentity(msg) {
  const card = $("pkIdCard");
  if (!card) return;
  const rows = (msg && msg.rows) || [];
  const st = (msg && msg.stats) || {};
  if (!rows.length) { card.hidden = true; return; }
  card.hidden = false;
  const total = st.pk_uids || rows.length;
  const bridged = st.pk_bridged || 0;
  const resolved = st.pk_resolved || 0;
  $("pkIdSummary").innerHTML =
    `<span class="pki-pill">拿到 <b>${total}</b></span>` +
    `<span class="pki-pill ok">搭桥 <b>${bridged}</b></span>` +
    `<span class="pki-pill ok">真名 <b>${resolved}</b></span>` +
    `<span class="pki-hint">搭桥 = 这个 uid 在别的房间拿到过 sec_uid</span>`;
  $("pkIdList").innerHTML = rows.slice(0, 12).map(r => {
    const name = r.real_nickname || r.nickname || "未知";
    const state = r.resolved
      ? '<span class="pki-state known">✅ 真名</span>'
      : (r.bridged ? '<span class="pki-state bridged">🔑 已搭桥</span>'
        : '<span class="pki-state wait">⏳ 等搭桥</span>');
    const pay = r.pay_grade_level ? `<span class="pki-pay">消费${r.pay_grade_level}</span>` : "";
    const rooms = r.rooms ? `<span class="pki-rooms">${r.rooms} 个房间</span>` : "";
    const uid = String(r.uid || "");
    return `<div class="pki-row">` +
      `<span class="pki-name" title="uid ${esc(uid)}">${esc(String(name).slice(0, 14))}</span>` +
      `<span class="pki-uid mono">${esc(uid.slice(-8))}</span>${pay}${state}${rooms}</div>`;
  }).join("") + (rows.length > 12 ? `<div class="pki-more">还有 ${rows.length - 12} 人…</div>` : "");
}

// ---------------- 大R榜 ----------------
function renderRank(room) {
  const card = $("rankCard");
  if (!card) return;
  let rows = (room && room.rankTop) || [];
  if (!rows.length && room) {
    rows = (room.serverViewers || [])
      .filter(v => v.rank_no > 0)
      .sort((a, b) => a.rank_no - b.rank_no)
      .slice(0, 10)
      .map(v => ({ rank_no: v.rank_no, nickname: v.real_nickname || v.name, score: v.rank_score, pay_grade_level: v.pay_grade_level }));
  }
  card.hidden = !rows.length;
  if (!rows.length) return;
  $("rankList").innerHTML = rows.slice(0, 10).map((r, i) =>
    `<div class="rank-item"><span class="rank-no">${r.rank_no || i + 1}</span>` +
    `<span class="rank-name">${esc(r.nickname || "匿名")}</span>` +
    (r.pay_grade_level ? `<span class="tag tag-bigr">消费${r.pay_grade_level}</span>` : "") +
    `<span class="rank-score">${(r.score || 0).toLocaleString("zh-CN")}</span></div>`).join("");
}

// ---------------- 身份卡抽屉 ----------------
function openIdentity(key) {
  if (!key) return;
  selectedKey = key;
  $("identityDrawer").hidden = false;
  $("identityBackdrop").hidden = false;
  const cached = detailCache[key];
  if (cached) renderIdentity(cached);
  else { $("idName").textContent = "加载中…"; $("idSub").textContent = key; }
  send({ type: "viewer_detail", viewer_key: key });
  renderViewers(activeRoom());
}
function closeIdentity() {
  $("identityDrawer").hidden = true;
  $("identityBackdrop").hidden = true;
  selectedKey = null;
  renderViewers(activeRoom());
}
function cellHTML(k, v, small) {
  return `<div class="id-cell"><div class="k">${esc(k)}</div><div class="v${small ? " small" : ""}">${v}</div></div>`;
}
// 直播巡场：开始/停止 + 日志
function renderLivebot(m) {
  const card = $("livebotCard");
  if (!card) return;
  card.hidden = false;
  const badge = $("livebotBadge");
  const logBox = $("livebotLog");
  if (m.running !== undefined) {
    badge.textContent = m.running ? `巡场中 · 已发 ${m.sent || 0} 条` : `已停止 · 共发 ${m.sent || 0} 条`;
    badge.classList.toggle("on", !!m.running);
    $("livebotStart").disabled = !!m.running;
    $("livebotStop").disabled = !m.running;
  }
  if (Array.isArray(m.log) && m.log.length) {
    logBox.textContent = m.log.join("\n");
    logBox.scrollTop = logBox.scrollHeight;
  }
  // 持久化的「不进的直播间」：页面打开时自动填进去（用户改过就不覆盖）
  if (Array.isArray(m.skip) && m.skip.length) {
    const el = $("livebotSkip");
    if (el && !el.value.trim()) el.value = m.skip.join(", ");
  }
}
function initLivebot() {
  const start = $("livebotStart"), stop = $("livebotStop");
  if (!start || !stop) return;
  start.addEventListener("click", () => {
    const text = ($("livebotText").value || "").trim();
    if (!text) { toast("先写一句要发的弹幕"); return; }
    send({ type: "livebot_start", text,
      max_rooms: Number($("livebotMax").value) || 20,
      interval_min: Number($("livebotMin").value) || 12,
      interval_max: Number($("livebotMaxInt").value) || 30,
      mode: ($("livebotMode") && $("livebotMode").value) || "recommend",
      targets: ($("livebotTargets") && $("livebotTargets").value) || "",
      skip: ($("livebotSkip") && $("livebotSkip").value) || "",
      dry_run: !!($("livebotDry") && $("livebotDry").checked),
      exclude: ($("livebotExclude") && $("livebotExclude").value) || "" });
    toast(($("livebotDry") && $("livebotDry").checked) ? "预览模式：只看会进哪些房间，不发送" : "开始巡场，日志在下面滚动");
  });
  stop.addEventListener("click", () => { send({ type: "livebot_stop" }); toast("已请求停止"); });
  send({ type: "livebot_status" });
}
function renderIdentity(d) {
  d = d || {};
  const name = d.real_nickname || d.nickname || "匿名";
  const masked = !!d.masked;
  $("idAvatar").innerHTML = avatarSVG(d.viewer_key || name, masked && !d.real_nickname);
  $("idName").textContent = name + (d.real_nickname && d.nickname && d.nickname !== d.real_nickname ? "（直播显示：" + d.nickname + "）" : "");
  $("idSub").textContent = (d.short_id ? "#" + d.short_id : "") +
    (d.uid ? " · uid " + d.uid : "") + (d.webcast_uid && !d.uid ? " · " + d.webcast_uid.slice(0, 16) + "…" : "");
  const tags = (d.tags || []).map(t => `<span class="tag ${esc(t.cls || "")}">${esc(t.label || t.key)}</span>`);
  if (d.identity_source === "profile") tags.push('<span class="tag tag-identified">主页已核对</span>');
  if (d.identity_source === "manual") tags.push('<span class="tag tag-identified">人工标注</span>');
  $("idTags").innerHTML = tags.join("");
  const room = d.room || {};
  const rankNo = room.rank_no || 0;
  const platform = (room.rank_score || 0) > 1 ? room.rank_score : 0;
  $("idGrid").innerHTML = [
    cellHTML("近 30 天来场", (d.visits_30d || 0) + " 场"),
    cellHTML("本场榜单", rankNo ? "第 " + rankNo + " 名" : "—", true),
    cellHTML("本场平台贡献", platform ? platform.toLocaleString("zh-CN") : "—", true),
    cellHTML("本场已见礼物", (room.diamond || 0).toLocaleString("zh-CN") + " 钻", true),
    cellHTML("本场弹幕", (room.chat_count || 0) + " 条"),
    cellHTML("近 30 天贡献", (d.diamond_30d || 0).toLocaleString("zh-CN") + " 钻", true),
    cellHTML("消费等级", d.pay_grade_level ? "Lv" + d.pay_grade_level : "—", true),
    cellHTML("荣誉等级", d.honor_level ? "Lv" + d.honor_level : "—", true),
    cellHTML("粉丝数", d.follower_count >= 0 ? d.follower_count.toLocaleString("zh-CN") : "—", true),
    cellHTML("最近出现", d.last_seen ? timeStr(d.last_seen * 1000) : "—", true),
  ].join("");
  const chats = d.recent_chats || [];
  $("idChats").innerHTML = chats.length
    ? chats.map(c => `<div class="id-chat"><span class="t">${timeStr(c.ts * 1000)}</span>${esc(c.content)}</div>`).join("")
    : '<div class="id-empty">还没说过话（潜水 / 只在榜单上）</div>';
  const gifts = d.gift_stats || [];
  $("idGifts").innerHTML = gifts.length
    ? gifts.map(g => `<span class="id-gift">${esc(g.name)} ×${g.count} · ${g.diamond}钻</span>`).join("")
    : '<div class="id-empty">没有送礼记录</div>';
  if (d.speech) renderSpeech(d.speech);
  const sec = (d.sec_uid || "").trim();
  const profBtn = $("idOpenProfile");
  profBtn.disabled = !sec;
  profBtn.title = sec ? "https://www.douyin.com/user/" + sec
    : (d.masked ? "匿名用户没有 sec_uid，公开数据打不开主页" : "还没解析出 sec_uid，先点「重新解析」");
  $("idAnnotate").textContent = masked && !d.real_nickname ? "📝 后台确认后标注" : "📝 修改标注";
}
function renderSpeech(speech) {
  const lines = (speech && speech[speechScene]) || [];
  if (!lines.length) { $("idSpeechList").innerHTML = '<div class="id-empty">暂无话术</div>'; return; }
  $("idSpeechList").innerHTML = lines.map(line =>
    `<div class="id-speech-item"><span class="txt">${esc(line)}</span>` +
    `<button class="copy" data-copy="${esc(line)}">复制</button></div>`).join("");
}
function copyText(text) {
  const done = () => toast("已复制：" + text.slice(0, 18) + (text.length > 18 ? "…" : ""));
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  } else fallbackCopy(text, done);
}
function fallbackCopy(text, done) {
  const ta = document.createElement("textarea");
  ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); done(); } catch (_) { toast("复制失败，请手动选中"); }
  ta.remove();
}

// ---------------- 标注身份 ----------------
function openAnnotate() {
  const d = detailCache[selectedKey] || {};
  $("annotKey").textContent = selectedKey ? "#" + (d.short_id || selectedKey.slice(-8)) : "--";
  $("annotName").value = d.real_nickname || "";
  $("annotUid").value = d.uid || "";
  $("annotPay").value = d.pay_grade_level || "";
  $("annotNote").value = d.note || "";
  // 主页链接/ sec_uid：贴上就能在名单里直接跳主页（后台确认身份时顺手复制过来）
  const prof = $("annotProfile");
  if (prof) prof.value = d.sec_uid ? "https://www.douyin.com/user/" + d.sec_uid : "";
  $("annotateModal").hidden = false;
  setTimeout(() => $("annotName").focus(), 30);
}
// 从「主页链接 / MS4wLj… / 用户主页URL」里取出 sec_uid
function parseSecUid(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  if (s.includes("/user/")) return s.split("/user/").pop().split(/[?#]/)[0];
  if (s.startsWith("MS4wLj")) return s.split(/[?#\s]/)[0];
  return "";
}
function closeAnnotate() { $("annotateModal").hidden = true; }
function saveAnnotate() {
  if (!selectedKey) return;
  const name = $("annotName").value.trim();
  if (!name) { toast("先填真实昵称"); return; }
  const sec = parseSecUid(($("annotProfile") || {}).value || "");
  send({
    type: "identity", viewer_key: selectedKey,
    payload: {
      real_nickname: name,
      uid: $("annotUid").value.trim(),
      sec_uid: sec,
      pay_grade_level: parseInt($("annotPay").value, 10) || 0,
      note: $("annotNote").value.trim(),
    },
  });
  closeAnnotate();
}
function renderHistory(rows) {
  const box = $("idHistoryList");
  if (!rows || !rows.length) { box.innerHTML = '<div class="id-empty">近 30 天没有其他来场记录</div>'; return; }
  box.innerHTML = rows.map(r =>
    `<div class="id-hist-row"><span>${esc((r.title || r.room_id || "").slice(0, 16))}</span>` +
    `<span>${timeStr(r.last_seen * 1000)} · 💬${r.chat_count || 0} · 💎${r.diamond || 0}</span></div>`).join("");
}
function initIdentity() {
  $("viewerList").addEventListener("click", (e) => {
    const row = e.target.closest(".viewer-row");
    if (row && row.dataset.key) openIdentity(row.dataset.key);
  });
  $("idClose").addEventListener("click", closeIdentity);
  $("identityBackdrop").addEventListener("click", closeIdentity);
  $("viewerSearch").addEventListener("input", () => { State.viewerPage = 0; renderViewers(activeRoom()); });
  $("viewerFilter").addEventListener("change", () => { State.viewerPage = 0; renderViewers(activeRoom()); });
  $("viewToggle").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-view]");
    if (!btn) return;
    State.viewMode = btn.dataset.view;
    State.viewerPage = 0;
    $("viewToggle").querySelectorAll("button").forEach(b => b.classList.toggle("on", b === btn));
    renderViewers(activeRoom());
  });
  // 观众榜分页
  const pager = $("viewerPager");
  if (pager) pager.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-pg]");
    if (!btn || btn.disabled) return;
    const room = activeRoom();
    const total = filteredViewers(room).length;
    const pages = Math.max(1, Math.ceil(total / VIEWER_PAGE_SIZE));
    const act = btn.dataset.pg;
    if (act === "first") State.viewerPage = 0;
    else if (act === "prev") State.viewerPage = Math.max(0, State.viewerPage - 1);
    else if (act === "next") State.viewerPage = Math.min(pages - 1, State.viewerPage + 1);
    else if (act === "last") State.viewerPage = pages - 1;
    renderViewers(room);
  });
  $("idSpeechTabs").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-scene]");
    if (!btn) return;
    speechScene = btn.dataset.scene;
    $("idSpeechTabs").querySelectorAll("button").forEach(b => b.classList.toggle("on", b === btn));
    const d = detailCache[selectedKey];
    if (d && d.speech) renderSpeech(d.speech);
  });
  $("idSpeechList").addEventListener("click", (e) => {
    const btn = e.target.closest(".copy");
    if (!btn) return;
    const text = btn.dataset.copy || "";
    copyText(text);
    // 记一次真实点击：单场报告的「话术使用」就来自这里
    if (text) send({ type: "speech_used", viewer_key: selectedKey || "", scene: speechScene,
                     text: text, live_id: State.activeId || "" });
  });
  $("idSpeechRefresh").addEventListener("click", () => {
    if (selectedKey) send({ type: "speech", viewer_key: selectedKey });
  });
  $("idAnnotate").addEventListener("click", openAnnotate);
  $("idOpenProfile").addEventListener("click", openSelectedProfile);
  $("annotCancel").addEventListener("click", closeAnnotate);
  $("annotSave").addEventListener("click", saveAnnotate);
  $("idResolve").addEventListener("click", () => {
    if (!selectedKey) return;
    toast("正在查主页…");
    send({ type: "resolve", viewer_key: selectedKey });
  });
  $("idHistory").addEventListener("click", () => {
    if (selectedKey) send({ type: "history", viewer_key: selectedKey });
  });
  $("authBarClose").addEventListener("click", () => { $("authBar").hidden = true; });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("annotateModal").hidden) closeAnnotate();
    else if (!$("identityDrawer").hidden) closeIdentity();
  });
}
function setAuthBar(ok, message) {
  const bar = $("authBar");
  if (ok) { bar.hidden = true; return; }
  $("authBarText").textContent = message || "登录态异常：直播间可能连不上，请更新 .env 里的 DY_COOKIES";
  bar.hidden = false;
}

// ---------------- 快捷打开（新窗口） ----------------
// 只做"打开链接"这一件事，不改任何账号状态。三种目标：
//   用户主页   https://www.douyin.com/user/<sec_uid>
//   直播间     https://live.douyin.com/<web_rid 或内部 room_id>
//   按昵称搜   https://www.douyin.com/search/<昵称>?type=user
function openExternal(url, label) {
  if (!url) { toast("没有可打开的链接"); return null; }
  let win = null;
  try { win = window.open(url, "_blank", "noopener,noreferrer"); } catch (_) {}
  if (!win) {
    toast("浏览器拦了新窗口，允许弹窗后重试");
    return null;
  }
  toast((label || "已打开") + "：" + (url.length > 46 ? url.slice(0, 46) + "…" : url));
  return win;
}
function profileUrlFrom(raw) {
  raw = (raw || "").trim();
  if (!raw) return "";
  if (/^https?:\/\//i.test(raw)) {
    if (/douyin\.com\/user\//.test(raw)) return raw;
    const live = /live\.douyin\.com\/(\d+)/.exec(raw);
    if (live) return "https://live.douyin.com/" + live[1];
    return raw;
  }
  if (raw.startsWith("MS4wLj")) return "https://www.douyin.com/user/" + raw;
  return "";
}
function liveUrlFrom(raw) {
  raw = (raw || "").trim();
  if (!raw) return "";
  if (/^https?:\/\//i.test(raw)) return raw;
  const m = /\d{5,}/.exec(raw);
  return m ? "https://live.douyin.com/" + m[0] : "";
}
function searchUrlFrom(raw) {
  const kw = (raw || "").trim();
  return kw ? "https://www.douyin.com/search/" + encodeURIComponent(kw) + "?type=user" : "";
}
function quickHint(text) {
  const el = $("quickHint");
  if (el) el.textContent = text;
}
function quickOpenProfile() {
  const raw = ($("quickInput").value || "").trim();
  const url = profileUrlFrom(raw);
  if (url) { openExternal(url, "已打开主页"); return; }
  if (/^\d+$/.test(raw)) {
    quickHint("数字 uid 打不开主页：用身份卡里的「打开主页」，或粘 sec_uid / 主页链接");
    toast("数字 uid 打不开主页，需要 sec_uid 或主页链接");
    return;
  }
  quickHint("这段既不是链接也不是 sec_uid，试试「按昵称搜用户」");
  toast("不是主页链接或 sec_uid");
}
function quickOpenLive() {
  const raw = ($("quickInput").value || "").trim();
  const url = liveUrlFrom(raw);
  if (url) { openExternal(url, "已打开直播间"); return; }
  toast("没识别出直播间 ID");
}
function quickSearch() {
  const raw = ($("quickInput").value || "").trim();
  if (!raw) { toast("先输入昵称"); return; }
  openExternal(searchUrlFrom(raw), "已按昵称搜索");
}
function quickAuto() {
  const raw = ($("quickInput").value || "").trim();
  if (!raw) return;
  if (/^https?:\/\//i.test(raw)) {
    if (/douyin\.com\/user\//.test(raw)) return openExternal(raw, "已打开主页");
    if (/live\.douyin\.com\//.test(raw)) return openExternal(raw, "已打开直播间");
    return openExternal(raw, "已打开链接");
  }
  if (raw.startsWith("MS4wLj")) return openExternal(profileUrlFrom(raw), "已打开主页");
  if (/^\d{5,}$/.test(raw)) {
    // 9~15 位当直播间号，17 位以上是内部 room_id，也走直播
    return openExternal("https://live.douyin.com/" + raw, "已打开直播间");
  }
  return openExternal(searchUrlFrom(raw), "已按昵称搜索");
}
function initQuickOpen() {
  $("quickProfileBtn").addEventListener("click", quickOpenProfile);
  $("quickLiveBtn").addEventListener("click", quickOpenLive);
  $("quickSearchBtn").addEventListener("click", quickSearch);
  $("quickInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); quickAuto(); }
  });
}
function openSelectedProfile() {
  const d = (selectedKey && detailCache[selectedKey]) || {};
  const sec = (d.sec_uid || "").trim();
  if (!sec) {
    toast(d.masked
      ? "匿名用户没有 sec_uid，公开数据里打不开主页（后台确认后可改成真名再按昵称搜）"
      : "还没解析出 sec_uid，先点「重新解析」");
    return;
  }
  openExternal("https://www.douyin.com/user/" + sec, "已打开主页");
}


// ---------------- 词云 ----------------
function renderWordCloud(room) {
  const box = $("wordcloud");
  const w = box.clientWidth || 260, h = box.clientHeight || 180;
  const entries = room ? Object.entries(room.words).sort((a, b) => b[1] - a[1]).slice(0, 60) : [];
  box.innerHTML = "";
  if (!entries.length) { box.innerHTML = '<div class="queue-placeholder">等待弹幕...</div>'; return; }
  const max = entries[0][1];
  const placed = [], cx = w / 2, cy = h / 2;
  for (const [word, count] of entries) {
    const size = 13 + (count / max) * 26;
    const hue = (hashStr(word) * 31) % 360;
    const alpha = 0.45 + (count / max) * 0.55;
    const span = document.createElement("span");
    span.className = "word"; span.textContent = word;
    span.style.fontSize = size + "px";
    span.style.color = `hsla(${hue},78%,72%,${alpha})`;
    const cw = /^[\u4e00-\u9fa5]/.test(word) ? size : size * 0.6;
    const bw = word.length * cw, bh = size * 1.15;
    let x = cx - bw / 2, y = cy - bh / 2;
    for (let i = 0; i < 520; i++) {
      const ang = i * 0.4, r = 4 + i * 1.7;
      const px = cx + Math.cos(ang) * r - bw / 2, py = cy + Math.sin(ang) * r - bh / 2;
      if (px < 3 || py < 3 || px + bw > w - 3 || py + bh > h - 3) continue;
      if (!placed.some(p => px < p.x + p.w && px + bw > p.x && py < p.y + p.h && py + bh > p.y)) { x = px; y = py; break; }
    }
    span.style.left = x + "px"; span.style.top = y + "px";
    placed.push({ x, y, w: bw, h: bh });
    box.appendChild(span);
  }
}

// ---------------- Canvas 绘制 ----------------
function setupCanvas(cv) {
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth || cv.parentElement.clientWidth || 300;
  const h = cv.clientHeight || 100;
  cv.width = Math.max(1, Math.round(w * dpr));
  cv.height = Math.max(1, Math.round(h * dpr));
  cv.style.width = w + "px"; cv.style.height = h + "px";
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}
function drawTrend(room) {
  const cv = $("trendCanvas");
  const { ctx, w, h } = setupCanvas(cv);
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = "rgba(148,163,184,0.22)"; ctx.lineWidth = 1;
  for (let i = 1; i < 4; i++) { const y = i / 4 * h; ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
  const data = room ? lastN(room, 60) : [];
  if (!data.length) return;
  const mx = Math.max(1, ...data.map(b => b.chat || 0));
  const mg = Math.max(1, ...data.map(b => b.gift || 0));
  const mo = Math.max(1, ...data.map(b => b.online || 0));
  const line = (key, max, color, fill) => {
    ctx.beginPath();
    data.forEach((b, i) => {
      const x = i / 59 * w, y = h - 1 - ((b[key] || 0) / max) * (h - 6);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    if (fill) {
      ctx.save();
      ctx.lineTo(w, h); ctx.lineTo(0, h); ctx.closePath();
      const g = ctx.createLinearGradient(0, 0, 0, h);
      g.addColorStop(0, hexToRgba(color, 0.3)); g.addColorStop(1, hexToRgba(color, 0));
      ctx.fillStyle = g; ctx.fill(); ctx.restore();
      ctx.beginPath();
      data.forEach((b, i) => { const x = i / 59 * w, y = h - 1 - ((b[key] || 0) / max) * (h - 6); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    }
    ctx.strokeStyle = color; ctx.lineWidth = 1.8; ctx.lineJoin = "round"; ctx.stroke();
  };
  line("chat", mx, C.cyan, true);
  line("gift", mg, C.amber, false);
  line("online", mo, C.primary, false);
}
function drawWave(room) {
  const cv = $("waveCanvas");
  const { ctx, w, h } = setupCanvas(cv);
  ctx.clearRect(0, 0, w, h);
  const data = room ? lastN(room, 60).map(b => b.chat || 0) : [];
  const max = Math.max(1, ...data);
  const bw = w / 60;
  data.forEach((v, i) => {
    const bh = Math.max(2, (v / max) * (h - 2));
    ctx.fillStyle = hexToRgba(C.cyan, 0.2 + 0.75 * (v / max));
    ctx.fillRect(i * bw + 0.5, h - bh, Math.max(1, bw - 1.5), bh);
  });
}

// ---------------- Toast ----------------
function toast(msg) {
  // 空消息会留下一个没有文字的小方块（用户看到的就是那个黑/白弹窗），直接忽略
  if (!msg || !String(msg).trim()) return;
  let t = $("toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
  t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 2400);
}

// ---------------- WebSocket 桥接 ----------------
// 端口规则：
//   直连本机 8765 → WS 走 8766（原样）
//   经过反向代理（80/443）→ 走同源 /ws，由 Caddy/Nginx 转给 8766
//   也可以用 ?ws=wss://host/ws 或 window.PULSE_WS 覆盖
const WS_URL = (() => {
  try {
    const q = new URLSearchParams(location.search).get("ws");
    if (q) return q;
  } catch (_) {}
  if (window.PULSE_WS) return window.PULSE_WS;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const host = location.hostname || "localhost";
  const port = location.port;
  if (!port || port === "80" || port === "443") return `${proto}://${location.host}/ws`;
  return `${proto}://${host}:8766/ws`;
})();
let ws = null;
function connectWS() {
  try {
    ws = new WebSocket(WS_URL);
    ws.onopen = () => { State.connected = true; updateConnUI(); try { ws.send(JSON.stringify({ type: "rooms" })); } catch (_) {} try { ws.send(JSON.stringify({ type: "im_conversations" })); } catch (_) {} };
    ws.onmessage = (e) => { try { handleServerMsg(JSON.parse(e.data)); } catch (_) {} };
    ws.onclose = () => { State.connected = false; updateConnUI(); setTimeout(connectWS, 2000); };
    ws.onerror = () => { try { ws.close(); } catch (_) {} };
  } catch (e) { setTimeout(connectWS, 2000); }
}
function send(obj) { if (ws && ws.readyState === 1) try { ws.send(JSON.stringify(obj)); } catch (_) {} }

function statusText(s) {
  return { listening: "监听中", connecting: "连接中", error: "异常", on: "已连接", off: "未连接" }[s] || s;
}
function activeStatus() {
  const r = activeRoom();
  if (!r) return State.connected ? "on" : "off";
  return r.state === "listening" ? "listening" : r.state === "connecting" ? "connecting" : r.state === "error" ? "error" : (State.connected ? "on" : "off");
}
function removeRoom(id) {
  if (!id) return;
  delete State.rooms[id];
  State.order = State.order.filter(x => x !== id);
  if (State.activeId === id) State.activeId = State.order[0] || null;
  if (!State.activeId && selectedKey) closeIdentity();
  renderTabs();
  updateConnUI();
  refreshActive();
}
function handleServerMsg(m) {
  if (m.type === "hello" || m.type === "rooms") {
    const incoming = (m.rooms || []).filter(r => r && r.live_id);
    incoming.forEach(r => {
      const room = getRoom(r.live_id);
      room.state = r.state;
      room.message = r.message;
      if (r.label) room.label = r.label;    // 内部 room_id 启动时用主播名当标签
      if (r.anchor && r.anchor.name) room.anchor = r.anchor;   // 主播昵称 + 主页链接
    });
    // 只在建连时对账：服务端没在监听的老房间，本地不要留僵尸标签页
    if (m.type === "hello" && State.order.length) {
      const alive = new Set(incoming.map(r => r.live_id));
      const stale = State.order.filter(id => id && !alive.has(id));
      if (stale.length) {
        stale.forEach(id => { delete State.rooms[id]; });
        State.order = State.order.filter(id => alive.has(id));
        if (!alive.has(State.activeId)) State.activeId = State.order[0] || null;
      }
    }
    if (!State.activeId && State.order.length) State.activeId = State.order[0];
    if (m.type === "hello" && m.auth) setAuthBar(m.auth.ok, m.auth.message);
    // 库统计（含 PK 三项）随时存起来，底部状态栏每帧读取
    if (m.stats) State.stats = m.stats;
    // 连上就知道风控状态：被挡了就直接挂红条，别让运营一直等真名
    if (m.type === "hello" && m.resolver && m.resolver.blocked_seconds > 0) {
      setAuthBar(false, m.resolver.blocked_reason);
    }
    renderTabs(); updateConnUI();
    if (m.type === "hello") {
      send({ type: "livebot_status" });   // 连上就同步巡场状态（initLivebot 那次可能早于 socket 就绪）
      if (State.activeId) send({ type: "viewers", live_id: State.activeId });
    }
  } else if (m.type === "status") {
    const lid = m.live_id;
    if (!lid) return;
    if (m.state === "stopped") {
      // 关掉 / 下播：标签页一起收掉。否则这条 stopped 会被 getRoom() 把房间"复活"，
      // 表现就是"点了叉号还在，怎么关都关不掉"。
      removeRoom(lid);
      return;
    }
    if (!State.rooms[lid] && State.activeId !== lid) return;
    const room = State.rooms[lid] || getRoom(lid);
    room.state = m.state; room.message = m.message;
    if (!State.activeId) State.activeId = lid;
    renderTabs(); updateConnUI();
    if (m.state === "error") showAlert(m.message);
  } else if (m.type === "error") {
    showAlert(m.message); toast(m.message);
  } else if (m.type === "event") {
    // 已经关掉的房间：残留事件不能把标签页重新建出来
    if (!State.rooms[m.live_id]) return;
    if (!State.activeId) State.activeId = m.live_id;
    ingest(m.data, m.live_id);
  } else if (m.type === "viewers") {
    // 服务端在没有活动直播间时会推一帧空 viewers（live_id=null），别拿它建出空标签页
    const lid = m.live_id || State.activeId;
    if (!lid || !State.rooms[lid]) return;   // 只在"本地还开着的房间"上更新
    const room = State.rooms[lid];
    room.serverViewers = m.viewers || [];
    room.kpi = m.kpi || {};
    room.tabs = m.tabs || {};
    if (!State.activeId) State.activeId = lid;
    renderViewers(room); renderKPI(room); renderRank(room);
    if (selectedKey) {
      const hit = room.serverViewers.find(v => v.viewer_key === selectedKey);
      if (hit) {
        const d = detailCache[selectedKey] || {};
        detailCache[selectedKey] = Object.assign({}, d, {
          name: hit.name, real_nickname: hit.real_nickname, masked: hit.masked,
          visits_30d: hit.visits_30d, diamond_30d: hit.diamond_30d,
          pay_grade_level: hit.pay_grade_level, honor_level: hit.honor_level,
          fan_club_level: hit.fan_club_level, rank_no: hit.rank_no,
        });
      }
    }
  } else if (m.type === "viewer_detail") {
    detailCache[m.viewer_key] = m.detail || {};
    if (selectedKey === m.viewer_key) renderIdentity(m.detail || {});
  } else if (m.type === "livebot_state" || m.type === "livebot_log") {
    renderLivebot(m);
  } else if (m.type === "identity_found") {
    const room = activeRoom();
    if (room) {
      // 同一个人可能是 w:<webcast_uid> / u:<uid> 两行，按 webcast_uid 也匹配一次
      const hit = room.serverViewers.find(v => v.viewer_key === m.viewer_key) ||
        (m.webcast_uid ? room.serverViewers.find(v => v.webcast_uid && v.webcast_uid === m.webcast_uid) : null);
      if (hit) {
        hit.real_nickname = m.real_nickname;
        hit.identity_status = "known";
        hit.name = m.real_nickname || hit.name;
        if (m.profile_url) hit.profile_url = m.profile_url;
      }
      renderViewers(room);
    }
    toast("认出一个人：" + (m.real_nickname || m.viewer_key.slice(-8)));
    // 正开着这个人的身份卡：自动刷新一次，真名/粉丝数直接补上
    if (selectedKey === m.viewer_key) send({ type: "viewer_detail", viewer_key: m.viewer_key });
  } else if (m.type === "room_notice") {
    // 平台不下发身份的房间（全房匿名）：直接说清楚，别让用户以为是系统没工作
    toast(m.message || "该房间不下发身份");
    const bar = document.getElementById("anonNotice");
    if (bar) { bar.hidden = false; bar.textContent = "⚠ " + (m.message || ""); }
  } else if (m.type === "auth") {
    setAuthBar(m.ok, m.message);
  } else if (m.type === "risk") {
    // 抖音人机验证：查主页被挡，页面直接说清楚，别让运营以为程序坏了
    setAuthBar(false, m.message || "抖音要求人机验证，身份查询已暂停");
    toast("抖音要求人机验证，完成验证后可点「重新解析」");
  } else if (m.type === "rank") {
    const room = State.rooms[m.live_id];
    if (room && m.kind === "contribution") { room.rankTop = m.top || []; renderRank(room); }
  } else if (m.type === "resolve_result") {
    const r = m.result || {};
    if (r.ok) { toast("解析成功：" + (r.identity.real_nickname || "")); send({ type: "viewer_detail", viewer_key: m.viewer_key }); }
    else toast("解析失败：" + (r.reason || "未知原因"));
  } else if (m.type === "identity_saved") {
    toast("标注已保存");
    if (m.viewer_key) send({ type: "viewer_detail", viewer_key: m.viewer_key });
  } else if (m.type === "history") {
    if (m.viewer_key === selectedKey) renderHistory(m.rows);
  } else if (m.type === "speech") {
    const d = detailCache[m.viewer_key];
    if (d && m.speech) { d.speech = m.speech; if (m.viewer_key === selectedKey) renderSpeech(m.speech); }
  } else if (m.type === "export_done") {
    toast(m.ok ? "已导出 " + m.count + " 条到 " + m.path : "导出失败");
  } else if (m.type === "pk") {
    if (State.rooms[m.live_id]) ingestPk(m.live_id, m.data);
  } else if (m.type === "cue") {
    const cr = State.rooms[m.live_id];
    if (cr) {
      if (!cr.cues) cr.cues = [];
      cr.cues.push(m.cue || {});
      if (cr.cues.length > 40) cr.cues.shift();
      if (State.activeId === m.live_id) renderCues(cr);
    }
  } else if (m.type === "aggregate") {
    if (m.stats) State.stats = m.stats;
    renderAggregate(m);
  } else if (m.type === "anchors_list") {
    renderAnchors(m);
    if (m.error) toast(m.error);
    else if (m.added) toast("已加入主播名单，每 60 秒自动巡检");
  } else if (m.type === "rooms_history") {
    roomsHistory = m.rooms || [];
    renderRoomsHistory();
  } else if (m.type === "report") {
    if (m.ok && m.report) {
      reportRoomId = m.room_id || m.report.room_id || "";
      const rp = m.report;
      $("reportSub").textContent = (rp.title || rp.anchor || m.room_id || "") +
        (rp.generated_at ? " · " + timeStr(rp.generated_at * 1000) : "");
      $("reportBody").textContent = rp.text || "";
      $("reportModal").hidden = false;
      // 报告已存在：把列表里对应按钮改成「查看报告」
      const hit = roomsHistory.find(x => x.room_id === reportRoomId);
      if (hit && !hit.has_report) { hit.has_report = true; renderRoomsHistory(); }
    } else if (m.reason) {
      toast("报告：" + m.reason);
    }
  } else if (m.type === "report_ready") {
    if (roomsHistory.length) requestRoomsHistory();
    const rp = m.report || {};
    toast("单场报告已归档：" + (rp.title || rp.anchor || m.room_id || ""));
    if (reportRoomId === m.room_id && !$("reportModal").hidden) {
      send({ type: "report_get", room_id: m.room_id });
    }
  } else if (m.type === "report_busy") {
    toast("正在生成单场报告…");
  } else if (m.type === "pk_identity") {
    if (m.stats) State.stats = m.stats;
    renderPkIdentity(m);
  } else if (m.type === "crawl_result") {
    renderCrawlResult(m);
  } else if (m.type === "im_msg") {
    renderImMessage(m);
  } else if (m.type === "im_thread") {
    renderImThread(m);
  } else if (m.type === "im_sent_text") {
    if (m.ok) { toast("已发送"); setTimeout(() => { if (imCurrentConv) openImConv(imCurrentConv); }, 900); }
    else toast("发送失败：" + (m.detail || ""));
  } else if (m.type === "bridge_notice") {
    const n = m.count || 0;
    if (n > 0) {
      toast("🔓 新认人 " + n + " 个（匿名搭桥）");
      const pd = $("sbPending");
      if (pd) {
        pd.style.transition = "color .3s";
        pd.style.color = "#16a34a";
        setTimeout(() => { pd.style.color = ""; }, 2500);
      }
    }
  } else if (m.type === "im_conversations") {
    renderImConversations(m);
  } else if (m.type === "im_history") {
    renderImHistory(m);
  } else if (m.type === "im_status") {
    updateImStatus(m);
  } else if (m.type === "im_sent") {
    renderImSent(m);
  }
}

function togglePanels() {
  const has = !!activeRoom();
  $("emptyState").hidden = has;
  $("kpiGrid").hidden = !has;
  $("viewerCard").hidden = !has;
  $("danmakuCard").hidden = !has;
  $("trendCard").hidden = !has;
  $("cloudCard").hidden = !has;
  $("pkCard").hidden = !(has && activeRoom().pkEvents.length > 0);
}
function updateConnUI() {
  const r = activeRoom();
  const cls = activeStatus();
  $("islandDot").className = "status-dot " + cls;
  $("liveStatusLight").className = "status-dot sm " + cls;
  $("sbProtoDot").style.color = cls === "error" ? C.coral : (State.connected ? C.cyan : C.dim);
  const shell = $("islandShell");
  if (cls === "connecting") shell.classList.add("connecting"); else shell.classList.remove("connecting");
  if (r) {
    $("islandTitle").textContent = "直播间 " + r.liveId;
    $("islandSub").textContent = statusText(cls);
  } else {
    $("islandTitle").textContent = "Pulse Console";
    $("islandSub").textContent = State.connected ? "已连接" : "未连接";
  }
  $("sbProtocol").textContent = State.connected ? WS_URL.replace(/^wss?:\/\//, "").replace("/ws", "") : "未连接";
  $("liveStatusText").textContent = r ? (r.message || statusText(cls)) : (State.connected ? "已连接，等待监听" : "未连接");
  $("infoWs").textContent = WS_URL;
  $("infoProto").textContent = location.protocol === "https:" ? "wss" : "ws";
  const liveCount = State.order.filter(id => id && State.rooms[id]).length;
  $("infoRooms").textContent = liveCount;
  $("sbRooms").textContent = liveCount;
  togglePanels();
}
function refreshActive() {
  renderTabs();
  updateConnUI();
  const r = activeRoom();
  if (r) {
    renderKPI(r); renderViewers(r); renderRank(r); renderDanmaku(r);
    renderTimeline(r); renderWordCloud(r); drawTrend(r); drawWave(r); renderPk(r);
    renderCues(r);
    send({ type: "viewers", live_id: r.liveId });
  } else renderCues(null);
}

// ---------------- 灵动岛 ----------------
let islandMode = "idle";
function setIslandMode(mode) {
  islandMode = mode;
  const shell = $("islandShell");
  shell.classList.toggle("expanded", mode === "wave");
  shell.classList.toggle("alert", mode === "alert");
  $("islandIdle").hidden = mode !== "idle";
  $("islandWave").hidden = mode !== "wave";
  $("islandAlert").hidden = mode !== "alert";
}
function pulseIsland() {
  if (islandMode === "idle") {
    setIslandMode("wave");
    clearTimeout(pulseIsland._t);
    pulseIsland._t = setTimeout(() => { if (islandMode === "wave") setIslandMode("idle"); }, 1700);
  }
}
function showAlert(msg) { $("islandAlertText").textContent = msg || "连接异常"; setIslandMode("alert"); }
function initIsland() {
  const shell = $("islandShell");
  shell.addEventListener("mouseenter", () => { if (islandMode === "idle") setIslandMode("wave"); });
  shell.addEventListener("mouseleave", () => { if (islandMode === "wave") setIslandMode("idle"); });
  shell.addEventListener("click", (e) => {
    if (e.target.id === "islandAlertBtn") { setIslandMode("idle"); if (State.activeId) send({ type: "start", live_id: State.activeId }); return; }
    $("overlay").hidden = false;
  });
  $("overlayClose").addEventListener("click", () => $("overlay").hidden = true);
  $("overlay").addEventListener("click", (e) => { if (e.target.id === "overlay") $("overlay").hidden = true; });
}

// ---------------- 导航 ----------------
function switchPanel(name) {
  document.querySelectorAll(".panel").forEach(p => p.hidden = (p.id !== "panel-" + name));
  document.querySelectorAll(".nav-item").forEach(n => n.classList.toggle("active", n.dataset.panel === name));
  // 进「房间记录」页时顺手拉一次最新列表
  if (name === "history") { requestRoomsHistory(); send({ type: "anchors_list" }); }
  // 进「私信」页时拉会话列表 + 已落库的私信（init 时 WS 可能还没连上，那时发会丢）
  if (name === "im") {
    send({ type: "im_conversations" });
    send({ type: "im_history" });
    // 顺手让浏览器抓一遍最新的会话列表（含最新一条消息和时间）
    if (Date.now() - (State._imRefreshTs || 0) > 30000) {
      State._imRefreshTs = Date.now();
      send({ type: "im_refresh" });
    }
  }
}
function initNav() {
  document.querySelectorAll(".nav-item").forEach(btn => {
    btn.addEventListener("click", () => {
      if (btn.classList.contains("locked")) { toast("该模块将在后续阶段解锁"); return; }
      switchPanel(btn.dataset.panel);
    });
  });
}

// ---------------- 跨房间汇总 ----------------
let aggRows = [];
function renderAggregate(msg) {
  aggRows = (msg && msg.rows) || [];
  const st = (msg && msg.stats) || {};
  const sub = $("aggSub"), box = $("aggList"), modal = $("aggModal");
  if (!modal || !box) return;
  const total = aggRows.reduce((n, r) => n + (r.diamond || 0), 0);
  if (sub) sub.textContent = `${st.rooms || 0} 个房间 · ${st.viewers || 0} 人 · 累计 ${total.toLocaleString("zh-CN")} 钻`;
  box.innerHTML = aggRows.length ? aggRows.map((r, i) => {
    const name = r.name || "匿名";
    const real = r.real_nickname && r.nickname && r.real_nickname !== r.nickname ? `（${esc(r.nickname)}）` : "";
    const badge = r.real_nickname ? "✅" : (r.masked ? "🔒" : "🔑");
    const pay = r.pay_grade_level ? `<span class="agg-pay">消费${r.pay_grade_level}</span>` : "";
    const rooms = `<span class="agg-rooms">${r.rooms} 个房间</span>`;
    return `<div class="agg-row">` +
      `<span class="agg-no">${i + 1}</span>` +
      `<span class="agg-name">${badge} ${esc(String(name).slice(0, 16))}<i class="agg-alias">${real}</i></span>` +
      `<span class="agg-dia">${(r.diamond || 0).toLocaleString("zh-CN")} 钻</span>` +
      `<span class="agg-meta">${r.events || 0} 事件 · ${r.chats || 0} 弹幕 · ${r.gifts || 0} 礼物</span>` +
      pay + rooms + `</div>`;
  }).join("") : '<div class="queue-placeholder">还没有跨房间数据</div>';
  modal.hidden = false;
}

// ---------------- 房间记录（监听过的直播间） ----------------
let roomsHistory = [];
function renderRoomsHistory() {
  const box = $("roomsHistoryList");
  if (!box) return;
  const q = (($("roomsHistorySearch") || {}).value || "").trim().toLowerCase();
  let rows = roomsHistory.filter(r => {
    if (!q) return true;
    return [r.title, r.anchor_name, r.room_id, r.web_rid]
      .some(x => (x || "").toString().toLowerCase().includes(q));
  });
  if (!rows.length) {
    box.innerHTML = '<div class="queue-placeholder">没有匹配的房间记录</div>';
    return;
  }
  box.innerHTML = rows.map(r => {
    const title = r.title || r.anchor_name || ("房间 " + (r.room_id || ""));
    const anchor = r.anchor_name ? `<span class="rh-anchor">${esc(r.anchor_name)}</span>` : "";
    const ts = r.last_seen ? timeStr(r.last_seen * 1000) : "";
    const stats = `${r.event_count || 0} 事件 · ${r.viewer_count || 0} 人`;
    const canStart = !!(r.live_target);
    const btn = r.listening
      ? '<span class="rh-live">● 监听中</span>'
      : `<button class="rh-btn" data-start="${esc(r.live_target || "")}" ${canStart ? "" : "disabled"}>重新监听</button>`;
    const rbtn = `<button class="rh-btn rh-report" data-report="${esc(r.room_id || "")}" data-has-report="${r.has_report ? "1" : "0"}" ` +
      `title="${r.has_report ? "打开已归档的单场报告" : "按现在的库数据生成并归档单场报告"}">` +
      `${r.has_report ? "📄 查看报告" : "📄 生成报告"}</button>`;
    return `<div class="rh-row">` +
      `<div class="rh-main"><span class="rh-title">${esc(String(title).slice(0, 28))}</span>${anchor}</div>` +
      `<div class="rh-meta"><span>${esc(stats)}</span><span class="rh-time">${esc(ts)}</span></div>` +
      `<div class="rh-act">${rbtn}${btn}</div></div>`;
  }).join("");
}
function requestRoomsHistory() { send({ type: "rooms_history", limit: 80 }); }

function initRoomsHistory() {
  const list = $("roomsHistoryList");
  if (list) list.addEventListener("click", (e) => {
    const rbtn = e.target.closest("button[data-report]");
    if (rbtn) {
      const rid = rbtn.dataset.report;
      if (!rid) return;
      openReport(rid, rbtn.dataset.hasReport !== "1");
      return;
    }
    const btn = e.target.closest("button[data-start]");
    if (!btn || btn.disabled) return;
    const id = btn.dataset.start;
    if (!id) return;
    getRoom(id);
    send({ type: "start", live_id: id, keep_others: true });
    State.activeId = id;
    switchPanel("dashboard");
    refreshActive();
    toast("重新监听：" + id);
  });
  const refresh = $("roomsHistoryRefresh");
  if (refresh) refresh.addEventListener("click", requestRoomsHistory);
  const search = $("roomsHistorySearch");
  if (search) search.addEventListener("input", renderRoomsHistory);
  // 跨房间汇总
  const aggBtn = $("btnAggregate");
  if (aggBtn) aggBtn.addEventListener("click", () => send({ type: "aggregate", limit: 60 }));
  const aggClose = $("aggClose");
  if (aggClose) aggClose.addEventListener("click", () => { const m = $("aggModal"); if (m) m.hidden = true; });
}

// ---------------- 事件驱动提词（规则版） ----------------
function renderCues(room) {
  const box = $("cueList");
  if (!box) return;
  const cues = (room && room.cues) || [];
  if (!cues.length) {
    box.innerHTML = '<div class="queue-placeholder">监听直播间后，这里会按真实事件（进场 / 送礼 / 关注 / 弹幕意图 / PK）推送提词</div>';
    return;
  }
  box.innerHTML = cues.slice().reverse().map(c =>
    `<div class="cue-row"><span class="cue-tag">${esc(c.label || c.kind || "")}</span>` +
    `<div class="cue-main"><div class="cue-text">${esc(c.text || "")}</div>` +
    `<div class="cue-why">${esc(c.why || "")}</div></div>` +
    `<button class="chip cue-copy" data-copy="${esc(c.text || "")}">复制</button></div>`).join("");
}
function initCueCard() {
  const box = $("cueList");
  if (!box) return;
  box.addEventListener("click", (e) => {
    const btn = e.target.closest(".cue-copy");
    if (btn) copyText(btn.dataset.copy || "");
  });
}

// ---------------- 单场直播报告 ----------------
let reportRoomId = "";
function openReport(roomId, generate) {
  reportRoomId = roomId;
  send({ type: generate ? "report_generate" : "report_get", room_id: roomId });
  toast(generate ? "正在生成单场报告…" : "正在打开报告…");
}
function initReportModal() {
  const modal = $("reportModal");
  if (!modal) return;
  $("reportClose").addEventListener("click", () => { modal.hidden = true; });
  modal.addEventListener("click", (e) => { if (e.target === modal) modal.hidden = true; });
  $("reportRefresh").addEventListener("click", () => {
    if (reportRoomId) openReport(reportRoomId, true);
    else toast("还没有选中的房间");
  });
  $("reportCopy").addEventListener("click", () => copyText($("reportBody").textContent || ""));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modal.hidden) modal.hidden = true;
  });
}

// ---------------- 房间标签页事件 ----------------
function initTabs() {
  $("roomTabs").addEventListener("click", (e) => {
    const close = e.target.closest(".rt-close");
    const tab = e.target.closest(".room-tab");
    if (close) {
      const id = close.dataset.close;
      send({ type: "stop", live_id: id });
      removeRoom(id);
      return;
    }
    if (tab) { State.activeId = tab.dataset.id; refreshActive(); }
  });
}

// ---------------- 右栏 / 弹幕工具 ----------------
function parseLiveId(raw) {
  raw = (raw || "").trim();
  if (!raw) return "";
  const m = /\d{5,}/.exec(raw);
  return m ? m[0] : raw;
}
function initRightPanel() {
  $("liveStartBtn").addEventListener("click", () => {
    const id = parseLiveId($("liveInput").value);
    if (!id) { toast("请输入直播间链接 / ID"); return; }
    $("liveInput").value = "";
    // 多房间同时监听：新房间是「加一个标签」而不是「顶掉旧的」。
    // 关掉某个房间用标签上的 ✕（会发 stop）。
    getRoom(id);
    send({ type: "start", live_id: id, keep_others: true });
    State.activeId = id;
    closeIdentity();
    refreshActive();
    const n = State.order.filter(x => State.rooms[x]).length;
    if (n > 1) toast(`已加入第 ${n} 个房间（同时监听中）`);
  });
  $("liveStopBtn").addEventListener("click", () => { if (State.activeId) send({ type: "stop", live_id: State.activeId }); });
  $("btnClear").addEventListener("click", clearData);
  $("btnExport").addEventListener("click", exportLog);
  $("btnShot").addEventListener("click", screenshotBoard);
  $("btnMini").addEventListener("click", () => { $("miniWindow").hidden = !$("miniWindow").hidden; });
  $("aiAvatarShortcut").addEventListener("click", () => switchPanel("ai-avatar"));
  $("companionShortcut").addEventListener("click", () => switchPanel("companion"));

  $("danmakuFollow").addEventListener("click", function () {
    const on = this.dataset.on !== "1"; this.dataset.on = on ? "1" : "0";
    this.textContent = on ? "⏸ 暂停跟随" : "▶ 跟随最新";
  });
  $("danmakuBottom").addEventListener("click", () => { const l = $("danmakuList"); l.scrollTop = l.scrollHeight; });
  $("danmakuClear").addEventListener("click", () => { const r = activeRoom(); if (r) { r.danmaku = []; renderDanmaku(r); } });
}

// ---------------- 主题开关 ----------------
function flipSwitch(id) { $(id).click(); }
function bindSwitch(id, onChange, initial) {
  const el = $(id);
  el.addEventListener("click", () => { const v = el.dataset.on !== "1"; el.dataset.on = v ? "1" : "0"; onChange(v); });
  if (initial != null) el.dataset.on = initial ? "1" : "0";
}
let particlesOn = true, soundOn = false;
function playSound() {
  if (!soundOn) return;
  try {
    const ctx = window._ac || (window._ac = new (window.AudioContext || window.webkitAudioContext)());
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.type = "sine"; o.frequency.value = 720; g.gain.value = 0.03;
    o.connect(g); g.connect(ctx.destination);
    g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.12);
    o.start(); o.stop(ctx.currentTime + 0.12);
  } catch (_) {}
}
function initToggles() {
  bindSwitch("setGlass", v => document.body.classList.toggle("glass-off", !v), true);
  bindSwitch("setParticles", v => { particlesOn = v; $("particles").style.display = v ? "" : "none"; }, true);
  bindSwitch("setWarm", v => { document.body.classList.toggle("warm", v); $("islandShell").classList.toggle("warm", v); }, false);
  bindSwitch("setSound", v => { soundOn = v; if (v) playSound(); }, false);
  $("companionWarmBtn").addEventListener("click", () => flipSwitch("setWarm"));
  $("ctxTheme").addEventListener("click", () => flipSwitch("setWarm"));
  $("ctxGlass").addEventListener("click", () => flipSwitch("setGlass"));
  $("ctxParticles").addEventListener("click", () => flipSwitch("setParticles"));
  $("ctxLog").addEventListener("click", exportLog);
  $("sbLog").addEventListener("click", exportLog);
}

// ---------------- 背景粒子流 ----------------
const P = [];
function initParticles() {
  const cv = $("particles");
  const dpr = window.devicePixelRatio || 1;
  const resize = () => { cv.width = innerWidth * dpr; cv.height = innerHeight * dpr; cv.style.width = innerWidth + "px"; cv.style.height = innerHeight + "px"; };
  resize(); window.addEventListener("resize", resize);
  for (let i = 0; i < 70; i++) P.push({ x: Math.random() * innerWidth, y: Math.random() * innerHeight, r: Math.random() * 1.6 + 0.4, vx: (Math.random() - 0.5) * 0.14, vy: (Math.random() - 0.5) * 0.14, a: Math.random() * 0.45 + 0.15 });
  const ctx = cv.getContext("2d");
  (function loop() {
    if (particlesOn) {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, cv.width, cv.height);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      for (const p of P) {
        p.x += p.vx; p.y += p.vy;
        if (p.x < -10) p.x = innerWidth + 10; if (p.x > innerWidth + 10) p.x = -10;
        if (p.y < -10) p.y = innerHeight + 10; if (p.y > innerHeight + 10) p.y = -10;
        ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(59,130,246," + p.a + ")"; ctx.fill();
      }
    }
    requestAnimationFrame(loop);
  })();
}

// ---------------- 迷你弹幕窗拖拽 ----------------
function initMiniDrag() {
  const win = $("miniWindow"), head = $("miniHead");
  let sx, sy, ox, oy, drag = false;
  head.addEventListener("pointerdown", (e) => {
    if (e.target.closest(".mini-chip")) return;
    drag = true; sx = e.clientX; sy = e.clientY;
    const r = win.getBoundingClientRect(); ox = r.left; oy = r.top;
    head.setPointerCapture(e.pointerId);
  });
  head.addEventListener("pointermove", (e) => {
    if (!drag) return;
    win.style.left = (ox + e.clientX - sx) + "px";
    win.style.top = (oy + e.clientY - sy) + "px";
    win.style.right = "auto"; win.style.bottom = "auto";
  });
  head.addEventListener("pointerup", () => { drag = false; });
  head.addEventListener("pointercancel", () => { drag = false; });
  $("miniClose").addEventListener("click", () => $("miniWindow").hidden = true);
  $("miniPin").addEventListener("click", () => $("miniWindow").classList.toggle("pinned"));
  $("miniThrough").addEventListener("click", () => $("miniWindow").classList.toggle("through"));
}

// ---------------- 右键菜单 ----------------
function initContextMenu() {
  document.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const m = $("contextMenu");
    m.hidden = false;
    m.style.left = Math.min(e.clientX, innerWidth - 200) + "px";
    m.style.top = Math.min(e.clientY, innerHeight - 180) + "px";
  });
  document.addEventListener("click", (e) => { if (!e.target.closest("#contextMenu")) $("contextMenu").hidden = true; });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $("contextMenu").hidden = true; $("overlay").hidden = true; } });
}

// ---------------- 清空 / 导出 / 截图 ----------------
function clearData() {
  const r = activeRoom();
  if (!r) { toast("没有可清空的房间"); return; }
  r.counters = { chat: 0, gift: 0, giftValue: 0, like: 0, follow: 0, member: 0 };
  r.online = 0; r.buckets = []; r.words = {}; r.viewers = {}; r.timeline = []; r.danmaku = [];
  ["kpiOnlineVal", "kpiFanVal", "kpiGiftVal", "kpiChatVal", "kpiPaidVal"].forEach(id => { $(id).textContent = "0"; $(id).dataset.v = "0"; });
  renderViewers(r); renderDanmaku(r); renderTimeline(r); renderWordCloud(r);
  toast("已清空当前房间数据");
}
function exportLog() {
  const r = activeRoom();
  const lines = ["# Pulse Console 会话日志", "时间: " + new Date().toLocaleString(), ""];
  lines.push("直播间: " + (r ? r.liveId : "无"));
  if (r) lines.push("在线: " + r.online + " | 弹幕: " + r.counters.chat + " | 礼物: " + r.counters.gift + " | 点赞: " + r.counters.like + " | 关注: " + r.counters.follow, "");
  lines.push("--- 事件时间线 ---");
  if (r) r.timeline.forEach(it => lines.push("[" + timeStr(it.ts) + "] " + it.text.replace(/<[^>]+>/g, "")));
  const blob = new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "pulse-log-" + Date.now() + ".txt"; a.click();
  toast("日志已导出");
}
function screenshotBoard() {
  const r = activeRoom();
  const cv = document.createElement("canvas"); cv.width = 900; cv.height = 560;
  const ctx = cv.getContext("2d");
  const g = ctx.createLinearGradient(0, 0, 0, 560); g.addColorStop(0, "#0b0e17"); g.addColorStop(1, "#111320");
  ctx.fillStyle = g; ctx.fillRect(0, 0, 900, 560);
  ctx.fillStyle = "#1f2937"; ctx.font = "700 30px 'JetBrains Mono', monospace"; ctx.fillText("Pulse Console · 直播看板", 40, 60);
  ctx.fillStyle = "#6b7280"; ctx.font = "400 14px sans-serif";
  ctx.fillText("直播间 " + (r ? r.liveId : "无") + "  ·  " + new Date().toLocaleString(), 40, 92);
  if (!r) { ctx.fillStyle = "#6b7280"; ctx.fillText("当前无监听房间", 40, 140); }
  else {
    const viewers = Object.values(r.viewers);
    const kpis = [["在线", r.online, C.cyan], ["粉丝", viewers.filter(v => v.isFollower).length, C.primary], ["礼物", r.counters.giftValue || 0, C.amber], ["弹幕", r.counters.chat, C.primary2], ["付费", viewers.filter(v => v.totalRecharge || v.payScore).length, C.rose]];
    kpis.forEach((k, i) => {
      const x = 40 + i * 170, y = 130, w = 150, h = 84;
      ctx.fillStyle = "rgba(148,163,184,0.10)"; ctx.strokeStyle = "rgba(148,163,184,0.45)";
      ctx.fillRect(x, y, w, h); ctx.strokeRect(x, y, w, h);
      ctx.fillStyle = "#6b7280"; ctx.font = "400 12px sans-serif"; ctx.fillText(k[0], x + 14, y + 26);
      ctx.fillStyle = k[2]; ctx.font = "700 26px 'JetBrains Mono', monospace"; ctx.fillText(String(k[1]), x + 14, y + 62);
    });
    ctx.fillStyle = "#6b7280"; ctx.font = "400 12px sans-serif"; ctx.fillText("TOP 观众", 40, 250);
    Object.values(r.viewers).sort((a, b) => importance(b) - importance(a)).slice(0, 6).forEach((v, i) => {
      const name = v.mystery ? (v.desensitized || "神秘人") : (v.nickname || "神秘人");
      ctx.fillStyle = "#1f2937"; ctx.font = "400 14px sans-serif"; ctx.fillText((i + 1) + ". " + name, 40, 280 + i * 26);
      ctx.fillStyle = "#6b7280"; ctx.font = "400 12px 'JetBrains Mono', monospace";
      ctx.fillText((v.totalRecharge ? "付费 " : "") + "互动 " + v.score, 340, 280 + i * 26);
    });
  }
  const a = document.createElement("a"); a.download = "pulse-snapshot-" + Date.now() + ".png"; a.href = cv.toDataURL("image/png"); a.click();
  toast("看板快照已导出");
}

// ---------------- PK 实时事件 ----------------
function pkLabel(t) {
  return { start: "PK 开始", status: "PK 状态", scores: "PK 比分", armies: "PK 贡献", finish: "PK 结束" }[t] || t;
}
function ingestPk(liveId, data) {
  const room = getRoom(liveId);
  room.pkEvents.push({ ts: Date.now(), data });
  if (room.pkEvents.length > 60) room.pkEvents.shift();
  room.pkLatest = data;
  if (liveId === State.activeId) { renderPk(room); togglePanels(); }
}
function renderPk(room) {
  const card = $("pkCard");
  const has = room && room.pkEvents.length > 0;
  if (card) card.hidden = !has;
  if (!has) { if (card) { $("pkScoreboard").innerHTML = ""; $("pkEvents").innerHTML = ""; } return; }
  const d = room.pkLatest || {};
  const scores = d.scores || [];
  const board = (scores.length ? scores.map(s => {
    const val = s.score_blur_text || s.score_relative_text || s.score || "0";
    return '<div class="pk-player"><span class="pk-anchor">' + esc(s.anchor_id || "主播") + '</span><span class="pk-score">' + esc(String(val)) + '</span></div>';
  }).join("") : '<div class="pk-player"><span class="pk-anchor">等待比分</span><span class="pk-score">--</span></div>');
  $("pkScoreboard").innerHTML =
    '<div class="pk-battle">battle ' + esc(d.battle_id || d.context_battle_id || "?") + '</div>' + board;
  const evs = room.pkEvents.slice(-24).map(e => {
    const dd = e.data || {};
    let txt = pkLabel(dd.type);
    if (dd.type === "start" || dd.type === "status") txt += " · 状态=" + (dd.battle_status ?? "?") + " · 时长=" + (dd.duration ?? "?") + "s";
    if (dd.type === "finish") txt += " · 结果=" + (dd.end_reason ?? "?");
    if (dd.anchors && dd.anchors.length) txt += " · 贡献快照 " + dd.anchors.length + " 主播";
    return '<div class="pk-event"><span class="pk-ev-time">' + timeStr(e.ts) + '</span><span class="pk-ev-txt">' + esc(txt) + '</span></div>';
  }).join("");
  $("pkEvents").innerHTML = evs;
  $("pkEvents").scrollTop = $("pkEvents").scrollHeight;
}

// ---------------- 数据采集 ----------------
function crawlItemHTML(kind, it) {
  it = it || {};
  if (kind === "work" || kind === "user_works") {
    const title = it.title || it.desc || "无标题";
    return '<div class="crawl-item">' +
      '<div class="ci-cover">' + (it.video_cover ? '<img src="' + esc(it.video_cover) + '" onerror="this.style.display=\'none\'" alt="">' : "") + '</div>' +
      '<div class="ci-body"><div class="ci-title">' + esc(title) + '</div>' +
      '<div class="ci-meta">👍' + (it.digg_count || 0) + ' · 💬' + (it.comment_count || 0) + ' · ⭐' + (it.collect_count || 0) + ' · ' + esc(it.nickname || "") + '</div>' +
      '<div class="ci-url"><a href="' + esc(it.work_url || "#") + '" target="_blank">' + esc(it.work_url || "") + '</a></div></div></div>';
  }
  if (kind === "user") {
    return '<div class="crawl-item">' +
      '<div class="ci-cover">' + (it.avatar ? '<img src="' + esc(it.avatar) + '" onerror="this.style.display=\'none\'" alt="">' : "") + '</div>' +
      '<div class="ci-body"><div class="ci-title">' + esc(it.nickname || "未知用户") + '</div>' +
      '<div class="ci-meta">粉丝 ' + (it.follower_count || 0) + ' · 作品 ' + (it.aweme_count || 0) + '</div>' +
      '<div class="ci-url"><a href="' + esc(it.user_url || "#") + '" target="_blank">' + esc(it.user_url || "") + '</a></div></div></div>';
  }
  return '<div class="crawl-item">' +
    '<div class="ci-cover">' + (it.cover ? '<img src="' + esc(it.cover) + '" onerror="this.style.display=\'none\'" alt="">' : "") + '</div>' +
    '<div class="ci-body"><div class="ci-title">' + esc(it.title || "直播间") + '</div>' +
    '<div class="ci-meta">在线 ' + (it.user_count || 0) + '</div>' +
    '<div class="ci-url"><a href="' + esc(it.live_url || "#") + '" target="_blank">' + esc(it.live_url || "") + '</a></div></div></div>';
}
function renderCrawlResult(msg) {
  $("crawlStatus").textContent = msg.error ? ("采集失败：" + msg.error) : ("采集完成 · " + (msg.count || 0) + " 条");
  $("crawlCount").textContent = (msg.count || 0) + " 条";
  const items = msg.items || [];
  const box = $("crawlList");
  if (!items.length) { box.innerHTML = '<div class="queue-placeholder">' + (msg.error ? "出错" : "无结果") + '</div>'; return; }
  box.innerHTML = items.map(it => crawlItemHTML(msg.kind, it)).join("");
}
function initCrawlPanel() {
  $("crawlBtn").addEventListener("click", () => {
    const query = $("crawlQuery").value.trim();
    if (!query) { toast("请输入关键词或主页链接"); return; }
    const kind = $("crawlKind").value;
    const num = parseInt($("crawlNum").value || "10", 10);
    $("crawlStatus").textContent = "采集中 ...";
    $("crawlList").innerHTML = '<div class="queue-placeholder">采集中，请稍候 ...</div>';
    send({ type: "crawl", kind, query, num });
  });
}

// ---------------- 私信 ----------------
function imTypeLabel(t) {
  return { text: "文本", emoji: "表情包", voice: "语音", image: "图片", video: "分享视频", read: "已读", json: "JSON" }[t] || t;
}
function imContentHTML(data) {
  const tn = data.message_type_name || "text";
  if (data.text) return '<div class="im-text">' + esc(data.text) + '</div>';
  if (data.media_url) {
    if (tn === "image" || tn === "emoji") return '<div class="im-media"><img src="' + esc(data.media_url) + '" onerror="this.style.display=\'none\'" alt=""></div>';
    if (tn === "voice") return '<div class="im-media"><a href="' + esc(data.media_url) + '" target="_blank">🎤 语音消息</a></div>';
    return '<div class="im-media"><a href="' + esc(data.media_url) + '" target="_blank">' + esc(data.media_url) + '</a></div>';
  }
  if (data.item_id) return '<div class="im-text">分享视频 ID: ' + esc(String(data.item_id)) + '</div>';
  if (tn === "read") return '<div class="im-text dim">对方已读 #' + (data.read_index || 0) + '</div>';
  return '<div class="im-text">[' + esc(imTypeLabel(tn)) + ']</div>';
}
function renderImMessage(msg) {
  const d = msg.data || {};
  const box = $("imList");
  if (!box) return;
  // 清掉"暂无消息"空态提示
  const ph = box.querySelector(".im-empty");
  if (ph) ph.remove();
  const ts = d.ts ? d.ts * 1000 : Date.now();
  const el = document.createElement("div");
  el.className = "im-msg";
  el.innerHTML = '<div class="im-head"><span class="im-sender">' + esc(d.sender_id || "未知") + '</span>' +
    '<span class="im-type">' + esc(imTypeLabel(d.message_type_name || "")) + '</span>' +
    '<span class="im-time">' + timeStr(ts) + '</span></div>' + imContentHTML(d);
  box.appendChild(el);
  while (box.children.length > 200) box.removeChild(box.firstChild);
  box.scrollTop = box.scrollHeight;
}

let imCurrentConv = "";
function renderImThread(msg) {
  const box = $("imThread");
  const head = $("imThreadHead");
  if (!box) return;
  if (head) head.textContent = (msg && msg.ok ? (msg.title || msg.name) : (msg && msg.name ? msg.name + "（打开失败）" : "选一个会话开始聊天"))
    + (msg && msg.total ? " · " + msg.total + " 条" : "");
  if (!msg || !msg.ok) {
    box.innerHTML = '<div class="queue-placeholder">' + esc((msg && msg.reason) || "没能打开这个会话") + '</div>';
    return;
  }
  const rows = msg.rows || [];
  if (!rows.length) { box.innerHTML = '<div class="queue-placeholder">这个会话还没有消息</div>'; return; }
  box.innerHTML = rows.map(r =>
    `<div class="im-bubble ${r.from_me ? "me" : "peer"}">${esc(r.text || "")}</div>`).join("");
  box.scrollTop = box.scrollHeight;
}
function openImConv(name) {
  imCurrentConv = name || "";
  send({ type: "im_open", name: imCurrentConv });
  const head = $("imThreadHead");
  if (head) head.textContent = "正在打开 " + imCurrentConv + " …";
}
function sendImText() {
  const input = $("imText");
  if (!input) return;
  const text = (input.value || "").trim();
  if (!text) { toast("先输入内容"); return; }
  if (!imCurrentConv) { toast("先点一个会话"); return; }
  send({ type: "im_text_send", text: text });
  input.value = "";
}

let anchorChoices = ["自有主播", "重点关心", "测试线索", "外部同行"];
function renderAnchors(msg) {
  if (msg && msg.choices) anchorChoices = msg.choices;
  const box = $("anchorList");
  if (!box) return;
  const rows = (msg && msg.anchors) || [];
  if (!rows.length) {
    box.innerHTML = '<div class="queue-placeholder">还没有主播。在上面贴主页 / 直播间链接加入名单，每 60 秒自动巡检开播。</div>';
    return;
  }
  box.innerHTML = rows.map(x => {
    const live = x.live_status ? '<span class="an-live">● 在播</span>' : '<span class="an-off">未播</span>';
    const tags = anchorChoices.map(c => {
      const on = (x.tags || []).includes(c);
      return `<button class="an-tag ${on ? "on" : ""}" data-uid="${esc(x.uid || x.web_rid || x.name || "")}" data-tag="${esc(c)}">${esc(c)}</button>`;
    }).join("");
    return `<div class="an-row"><span class="an-name">${esc(x.name || x.uid || "")}</span>${live}${tags}</div>`;
  }).join("");
}
function initAnchorEvents() {
  const box = $("anchorList");
  if (!box) return;
  box.addEventListener("click", (e) => {
    const btn = e.target.closest("button.an-tag");
    if (!btn) return;
    const row = btn.closest(".an-row");
    const uid = btn.dataset.uid;
    const tag = btn.dataset.tag;
    const tags = [...row.querySelectorAll("button.an-tag.on")].map(b => b.dataset.tag);
    const next = tags.includes(tag) ? tags.filter(t => t !== tag) : tags.concat(tag);
    send({ type: "anchor_tag", target: uid, tags: next });
  });
  const addInput = $("anchorAddInput");
  const addBtn = $("anchorAddBtn");
  const doAdd = () => {
    let v = ((addInput && addInput.value) || "").trim();
    if (!v) { toast("先贴主播主页 / 直播间链接"); return; }
    if (/^\d{5,}$/.test(v)) v = "https://live.douyin.com/" + v;
    send({ type: "anchor_add", url: v });
    if (addInput) addInput.value = "";
    toast("正在解析并加入名单…");
  };
  if (addBtn) addBtn.addEventListener("click", doAdd);
  if (addInput) addInput.addEventListener("keydown", (e) => { if (e.key === "Enter") doAdd(); });
}

// 会话列表（从浏览器页面导入的）
function renderImConversations(msg) {
  const box = $("imConvList");
  if (!box) return;
  const rows = (msg && msg.rows) || [];
  if (!rows.length) {
    box.innerHTML = '<div class="queue-placeholder">还没有会话列表。' +
      '在抖音私信页按 F12 打开控制台，粘贴我给你的导出脚本，就能把会话列表导进来。</div>';
    return;
  }
  box.innerHTML = rows.map(r => {
    const t = r.ts ? timeStr(r.ts * 1000) : "";
    return `<div class="im-conv-row" data-cid="${esc(r.cid || "")}" data-name="${esc(r.name || "")}">` +
      `<span class="im-conv-name">${esc(r.name || r.cid || "")}</span>` +
      `<span class="im-conv-time">${esc(t)}</span>` +
      `<span class="im-conv-msg">${esc(r.last_msg || "")}</span></div>`;
  }).join("");
}

// 私信历史（服务端落库的，刷新页面也不丢）
function renderImHistory(msg) {
  const box = $("imList");
  if (!box) return;
  const rows = (msg && msg.messages) || [];
  box.innerHTML = "";
  if (!rows.length) {
    box.innerHTML = '<div class="queue-placeholder im-empty">还没有私信记录。' +
      '点「连接」后，有人给你发私信就会出现在这里（抖音没有提供"拉取历史会话列表"的公开接口，' +
      '所以我们只能从连接成功那一刻开始接收并入库）。</div>';
    return;
  }
  rows.forEach(r => {
    const el = document.createElement("div");
    el.className = "im-msg";
    el.innerHTML = '<div class="im-head"><span class="im-sender">' + esc(r.sender_id || "未知") + '</span>' +
      '<span class="im-time">' + timeStr((r.ts || 0) * 1000) + '</span></div>' +
      '<div class="im-text">' + esc(r.text || "") + '</div>';
    box.appendChild(el);
  });
  box.scrollTop = box.scrollHeight;
}
function updateImStatus(msg) {
  const cls = { connected: "on", connecting: "connecting", error: "error", off: "off", closed: "off" }[msg.state] || "off";
  $("imStatusLight").className = "status-dot sm " + cls;
  $("imStatusText").textContent = msg.message || msg.state || "未连接";
}
function renderImSent(msg) {
  $("imSendStatus").textContent = msg.ok ? ("发送成功 → " + (msg.to_user_id || "")) : ("发送失败：" + (msg.error || "未知"));
}
function initImThreadEvents() {
  const list = $("imConvList");
  if (list) list.addEventListener("click", (e) => {
    const row = e.target.closest(".im-conv-row");
    if (row) openImConv(row.dataset.name || (row.querySelector(".im-conv-name") || {}).textContent || "");
  });
  const btn = $("imTextSend");
  if (btn) btn.addEventListener("click", sendImText);
  const input = $("imText");
  if (input) input.addEventListener("keydown", (e) => { if (e.key === "Enter") sendImText(); });
}

function initImPanel() {
  $("imStartBtn").addEventListener("click", () => { send({ type: "im_start" }); });
  // 进面板先显示已入库的私信（刷新页面也不丢）
  send({ type: "im_history" });
  // 以及导入过的会话列表
  send({ type: "im_conversations" });
  $("imStopBtn").addEventListener("click", () => { send({ type: "im_stop" }); });
  $("imSendBtn").addEventListener("click", () => {
    const to = $("imTo").value.trim();
    const content = $("imContent").value.trim();
    if (!to) { toast("请输入对方 uid 或主页链接"); return; }
    if (!content) { toast("请输入消息内容"); return; }
    $("imSendStatus").textContent = "发送中 ...";
    send({ type: "im_send", to, content });
    $("imContent").value = "";
  });
  $("imClear").addEventListener("click", () => { $("imList").innerHTML = ""; });
}


// ---------------- 主循环 / 启动 ----------------
function mainLoop() {
  const r = activeRoom();
  if (r) {
    ensureBucket(r);
    const b = curBucket(r);
    if (r.online) b.online = r.online;
    renderKPI(r);
    drawTrend(r);
    drawWave(r);
    renderDanmaku(r);
    renderTimeline(r);
    const lb = lastN(r, 1)[0] || {};
    const rate = (lb.chat || 0) + (lb.gift || 0) + (lb.like || 0) + (lb.member || 0);
    $("sbRate").textContent = rate.toFixed(1);
    State._tn = (State._tn || 0) + 1;
    if (State._tn % 4 === 0) renderWordCloud(r);
  }
  $("sbUptime").textContent = fmtDur(Math.floor((Date.now() - State.startTs) / 1000));
  if (State.stats) {
    const s = State.stats;
    const pk = $("sbPkUid"), br = $("sbPkBridged"), rs = $("sbPkResolved");
    if (pk) pk.textContent = s.pk_uids ?? 0;
    if (br) br.textContent = s.pk_bridged ?? 0;
    if (rs) rs.textContent = s.pk_resolved ?? 0;
    // 回填进度：已解析 / (已解析 + 待解析)
    const done = s.identified ?? 0;
    const pend = s.pending ?? 0;
    const total = done + pend;
    const bf = $("sbBackfill"), pd = $("sbPending");
    if (bf) bf.textContent = total > 0 ? Math.round(done / total * 100) + "%" : "--";
    if (pd) {
      // 待解析只算「有 sec_uid 能查主页」的；匿名无凭据的另算，避免看着像没干活
      const anon = s.anon_pending ?? 0;
      pd.textContent = pend.toLocaleString("zh-CN") +
        (anon > 0 ? " ｜ 无凭据 " + anon.toLocaleString("zh-CN") : "");
      pd.title = "待解析 = 有 sec_uid、有等级、还没查到真名的人；无凭据 = 有等级但完全匿名、暂时查不到的人";
    }
  }
}

function init() {
  initParticles();
  initNav();
  document.querySelectorAll(".nav-item").forEach(btn => btn.addEventListener("mouseenter", playSound));
  initTabs();
  initIsland();
  initRightPanel();
  initMiniDrag();
  initContextMenu();
  initToggles();
  initCrawlPanel();
  initImPanel();
  initImThreadEvents();
  initIdentity();
  initLivebot();
  initAnchorEvents();
  initCueCard();
  initRoomsHistory();
  initReportModal();
  initQuickOpen();
  $("trendLegend").innerHTML =
    '<span><i style="background:' + C.cyan + '"></i>弹幕</span>' +
    '<span><i style="background:' + C.amber + '"></i>礼物</span>' +
    '<span><i style="background:' + C.primary + '"></i>在线</span>';
  updateConnUI();
  connectWS();
  setInterval(mainLoop, 500);
  // 每 12 秒静默拉一次名单：后台身份回填一直在跑（约 60 人/分钟），
  // 这样新解析出的真名会自动刷出来，不用手动刷新页面。
  setInterval(refreshViewersQuiet, 12000);
}

function refreshViewersQuiet() {
  if (!State.connected) return;
  const room = activeRoom();
  if (!room || room.state === "idle") return;
  if (document.hidden) return;   // 页面在后台时不打扰
  send({ type: "viewers", live_id: room.liveId });
  // 顺带刷新一次库统计（PK 身份数会随收割增长）
  State._statsTick = (State._statsTick || 0) + 1;
  if (State._statsTick % 2 === 1) send({ type: "stats" });
  // PK 身份卡每 36 秒刷新一次（收割是后台持续发生的）
  if (State._statsTick % 3 === 1) send({ type: "pk_identity" });
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();
