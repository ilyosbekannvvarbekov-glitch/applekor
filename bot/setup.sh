#!/bin/bash
# Apple Kor botini serverga o'rnatish (Ubuntu 24.04)
set -e
APP=/opt/applekor
REPO_URL=https://github.com/ilyosbekannvvarbekov-glitch/applekor.git

echo "=== 1/5 Kerakli dasturlar o'rnatilmoqda ==="
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip git >/dev/null

echo "=== 2/5 Bot kodi yuklanmoqda ==="
rm -rf /tmp/applekor_src
git clone -q --depth 1 "$REPO_URL" /tmp/applekor_src
mkdir -p "$APP/webapp/img"
cp /tmp/applekor_src/bot/bot.py /tmp/applekor_src/bot/requirements.txt "$APP/"
[ -f "$APP/data.json" ] || cp /tmp/applekor_src/bot/data.json "$APP/"
cp /tmp/applekor_src/index.html "$APP/webapp/"
cp -n /tmp/applekor_src/img/* "$APP/webapp/img/" 2>/dev/null || true

echo "=== 3/5 Python kutubxonalari ==="
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"

echo "=== 4/5 Sozlamalar ==="
if [ ! -f "$APP/.env" ]; then
  echo ""
  echo ">>> BotFather bergan BOT TOKENni qo'ying va Enter bosing (ekranda ko'rinmaydi):"
  read -rs BOT_TOKEN < /dev/tty
  echo ""
  echo ">>> GitHub tokenini qo'ying (Mini App avtomatik yangilanishi uchun). Yo'q bo'lsa — shunchaki Enter:"
  read -rs GH_TOKEN < /dev/tty
  echo ""
  cat > "$APP/.env" <<EOF
BOT_TOKEN=$BOT_TOKEN
ADMIN_CHAT_ID=6728612214
WEBAPP_URL=https://ilyosbekannvvarbekov-glitch.github.io/applekor/
GH_REPO=ilyosbekannvvarbekov-glitch/applekor
GH_TOKEN=$GH_TOKEN
EOF
  chmod 600 "$APP/.env"
  unset BOT_TOKEN GH_TOKEN
fi

echo "=== 5/5 Bot doimiy ishlaydigan qilib sozlanmoqda ==="
cat > /etc/systemd/system/applekor.service <<EOF
[Unit]
Description=Apple Kor Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$APP
ExecStart=$APP/venv/bin/python $APP/bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q applekor
systemctl restart applekor
sleep 6
if systemctl is-active -q applekor; then
  echo ""
  echo "✅✅✅ BOT ISHLAYAPTI! Endi bu oynani yopsangiz ham bot ishlayveradi."
else
  echo "❌ Bot ishga tushmadi. Quyidagi xatoni Claude'ga yuboring:"
  journalctl -u applekor -n 20 --no-pager
fi
