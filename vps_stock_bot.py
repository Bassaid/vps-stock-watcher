import gzip
import json
import os
import socket
import time
import urllib.parse
import urllib.request

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
HETZNER_TOKEN = os.getenv("HETZNER_TOKEN", "").strip()
SEND_TEST_MESSAGE = os.getenv("SEND_TEST_MESSAGE", "false").lower() == "true"

# 1) باقات OVHcloud VPS الأوروبية المستهدفة (Linux فقط)
OVH_SUBSIDIARY = os.getenv("OVH_SUBSIDIARY", "IE")  # IE أو FR
OVH_VPS_PLANS = [
    ("vps-2027-model3", "VPS-3 (12GB / 2Gbps Unmetered)", "https://www.ovhcloud.com/en/vps/"),
    ("vps-2027-model4", "VPS-4 (24GB / 3Gbps Unmetered)", "https://www.ovhcloud.com/en/vps/"),
]

# 2) باقات OVHcloud Eco Dedicated السرية والذهبية (SSD / NVMe فقط في أوروبا — يتجاهل HDD تلقائياً)
OVH_ECO_PLANS = [
    ("25skb012", "KS-B (€9.99 | 32GB | SSD | 500Mbps)", "https://eco.ovhcloud.com/en/kimsufi/ks-b/"),
    ("25skc012", "KS-C (€11.99 | 6c/12t | 32GB | SSD | 500Mbps)", "https://eco.ovhcloud.com/en/kimsufi/ks-c/"),
    ("24sk50-v1", "KS-5 (€17.99 | 32GB | NVMe | 500Mbps)", "https://eco.ovhcloud.com/en/kimsufi/ks-5/"),
    ("26sk50b-v1", "KS-5-B (€21.99 | 16GB | NVMe | 500Mbps)", "https://eco.ovhcloud.com/en/kimsufi/ks-5-b/"),
    ("26sk50a-v1", "KS-5-A (€26.99 | 32GB | 2x960 NVMe | 500Mbps)", "https://eco.ovhcloud.com/en/kimsufi/ks-5-a/"),
    ("24sys01-v1", "SYS-1 (€29.99 | 6c/12t | 32GB | NVMe | 1Gbps)", "https://eco.ovhcloud.com/en/soyoustart/sys-1/"),
]
EU_ECO_DCS = {"gra", "rbx", "sbg", "fra", "lon", "waw", "par", "lim", "mil", "eri"}

# 3) اختياري: مراقبة Hetzner في ألمانيا فقط (fsn1, nbg1) إذا أضفت HETZNER_TOKEN
TARGET_HETZNER_TYPES = {"cx23", "cx33", "cx43", "cax11"}
TARGET_HETZNER_LOCS = {"fsn1", "nbg1"}

# فرض IPv4 للسرعة والاستقرار
_orig_getaddrinfo = socket.getaddrinfo
def _ipv4_only_getaddrinfo(*args, **kwargs):
    return [r for r in _orig_getaddrinfo(*args, **kwargs) if r[0] == socket.AF_INET]
socket.getaddrinfo = _ipv4_only_getaddrinfo  # type: ignore[assignment]


def http_get_json(url: str, headers: dict[str, str] | None = None):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "VPSStockWatcher/3.0",
            "Accept-Encoding": "gzip",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def send_telegram(message: str) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise RuntimeError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID secret.")
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode(
        {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def check_ovh_vps_stock() -> list[str]:
    lines: list[str] = []
    for plan_code, label, order_url in OVH_VPS_PLANS:
        url = (
            f"https://eu.api.ovh.com/v1/vps/order/rule/datacenter"
            f"?ovhSubsidiary={urllib.parse.quote(OVH_SUBSIDIARY)}"
            f"&planCode={urllib.parse.quote(plan_code)}"
        )
        try:
            data = http_get_json(url)
        except Exception as exc:
            print(f"[OVH VPS ERR] {plan_code}: {exc}")
            continue

        dcs = []
        for dc in data.get("datacenters", []):
            region_code = str(dc.get("code", "")).lower()
            linux_status = str(dc.get("linuxStatus", "")).lower()
            if region_code.startswith("eu-") and linux_status == "available":
                dcs.append(f"{dc.get('datacenter')} ({region_code})")

        if dcs:
            lines.append(
                f"🔥 <b>OVH {label}</b>\n"
                f"   📍 {', '.join(sorted(set(dcs)))}\n"
                f"   🔗 {order_url}"
            )
    return lines


def check_ovh_eco_stock() -> list[str]:
    lines: list[str] = []
    for plan_code, label, order_url in OVH_ECO_PLANS:
        url = (
            f"https://eu.api.ovh.com/v1/dedicated/server/datacenter/availabilities"
            f"?planCode={urllib.parse.quote(plan_code)}"
        )
        try:
            items = http_get_json(url)
        except Exception as exc:
            print(f"[OVH ECO ERR] {plan_code}: {exc}")
            continue

        hits: list[str] = []
        for item in items:
            storage = str(item.get("storage", "")).lower()
            # تجاهل الأقراص الميكانيكية (HDD) والتركيز على SSD / NVMe فقط
            if "ssd" not in storage and "nvme" not in storage:
                continue

            mem = str(item.get("memory", ""))
            eu_dcs = []
            for dc in item.get("datacenters", []):
                dc_code = str(dc.get("datacenter", "")).lower()
                avail = str(dc.get("availability", "")).lower()
                if dc_code in EU_ECO_DCS and avail not in ("unavailable", "unknown", ""):
                    eu_dcs.append(f"{dc_code.upper()}({avail})")

            if eu_dcs:
                hits.append(f"{', '.join(eu_dcs)} [{mem} | {storage}]")

        if hits:
            lines.append(
                f"💎 <b>OVH Eco {label}</b>\n"
                + "\n".join(f"   📍 {h}" for h in hits[:3])
                + f"\n   🔗 {order_url}"
            )
    return lines


def check_hetzner_stock() -> list[str]:
    if not HETZNER_TOKEN:
        return []
    headers = {"Authorization": f"Bearer {HETZNER_TOKEN}"}
    try:
        st_data = http_get_json("https://api.hetzner.cloud/v1/server_types", headers)
        dc_data = http_get_json("https://api.hetzner.cloud/v1/datacenters", headers)
    except Exception as exc:
        print(f"[HETZNER ERR] {exc}")
        return []

    id_to_name = {
        int(st["id"]): str(st["name"]).lower()
        for st in st_data.get("server_types", [])
        if str(st.get("name", "")).lower() in TARGET_HETZNER_TYPES
    }

    found: dict[str, list[str]] = {}
    for dc in dc_data.get("datacenters", []):
        loc = str(dc.get("location", {}).get("name", "")).lower()
        if loc not in TARGET_HETZNER_LOCS:
            continue
        for st_id in dc.get("server_types", {}).get("available", []):
            name = id_to_name.get(int(st_id))
            if name:
                found.setdefault(name.upper(), []).append(loc.upper())

    return [
        f"⚡ <b>Hetzner {k}</b> → {', '.join(sorted(set(v)))}\n   🔗 https://console.hetzner.cloud/"
        for k, v in sorted(found.items())
    ]


def main() -> None:
    alerts = check_ovh_vps_stock() + check_ovh_eco_stock() + check_hetzner_stock()

    if alerts:
        msg = "🚨 <b>صيدة سيرفر أوروبي متاح الآن!</b>\n\n" + "\n\n".join(alerts)
        send_telegram(msg)
        print("[ALERT SENT]", len(alerts))
    elif SEND_TEST_MESSAGE:
        send_telegram(
            "✅ <b>بوت صيد سيرفرات OVH (النسخة المطوّرة v3) يعمل بنجاح!</b>\n"
            "أراقب لك الآن:\n"
            "• OVH VPS: VPS-3, VPS-4\n"
            "• OVH Eco (SSD/NVMe فقط): KS-B (€9.99), KS-C (€11.99), KS-5 (€17.99), KS-5-B (€21.99), KS-5-A (€26.99), SYS-1 (€29.99)\n"
            "سأراسلك فوراً بالرابط المباشر لحظة توفر أي واحد منها في أوروبا!"
        )
        print("[TEST SENT]")
    else:
        print(f"[{time.strftime('%H:%M:%S')}] لا يوجد توفر SSD/NVMe أوروبي حالياً.")


if __name__ == "__main__":
    main()
