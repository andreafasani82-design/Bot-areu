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

BASE_AREU = "https://" + "www.areu.lombardia.it"
LOGIN_URL = (
    BASE_AREU + "/web/home/login"
    "?p_p_id=com_liferay_login_web_portlet_LoginPortlet"
    "&p_p_lifecycle=0"
    "&_com_liferay_login_web_portlet_LoginPortlet_redirect="
    "%2Fit%2Fweb%2Fhome%2Fmass-media-interventi-118"
)
INTERVENTI_URL = BASE_AREU + "/it/web/home/mass-media-interventi-118"
SEEN_FILE = "seen.json"
ESCLUDI = ["MEDICO ACUTO"]

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen, f, indent=2, ensure_ascii=False)

def send_telegram(text):
    url = "https://" + "api.telegram.org/bot" + TG_TOKEN + "/sendMessage"
    r = requests.post(url, json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "HTML"})
    if not r.ok:
        print("Errore Telegram:", r.text)

def get_colore(html):
    h = html.lower()
    if any(k in h for k in ["rosso", "red", "_r.", "-r.", "codice_r", "codicer", "d32f2f", "e53935", "ff0000", "c62828", "dc3545"]):
        return "ROSSO"
    if any(k in h for k in ["giallo", "yellow", "_g.", "-g.", "codice_g", "codiceg", "fbc02d", "fdd835", "ffc107", "ffeb3b"]):
        return "GIALLO"
    if any(k in h for k in ["verde", "green", "_v.", "-v.", "codice_v", "codicev", "388e3c", "43a047", "28a745", "4caf50"]):
        return "VERDE"
    return None

def main():
    seen = load_seen()
    alerts = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1366, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        # 1. Login
        page.goto(LOGIN_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)

        for btn_text in ["Chiudi il banner informativo", "Accetta", "Accetto", "Chiudi"]:
            btn = page.locator(f"button:has-text('{btn_text}'):visible, a:has-text('{btn_text}'):visible").first
            if btn.count() > 0:
                btn.click()
                page.wait_for_timeout(800)

        user_input = page.locator('input[type="text"]:visible, input[type="email"]:visible').first
        pass_input = page.locator('input[type="password"]:visible').first
        user_input.fill(AREU_USER)
        pass_input.fill(AREU_PASS)

        accedi_btn = page.locator('button:has-text("Accedi"):visible').first
        if accedi_btn.count() > 0:
            accedi_btn.click()
        else:
            pass_input.press("Enter")

        page.wait_for_timeout(5000)

        # 2. Vai alla pagina Area Stampa -> Interventi 118 se non ci siamo già
        if "mass-media-interventi-118" not in page.url:
            page.goto(INTERVENTI_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(5000)

        # Se compare la pagina pubblica invece di quella stampa, entra in Area Stampa
        if "solo eventi pubblici" in page.inner_text("body").lower():
            area_stampa = page.locator("a:has-text('Area Stampa'):visible").first
            if area_stampa.count() > 0:
                area_stampa.click()
                page.wait_for_timeout(1500)
                sub_link = page.locator("a:has-text('Interventi'):visible, a:has-text('118'):visible").first
                if sub_link.count() > 0:
                    sub_link.click()
                    page.wait_for_timeout(4000)

        # 3. Cerca e clicca TUTTI i "Milano" (menu laterale e/o select)
        target_frame = None
        for _ in range(5):
            for frame in page.frames:
                try:
                    # Se c'è un menu a tendina <select>
                    for sel in frame.locator("select").all():
                        if "milano" in sel.inner_text().lower():
                            sel.select_option(label=re.compile(r"Milano", re.I))
                            target_frame = frame

                    # Clicca tutti gli elementi con testo esatto "Milano" (così clicca anche il menu laterale Lista AAT)
                    els = frame.get_by_text(re.compile(r"^\s*Milano\s*$", re.I)).all()
                    if len(els) > 0:
                        for el in els:
                            try:
                                el.click(force=True, timeout=1500)
                                page.wait_for_timeout(1000)
                            except Exception:
                                pass
                        target_frame = frame
                        break
                except Exception:
                    continue
            if target_frame:
                break
            page.wait_for_timeout(2000)

        if target_frame is None:
            raise RuntimeError("Elemento 'Milano' non trovato nella pagina")

        page.wait_for_timeout(5000)

        # 4. Legge le righe (prima cerca <tr>, poi fallback su blocchi <div>/<li> se non è una tabella classica)
        rows = target_frame.locator("tr").all()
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
                    "html_debug": html[:350],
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

        print(f"Trovati {len(eventi)} eventi su Milano")
        if len(eventi) == 0:
            # Diagnostica immediata per vedere cosa c'è nel frame dopo il clic su Milano
            body_txt = target_frame.inner_text("body")
            righe_non_vuote = [r.strip() for r in body_txt.splitlines() if r.strip()]
            print("Prime 25 righe visibili nel frame:", righe_non_vuote[:25])
        elif eventi[0]["colore"] is None:
            print("ATTENZIONE - HTML colore non riconosciuto nel primo evento:", eventi[0]["html_debug"])

        # 5. Filtra e prepara i messaggi Telegram
        for ev in eventi:
            if any(word in ev["text_upper"] for word in ESCLUDI):
                continue

            ha_mezzo_rosso = any(m["colore"] == "ROSSO" for m in ev["mezzi"])
            is_rosso = (ev["colore"] == "ROSSO") or ha_mezzo_rosso
            is_giallo = (ev["colore"] == "GIALLO")

            if not is_rosso and not is_giallo:
                continue

            id_base = "\n".join(ev["summary"].splitlines()[:2])
            event_id = hashlib.md5(id_base.encode("utf-8")).hexdigest()
            record = seen.get(event_id, {"stato": None, "esito_hash": ""})

            esiti = [
                f"• [{m['colore'] or '?'}] {m['testo']}"
                for m in ev["mezzi"]
                if any(k in m["testo"].upper() for k in ["OSPEDALE", "DECEDUT", "RIFIUT", "NON TRASP", "POSTO", "INVIAT"])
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
                        msg += f"\n\n🚑 <b>Mezzi / Esito:</b>\n{esito_testo}"
                    alerts.append(msg)
                    seen[event_id] = {"stato": "ROSSO", "esito_hash": esito_hash}

                elif esito_hash and esito_hash != record.get("esito_hash"):
                    msg = f"🏥 <b>AGGIORNAMENTO ROSSO</b> | AREU MILANO\n\n{ev['summary']}\n\n<b>Mezzi / Esito:</b>\n{esito_testo}"
                    alerts.append(msg)
                    seen[event_id]["esito_hash"] = esito_hash

        browser.close()

    for alert in reversed(alerts):
        send_telegram(alert)

    save_seen(seen)

if __name__ == "__main__":
    main()
