#!/usr/bin/env bash
# Pulse 云服务器一键安装（Ubuntu 22.04 / 24.04，x86_64 或 arm64）
#
# 用法：
#   sudo bash deploy/setup.sh
#   sudo APP_DIR=/opt/pulse SERVICE_USER=ubuntu bash deploy/setup.sh
#
# 做的事：装依赖 → 拉仓库 → 建 venv → 装 requirements → 写 systemd → 开防火墙 → 跑探测
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/wsnjn/dy-live.git}"
APP_DIR="${APP_DIR:-/opt/pulse}"
SERVICE_USER="${SERVICE_USER:-${SUDO_USER:-$(id -un)}}"
HTTP_PORT="${HTTP_PORT:-8765}"
WS_PORT="${WS_PORT:-8766}"
SERVICE_NAME="pulse"

log() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m!! %s\033[0m\n' "$*"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "请用 sudo 运行：sudo bash deploy/setup.sh" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive

log "1/7 安装系统依赖"
apt-get update -y
apt-get install -y python3 python3-venv python3-pip git curl ca-certificates ufw

PY_VER="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
log "python3 版本：$PY_VER"
case "$PY_VER" in
  3.1[0-9]) ;;
  *) warn "Pulse 推荐 Python 3.10+，当前 $PY_VER，如遇依赖问题请换 Ubuntu 24.04" ;;
esac

log "2/7 准备代码：$APP_DIR"
if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" remote set-url origin "$REPO_URL"
  git -C "$APP_DIR" fetch --depth 1 origin master
  git -C "$APP_DIR" reset --hard origin/master
else
  mkdir -p "$(dirname "$APP_DIR")"
  git clone --depth 1 "$REPO_URL" "$APP_DIR"
fi
chown -R "$SERVICE_USER":"$SERVICE_USER" "$APP_DIR"

log "3/7 创建虚拟环境并安装依赖"
sudo -u "$SERVICE_USER" python3 -m venv "$APP_DIR/.venv"
sudo -u "$SERVICE_USER" "$APP_DIR/.venv/bin/pip" install --upgrade pip wheel
sudo -u "$SERVICE_USER" "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

log "4/7 检查 .env"
if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  chown "$SERVICE_USER":"$SERVICE_USER" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
  warn "已生成 $APP_DIR/.env，但 Cookie 还是空的。"
  warn "请编辑它填好 DY_COOKIES / DY_LIVE_COOKIES，然后 systemctl restart $SERVICE_NAME"
fi

log "5/7 写入 systemd 服务"
cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=Pulse 直播数据监听与 AI 陪伴中台
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
Environment=PYTHONUNBUFFERED=1
ExecStart=${APP_DIR}/.venv/bin/python -m pulse.server
Restart=always
RestartSec=5
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"

log "6/7 防火墙"
ufw allow 22/tcp >/dev/null 2>&1 || true
ufw allow "${HTTP_PORT}"/tcp >/dev/null 2>&1 || true
ufw allow "${WS_PORT}"/tcp >/dev/null 2>&1 || true
ufw --force enable >/dev/null 2>&1 || true

# Oracle Cloud 的 Ubuntu 镜像自带 iptables REJECT，会盖掉 ufw，这里补一条并持久化
if iptables -C INPUT -p tcp --dport "${HTTP_PORT}" -j ACCEPT 2>/dev/null; then
  :
else
  iptables -I INPUT 1 -p tcp --dport "${HTTP_PORT}" -j ACCEPT || true
  iptables -I INPUT 1 -p tcp --dport "${WS_PORT}" -j ACCEPT || true
  if command -v netfilter-persistent >/dev/null 2>&1; then
    netfilter-persistent save || true
  elif [ -d /etc/iptables ]; then
    iptables-save > /etc/iptables/rules.v4 || true
  fi
fi

log "7/7 自检"
sleep 3
systemctl --no-pager --lines=5 status "$SERVICE_NAME" || true
echo
echo "--- 本机端口 ---"
ss -lntp 2>/dev/null | grep -E ":(${HTTP_PORT}|${WS_PORT})" || warn "端口还没起来，看 journalctl -u ${SERVICE_NAME} -n 80"
echo
echo "--- 抖音连通性探测 ---"
sudo -u "$SERVICE_USER" "$APP_DIR/.venv/bin/python" "$APP_DIR/tests/host_probe.py" || \
  warn "探测未通过：网络/风控问题，先解决再填 Cookie"

IP="$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')"
cat <<EOF

============================================================
 安装完成。记得去云厂商控制台的「安全组/安全列表」也放行
   TCP ${HTTP_PORT}（页面）  TCP ${WS_PORT}（WebSocket）

 访问：http://${IP}:${HTTP_PORT}
 日志：journalctl -u ${SERVICE_NAME} -f
 重启：systemctl restart ${SERVICE_NAME}
============================================================
EOF
