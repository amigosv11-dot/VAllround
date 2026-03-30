# === ВМ 3 (vm3) — Mesh перенастройка + Шлюз для ПК ===
# Аккаунт: tvinarena123@gmail.com, проект: LLMpro
# ВАЖНО: сначала выполни: gcloud config set account tvinarena123@gmail.com

# Проверь зону: gcloud compute instances list --project=LLMpro
$zone = "us-central1-a"  # <-- ПОМЕНЯЙ если зона другая

gcloud compute ssh vm3 --project=LLMpro --zone=$zone --command="sudo systemctl stop wg-quick@wg0 && sudo cp /etc/wireguard/wg0.conf /etc/wireguard/wg0.conf.bak && sudo bash -c 'cat > /etc/wireguard/wg0.conf << WGEOF
[Interface]
Address = 10.66.66.3/24
ListenPort = 53994
PrivateKey = $(sudo grep PrivateKey /etc/wireguard/wg0.conf.bak | cut -d= -f2- | tr -d \ )
PostUp = iptables -I INPUT -p udp --dport 53994 -j ACCEPT
PostUp = iptables -I FORWARD -i wg0 -j ACCEPT
PostUp = iptables -t nat -A POSTROUTING -o ens4 -j MASQUERADE
PostDown = iptables -D INPUT -p udp --dport 53994 -j ACCEPT
PostDown = iptables -D FORWARD -i wg0 -j ACCEPT
PostDown = iptables -t nat -D POSTROUTING -o ens4 -j MASQUERADE

# VM1 (tg-bot-vm, Orchestrator)
[Peer]
PublicKey = 1RceFJ9epHNmZWx7tgRQCPZ7bQVC+jxLfvh0j9DJOxM=
Endpoint = 34.42.65.218:62623
AllowedIPs = 10.66.66.1/32
PersistentKeepalive = 25

# VM2 (vm2, Worker)
[Peer]
PublicKey = NSF5FCkJLXgdYrfxvSwDhZ8YEiRhSj5xIWBgKC3Ip1c=
Endpoint = 34.121.138.1:59335
AllowedIPs = 10.66.66.2/32
PersistentKeepalive = 25

# PC (ПК из России)
[Peer]
PublicKey = НУЖНО_СГЕНЕРИРОВАТЬ_НА_ПК
AllowedIPs = 10.66.66.10/32

# Phone (Телефон)
[Peer]
PublicKey = НУЖНО_СГЕНЕРИРОВАТЬ_НА_ТЕЛ
AllowedIPs = 10.66.66.20/32
WGEOF' && echo 'net.ipv4.ip_forward=1' | sudo tee /etc/sysctl.d/99-forward.conf && sudo sysctl -p /etc/sysctl.d/99-forward.conf && sudo systemctl start wg-quick@wg0 && sleep 1 && echo '=== WG STATUS ===' && sudo wg show && echo '=== IP ===' && ip addr show wg0" 2>&1


# ========================================================================
# ПОСЛЕ настройки ВМ 3 — Конфиг для ПК (Windows WireGuard клиент):
# ========================================================================
# Сначала на ПК сгенерируй ключи:
#   wg genkey | tee pc_privatekey | wg pubkey > pc_publickey
# Затем вставь PublicKey из pc_publickey в секцию [Peer] # PC на ВМ 3
#
# Конфиг для ПК (сохранить как vallround_vpn.conf и импортировать в WireGuard):
#
# [Interface]
# Address = 10.66.66.10/32
# PrivateKey = <содержимое pc_privatekey>
# DNS = 1.1.1.1
#
# [Peer]
# PublicKey = 9FfTwE0q6LwCH8yJJ4nfBybE2X6aw30sDiQxwbZ36k4=
# Endpoint = 34.171.162.125:53994
# AllowedIPs = 10.66.66.0/24
# PersistentKeepalive = 25
