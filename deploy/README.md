# Pulse 部署（云服务器）

目标：把 Pulse 跑在一台 Linux 云服务器上，浏览器直接访问 `http://<公网IP>:8765`。

> 适用：Oracle Cloud Always Free（ARM 2核12G，Ubuntu 24.04）、腾讯云/阿里云轻量（2核2G 起）。

## 0. 先测这台机能不能连抖音

```bash
git clone https://github.com/wsnjn/dy-live.git /opt/pulse
cd /opt/pulse
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt      # 见下面的“依赖说明”
.venv/bin/python tests/host_probe.py           # 只测网络
```

- 退出码 `0`：网络通，可以继续；
- `1`：连不上抖音（换机房/换线路）；
- `2`：能连但直播间解析失败（多半是 Cookie 失效或 IP 被风控）。

**境外机房注意**：Oracle/GCP 的 IP 访问抖音可能被风控。先跑 `--room <web_rid>`，
确认 `[LIVE]` 一行是 `OK` 再决定要不要把登录态放上去。

## 1. 一键安装

```bash
sudo bash deploy/setup.sh
```

脚本做这些事（可重复执行）：

1. `apt install` python3 / venv / git / curl / ufw；
2. 仓库放到 `/opt/pulse`（已存在就 `git pull`）；
3. 建 `.venv` 并装 `requirements.txt`（ARM 上 `av`/`opencv`/`ctranslate2` 有 aarch64 wheel，耐心等）；
4. 没有 `.env` 就复制 `.env.example`，并提示你填 `DY_COOKIES / DY_LIVE_COOKIES`；
5. 写 `/etc/systemd/system/pulse.service` 并 `enable --now`；
6. `ufw allow 22,8765,8766/tcp`（Oracle 的 Ubuntu 镜像还要额外放行 iptables，脚本里已处理）；
7. 跑一次 `tests/host_probe.py`，把结果留在屏幕上。

常用参数：

```bash
sudo APP_DIR=/opt/pulse SERVICE_USER=ubuntu REPO_URL=https://github.com/wsnjn/dy-live.git bash deploy/setup.sh
```

## 2. 填 Cookie 并重启

```bash
sudo nano /opt/pulse/.env       # 填 DY_COOKIES / DY_LIVE_COOKIES
sudo systemctl restart pulse
sudo systemctl status pulse --no-pager
journalctl -u pulse -f          # 看日志
```

浏览器打开 `http://<公网IP>:8765`。

## 3. 端口与反向代理

默认两个端口：`8765`（页面 + REST）、`8766`（WebSocket）。

- 只开 8765/8766 直连：最简单，适合内网或测试；
- 只想要一个 443 端口：用 `deploy/Caddyfile` 反代（`/ws` → 8766，其余 → 8765），
  前端会自动把 WS 地址切成同源 `/ws`（已内置）。

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
# 按 https://caddyserver.com/docs/install 装 Caddy 后：
sudo cp /opt/pulse/deploy/Caddyfile /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

## 4. 依赖说明（ARM 机器）

`requirements.txt` 里有 `opencv-python-headless`、`av`、`faster-whisper`（会带 `ctranslate2`），
它们都有 aarch64 wheel，但安装包大（约 300–500MB）。如果只想先跑控制台：

```bash
.venv/bin/pip install -r requirements.txt   # 完整装
# 装不动就先跳过大依赖（会失去语音转写，其他功能正常）：
grep -v -E "faster-whisper|av|opencv" requirements.txt > /tmp/req-lite.txt
.venv/bin/pip install -r /tmp/req-lite.txt
```

## 5. 浏览器自动化（livebot / 私信）说明

`pulse/livebot.py` 和 `pulse/im_bridge.py` 需要一个**带登录态的浏览器** + CDP 端口：

```bash
sudo apt install -y chromium-browser xvfb
chromium-browser --headless=new --no-sandbox --remote-debugging-port=9222 \
    --user-data-dir=/opt/pulse/datas/chrome-profile &
```

- 首次登录要扫码：用 SSH 端口转发把 `http://127.0.0.1:9222` 转发到自己电脑，
  在本地浏览器打开 `http://127.0.0.1:9222/json/list` 找到抖音页，扫码登录一次；
- 登录态存在 `/opt/pulse/datas/chrome-profile`，之后重启浏览器不用再扫；
- **服务器 IP 与手机常用地不一致时，抖音大概率要求验证**——这也是为什么建议先跑
  `host_probe.py`，并且 livebot 先小批量试。

## 6. 常见问题

| 现象 | 处理 |
| --- | --- |
| 页面打不开 | `ufw status`、云厂商安全组、Oracle 的 iptables 都要放行 8765 |
| 页面开了但数据不动 | 8766 没放行，或反代没配 `/ws` |
| `systemctl status` 一直 restart | `journalctl -u pulse -n 100`，多半是 `.env` 缺 Cookie 或依赖没装完 |
| 直播间一直“连接中” | 抖音 IP 风控，先跑 `host_probe.py --room <web_rid>` |
