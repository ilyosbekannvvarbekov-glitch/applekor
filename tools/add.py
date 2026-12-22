#!/usr/bin/env python3
"""Usage: add.py SRC_IMG CATEGORY NAME MEMORY BATTERY COLOR PRICE"""
import json, sys, re
from PIL import Image, ImageOps
src, cat, name, mem, bat, color, price = sys.argv[1:8]
base = re.sub(r'[^a-z0-9]+', '', (name + mem).lower())
paths = ['bot/data.json', 'products.json']
ids = {p['id'] for p in json.load(open(paths[0]))['products']}
pid, n = base, 2
while pid in ids:
    pid = f"{base}_{n}"; n += 1
im = ImageOps.exif_transpose(Image.open(src)).convert('RGB')
im.thumbnail((900, 1200))
im.save(f'img/{pid}.jpg', quality=82, optimize=True)
prod = {"id": pid, "category": cat, "name": name, "memory": mem, "battery": bat, "color": color,
        "price": price, "image": f"img/{pid}.jpg",
        "extra_uz": "UZIMEI ✓ · Sug'urta 3 oy · Kafolat 7 kun",
        "extra_ru": "UZIMEI ✓ · Страховка 3 мес · Гарантия 7 дней"}
for p in paths:
    d = json.load(open(p)); d['products'].append(prod)
    json.dump(d, open(p, 'w'), ensure_ascii=False, indent=1)
print(pid)
