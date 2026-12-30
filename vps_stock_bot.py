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

OVH_SUBSIDIARY = os.getenv("OVH_SUBSIDIARY", "IE")  # IE أو FR
OVH_PLANS = ["vps-2027-model3", "vps-2027-model4"]

# الأسماء الجديدة المحدثة في Hetzner + ألمانيا فقط (fsn1, nbg1)
TARGET_HETZNER_TYPES = {"cx23", "cx33", "cx43", "cax11"}
TARGET_HETZNER_LOCS = {"fsn1", "nbg1"}

# فرض IPv4 للسرعة والاستقرار
_orig_getaddrinfo = socket.getaddrinfo
def _ipv4_only_getaddrinfo(*args, **kwargs):
    return [r for r in _orig_getaddrinfo(*args, **kwargs) if r[0] == socket.AF_INET]
socket.getaddrinfo = _ipv4_only_getaddrinfo  # type: ignore[assignment]


def http_get_json(url: str, headers: dict[str, str] | None = None) -> dict:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "VPSStockWatcher/2.1", **(headers or {})},
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8"))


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
    with urllib.request.urlopen(req, timeout=12) as resp:
        resp.read()


def check_ovh_stock() -> list[str]:
    lines: list[str] = []
    for plan_code in OVH_PLANS:
        url = (
            f"https://eu.api.ovh.com/v1/vps/order/rule/datacenter"
            f"?ovhSubsidiary={urllib.parse.quote(OVH_SUBSIDIARY)}"
            f"&planCode={urllib.parse.quote(plan_code)}"
        )
        try:
            data = http_get_json(url)
        except Exception as exc:
            print(f"[OVH ERR] {plan_code}: {exc}")
            continue

        dcs = []
        for dc in data.get("datacenters", []):
            region_code = str(dc.get("code", "")).lower()
            linux_status = str(dc.get("linuxStatus", "")).lower()
            if region_code.startswith("eu-") and linux_status == "available":
                dcs.append(f"{dc.get('datacenter')} ({region_code})")

        if dcs:
            lines.append(f"• <b>OVH {plan_code}</b> → {', '.join(sorted(set(dcs)))}")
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
        f"• <b>Hetzner {k}</b> → {', '.join(sorted(set(v)))}"
        for k, v in sorted(found.items())
    ]


def main() -> None:
    alerts = check_ovh_stock() + check_hetzner_stock()

    if alerts:
        msg = (
            "🚨 <b>مخزون VPS أوروبي متاح الآن!</b>\n\n"
            + "\n".join(alerts)
            + "\n\n🔗 OVH: https://www.ovhcloud.com/en/vps/"
            + "\n🔗 Hetzner: https://console.hetzner.cloud/"
        )
        send_telegram(msg)
        print("[ALERT SENT]", alerts)
    elif SEND_TEST_MESSAGE:
        send_telegram(
            "✅ <b>بوت مراقبة VPS يعمل بنجاح!</b>\n"
            "لا يوجد مخزون أوروبي لـ OVH VPS-3/VPS-4 في هذه اللحظة؛ سأراسلك فور فتحه."
        )
        print("[TEST SENT]")
    else:
        print(f"[{time.strftime('%H:%M:%S')}] لا يوجد توفر جديد حالياً.")


if __name__ == "__main__":
    main()
