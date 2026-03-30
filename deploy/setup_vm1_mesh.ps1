# === ВМ 1 (tg-bot-vm) — Mesh перенастройка ===
# Аккаунт: amigosv11@gmail.com, проект: vallround
# ВАЖНО: сначала выполни: gcloud config set account amigosv11@gmail.com

# Нужно узнать зону ВМ 1 — скорее всего us-central1-a или us-central1-c
# Проверь: gcloud compute instances list --project=vallround

$zone = "us-central1-a"  # <-- ПОМЕНЯЙ если зона другая

gcloud compute ssh tg-bot-vm --project=vallround --zone=$zone --command="sudo systemctl stop wg-quick@wg0 && sudo cp /etc/wireguard/wg0.conf /etc/wireguard/wg0.conf.bak && sudo bash -c 'cat > /etc/wireguard/wg0.conf << WGEOF
[Interface]
Address = 10.66.66.1/24
ListenPort = 62623
PrivateKey = $(sudo grep PrivateKey /etc/wireguard/wg0.conf.bak | cut -d= -f2- | tr -d \ )
PostUp = iptables -I INPUT -p udp --dport 62623 -j ACCEPT
PostUp = iptables -I FORWARD -i wg0 -j ACCEPT
PostUp = iptables -t nat -A POSTROUTING -o ens4 -j MASQUERADE
PostDown = iptables -D INPUT -p udp --dport 62623 -j ACCEPT
PostDown = iptables -D FORWARD -i wg0 -j ACCEPT
PostDown = iptables -t nat -D POSTROUTING -o ens4 -j MASQUERADE

# VM2 (vm2, Worker)
[Peer]
PublicKey = NSF5FCkJLXgdYrfxvSwDhZ8YEiRhSj5xIWBgKC3Ip1c=
Endpoint = 34.121.138.1:59335
AllowedIPs = 10.66.66.2/32
PersistentKeepalive = 25

# VM3 (vm3, Gateway + PC + Phone)
[Peer]
PublicKey = 9FfTwE0q6LwCH8yJJ4nfBybE2X6aw30sDiQxwbZ36k4=
Endpoint = 34.171.162.125:53994
AllowedIPs = 10.66.66.3/32, 10.66.66.10/32, 10.66.66.20/32
PersistentKeepalive = 25
WGEOF' && echo 'net.ipv4.ip_forward=1' | sudo tee /etc/sysctl.d/99-forward.conf && sudo sysctl -p /etc/sysctl.d/99-forward.conf && sudo systemctl start wg-quick@wg0 && sleep 1 && echo '=== WG STATUS ===' && sudo wg show && echo '=== IP ===' && ip addr show wg0" 2>&1
