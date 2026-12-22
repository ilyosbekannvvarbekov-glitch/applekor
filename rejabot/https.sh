#!/bin/bash
# Rejam Mini App uchun HTTPS (Caddy + sslip.io)
set -e
HOST=167-71-39-68.sslip.io
if ! command -v caddy >/dev/null; then
  apt-get update -qq
  apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https curl gnupg >/dev/null
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -qq && apt-get install -y -qq caddy >/dev/null
fi
cat > /etc/caddy/Caddyfile <<CF
$HOST {
  encode gzip
  handle /api/* {
    reverse_proxy 127.0.0.1:8081
  }
  handle {
    root * /opt/rejam/web
    file_server
  }
}
CF
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; fi
systemctl enable -q caddy && systemctl restart caddy
sleep 15
if curl -fsS -o /dev/null "https://$HOST/"; then echo "✅✅✅ HTTPS ISHLAYAPTI: https://$HOST/"; else echo "⚠️ HTTPS hali tayyor emas:"; journalctl -u caddy -n 12 --no-pager | cut -c1-200; fi
