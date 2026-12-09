import os
import re
import json
import hashlib
import requests
from playwright.sync_api import sync_playwright

AREU_USER = os.environ["AREU_USER"]
AREU_PASS = os.environ["AREU_PASS"]
TG_TOKEN = os.environ["TG_TOKEN"]
TG_CHAT_ID = os.environ["TG_CHAT_ID"]

LOGIN_URL = (
    "https://" + "www.areu.lombardia.it" + "/web/home/login"
    "?p_p_id=com_liferay_login_web_portlet_LoginPortlet"
    "&p_p_lifecycle=0"
    "&_com_liferay_login_web_portlet_LoginPortlet_redirect="
    "%2Fit%2Fweb%2Fhome%2Fmass-media-interventi-118"
)
INTERVENTI_URL = "https://" + "www.areu.lombardia.it" + "/it/web/home/mass-media-interventi-118"
SEEN_FILE = "seen.json"

ESCLUDI = ["MEDICO ACUTO"]

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r") as f:
            return json.load(f)
    return {}

def save_seen(seen):
    with open(SEEN_FILE, "w") as f:
        json.dump(seen, f)

def send_telegram(text):
    url = "https://" + "api.telegram.org" + "/bot" + TG_TOKEN + "/sendMessage"
    requests.post(url, json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "HTML"})

def get_colore(html):
    h = html.lower()
    if "rosso" in h or "red" in h or "_r." in h or "-r." in h:
        return "ROSSO"
    if "giallo" in h or "yellow" in h or "_g." in h or "-g." in h:
        return "GIALLO"
    if "verde" in h or "green" in h or "_v." in h or "-v." in h:
        return "VERDE"
    return None

def main():
    seen = load_seen()
    alerts = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()

        # 1. Login
        page.goto(LOGIN_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)
        for btn_text in ["Accetta", "Accetto", "Chiudi", "OK"]:
            btn = page.locator(f"button:has-text('{btn_text}'):visible").first
            if btn.count() > 0:
                btn.click()
                page.wait_for_timeout(1000)

        user_input = page.locator('input[type="text"]:visible, input[type="email"]:visible').first
        pass_input = page.locator('input[type="password"]:visible').first
        user_input.fill(AREU_USER)
        pass_input.fill(AREU_PASS)
        pass_input.press("Enter")
        page.wait_for_timeout(5000)

        # Se non ha reindirizzato in automatico alla pagina interventi, ci va esplicitamente
        if "mass-media-interventi-118" not in page.url:
            page.goto(INTERVENTI_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(4000)

        print("URL attuale dopo login:", page.url)

        # 2. Cerca Milano (case-insensitive)
        milano_el = page.locator("a, button, li, span, td").filter(has_text=re.compile(r"milano", re.I)).locator(":visible").first
        if milano_el.count() == 0:
            print("Testo visibile pagina:", page.locator("body").inner_text()[:1000])
            raise RuntimeError("Voce Milano non trovata nella pagina")

        milano_el.click()
        page.wait_for_timeout(4000)

        # 3. Legge eventi e sottorighe mezzi
        rows = page.locator("tr").all()
        eventi = []
        evento_corrente = None

        for row in rows:
            text = row.inner_text().strip()
            html = row.inner_html()
            if not text:
                continue

            if "SOREU:" in text.upper() or "(MI)" in text.upper():
                if evento_corrente:
                    eventi.append(evento_corrente)
                lines = [l.strip() for l in text.splitlines() if l.strip()]
                evento_corrente = {
                    "summary": "\n".join(lines),
                    "text_upper": text.upper(),
                    "colore": get_colore(html),
                    "mezzi": []
                }
            elif evento_corrente:
                col_mezzo = get_colore(html)
                pulito = " ".join(text.split())
                evento_corrente["mezzi"].append({
                    "testo": pulito,
                    "colore": col_mezzo or ""
                })

        if evento_corrente:
            eventi.append(evento_corrente)

        # 4. Gestione notifiche: partenza rossa, giallo->rosso, chiusura/esito
        for ev in eventi:
            if any(word in ev["text_upper"] for word in ESCLUDI):
                continue

            ha_mezzo_rosso = any(m["colore"] == "ROSSO" for m in ev["mezzi"])
            is_rosso = (ev["colore"] == "ROSSO") or ha_mezzo_rosso
            is_giallo = (ev["colore"] == "GIALLO")

            if not is_rosso and not is_giallo:
                continue

            event_id = hashlib.md5(ev["summary"].encode("utf-8")).hexdigest()
            record = seen.get(event_id, {"stato": None, "esito_hash": ""})

            esiti = [
                f"• [{m['colore']}] {m['testo']}"
                for m in ev["mezzi"]
                if any(k in m["testo"].upper() for k in ["OSPEDALE", "DECEDUT", "RIFIUT", "NON TRASP", "POSTO"])
            ]
            esito_testo = "\n".join(esiti)
            esito_hash = hashlib.md5(esito_testo.encode("utf-8")).hexdigest() if esiti else ""

            if is_giallo and not is_rosso and record["stato"] is None:
                seen[event_id] = {"stato": "GIALLO", "esito_hash": esito_hash}

            elif is_rosso:
                if record["stato"] != "ROSSO":
                    titolo = "⚠️ <b>GIALLO ➔ ROSSO</b>" if record["stato"] == "GIALLO" else "🚨 <b>CODICE ROSSO</b>"
                    msg = f"{titolo} | AREU MILANO\n\n{ev['summary']}"
                    if esito_testo:
                        msg += f"\n\n🏥 <b>Aggiornamento mezzi:</b>\n{esito_testo}"
                    alerts.append(msg)
                    seen[event_id] = {"stato": "ROSSO", "esito_hash": esito_hash}

                elif esito_hash and esito_hash != record.get("esito_hash"):
                    msg = f"🏥 <b>AGGIORNAMENTO ESITO ROSSO</b> | AREU MILANO\n\n{ev['summary']}\n\n<b>Esito mezzi:</b>\n{esito_testo}"
                    alerts.append(msg)
                    seen[event_id]["esito_hash"] = esito_hash

        browser.close()

    for alert in reversed(alerts):
        send_telegram(alert)

    save_seen(seen)

if __name__ == "__main__":
    main()
