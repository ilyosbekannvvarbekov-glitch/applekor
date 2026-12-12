#!/bin/bash
# Bot tokenini almashtirish
echo ""
echo ">>> Yangi BOT TOKENni qo'ying (yoki qo'lda yozing), keyin Enter bosing:"
read -r T < /dev/tty
T=$(printf '%s' "$T" | tr -d ' \r\n\t')
if [[ ! "$T" =~ ^[0-9]{6,}:[A-Za-z0-9_-]{30,}$ ]]; then
  echo "❌ Token noto'g'ri ko'rinishda (${#T} ta belgi). Qaytadan urinib ko'ring."
  exit 1
fi
sed -i "s#^BOT_TOKEN=.*#BOT_TOKEN=$T#" /opt/applekor/.env
unset T
clear
systemctl restart applekor
sleep 6
if systemctl is-active -q applekor; then
  echo "✅✅✅ BOT ISHLAYAPTI! Bu oynani yopsangiz ham bot ishlayveradi."
else
  echo "❌ Xato:"; journalctl -u applekor -n 5 --no-pager | tail -3
fi
