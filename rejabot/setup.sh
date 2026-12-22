#!/bin/bash
# Rejam botini o'rnatish / yangilash: bash <(curl -fsSL .../rejabot/setup.sh) [commit]
C=${1:-main}
R=https://raw.githubusercontent.com/ilyosbekannvvarbekov-glitch/applekor/$C/rejabot
D=/opt/rejam
mkdir -p $D && cd $D || exit 1
mkdir -p web
for f in bot.py api.py tips.py web/index.html; do
  curl -fsSL "$R/$f" -o "$f.new" && mv "$f.new" "$f" || { echo "❌ $f yuklanmadi"; exit 1; }
done
PY=/opt/applekor/venv/bin/python
if [ ! -s .env ] || ! grep -q "^BOT_TOKEN=." .env; then
  echo ""
  echo ">>> Rejam botining TOKENini qo'ying (faqat token), keyin Enter bosing:"
  read -r TOKEN
  TOKEN=$(echo "$TOKEN" | tr -d '[:space:]')
  if ! [[ "$TOKEN" =~ ^[0-9]{6,12}:[A-Za-z0-9_-]{30,}$ ]]; then echo "❌ Token noto'g'ri ko'rinishda. Qaytadan ishga tushiring."; exit 1; fi
  printf "BOT_TOKEN=%s\nADMIN_ID=6728612214\n" "$TOKEN" > .env
  chmod 600 .env
fi
cat > /etc/systemd/system/rejam.service <<UNIT
[Unit]
Description=Rejam Telegram bot
After=network-online.target
[Service]
WorkingDirectory=$D
ExecStart=$PY $D/bot.py
Restart=always
RestartSec=5
MemoryMax=220M
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q rejam
systemctl restart rejam
sleep 12
if systemctl is-active -q rejam && journalctl -u rejam -n 20 --no-pager | grep -q "Run polling"; then
  echo "✅✅✅ REJAM BOTI ISHLAYAPTI!"
else
  echo "⚠️ Muammo bor:"; journalctl -u rejam -n 15 --no-pager | cut -c1-180
fi
