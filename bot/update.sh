#!/bin/bash
# Bot kodini yangilash + yangi token qo'yish
R=https://raw.githubusercontent.com/ilyosbekannvvarbekov-glitch/applekor/main/bot
cd /opt/applekor || exit 1
cp data.json "data.backup.$(date +%Y%m%d-%H%M).json" 2>/dev/null
curl -fsSL "$R/bot.py" -o bot.py.new && curl -fsSL "$R/data.json" -o data.json.new || { echo "❌ Yuklab bo'lmadi"; exit 1; }
mv bot.py.new bot.py && mv data.json.new data.json
echo "✅ Bot kodi yangilandi."
bash <(curl -fsSL "$R/token.sh")
