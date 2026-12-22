#!/bin/bash
# Katalogni GitHub'dan serverga tortadi: bash sync.sh <commit>
C=${1:-main}; R=https://raw.githubusercontent.com/ilyosbekannvvarbekov-glitch/applekor/$C
cd /opt/applekor || exit 1
curl -fsSL "$R/bot/data.json" -o data.json.new && python3 -c "import json;json.load(open('data.json.new'))" || { echo "❌ data.json"; exit 1; }
mv data.json.new data.json
mkdir -p webapp/img
python3 -c "import json;[print(p['image']) for p in json.load(open('data.json'))['products'] if p.get('image')]" | while read f; do
  [ -f "webapp/$f" ] || curl -fsSL "$R/$f" -o "webapp/$f" || echo "⚠️ $f"
done
systemctl restart applekor && sleep 5 && echo "✅ Katalog: $(python3 -c "import json;print(len(json.load(open('data.json'))['products']))") ta telefon, bot: $(systemctl is-active applekor)"
