
import os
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
    r = requests.post(
        url,
        json={
            "chat_id": TG_CHAT_ID,
            "text": text,
            "parse_mode": "HTML"
        }
    )
    if not r.ok:
        print("Errore Telegram:", r.status_code)


def get_colore(html):
    h = html.lower()

    if any(k in h for k in [
        "rosso", "red", "_r.", "-r.", "codice_r", "codicer",
        "d32f2f", "e53935", "ff0000", "c62828", "dc3545"
    ]):
        return "ROSSO"

    if any(k in h for k in [
        "giallo", "yellow", "_g.", "-g.", "codice_g", "codiceg",
        "fbc02d", "fdd835", "ffc107", "ffeb3b"
    ]):
        return "GIALLO"

    if any(k in h for k in [
        "verde", "green", "_v.", "-v.", "codice_v", "codicev",
        "388e3c", "43a047", "28a745", "4caf50"
    ]):
        return "VERDE"

    return None


def main():
    seen = load_seen()
    alerts = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        context = browser.new_context(
            viewport={"width": 1366, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/123.0.0.0 Safari/537.36"
            )
        )

        page = context.new_page()

        # 1. Login
        page.goto(LOGIN_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)

        for btn_text in [
            "Chiudi il banner informativo",
            "Accetta",
            "Accetto",
            "Chiudi"
        ]:
            btn = page.locator(
                f"button:has-text('{btn_text}'):visible, "
                f"a:has-text('{btn_text}'):visible"
            ).first

            if btn.count() > 0:
                btn.click()
                page.wait_for_timeout(500)

        page.locator(
            'input[type="text"]:visible, input[type="email"]:visible'
        ).first.fill(AREU_USER)

        pass_input = page.locator(
            'input[type="password"]:visible'
        ).first

        pass_input.fill(AREU_PASS)

        accedi_btn = page.locator(
            'button:has-text("Accedi"):visible'
        ).first

        if accedi_btn.count() > 0:
            accedi_btn.click()
        else:
            pass_input.press("Enter")

        page.wait_for_timeout(5000)

        # 2. Vai alla pagina Interventi 118
        if "mass-media-interventi-118" not in page.url:
            page.goto(
                INTERVENTI_URL,
                wait_until="domcontentloaded"
            )
            page.wait_for_timeout(5000)

        # 3. Controlla eventuali messaggi AREU
        allarmi = page.locator("#allarmi")

        if allarmi.count() > 0 and allarmi.inner_text().strip():
            print("MESSAGGIO AREU presente prima del clic.")

        # 4. Clicca su Milano
        milano_btn = page.locator(
            '#lista-aat a:has-text("Milano")'
        ).first

        milano_btn.wait_for(state="visible", timeout=10000)
        milano_btn.click()
        page.wait_for_timeout(5000)

        if allarmi.count() > 0 and allarmi.inner_text().strip():
            print("MESSAGGIO AREU presente dopo il clic.")

        # 5. DIAGNOSTICA AREU
        body_text = page.locator("body").inner_text()

        print("DEBUG URL:", page.url)
        print("DEBUG TITOLO:", page.title())
        print("DEBUG LINK AAT:", page.locator("#lista-aat a").count())
        print("DEBUG TABELLE:", page.locator("table:visible").count())
        print("DEBUG RIGHE:", page.locator("tr").count())
        print("DEBUG SOREU:", "SOREU:" in body_text.upper())
        print("DEBUG (MI):", "(MI)" in body_text.upper())

        print("DEBUG STRUTTURA TABELLA:")

        for i, row in enumerate(page.locator("tr").all()[:5]):
            celle = row.locator("td, th").all()

            print(
                "RIGA:", i,
                "CELLE:", len(celle),
                "CLASSI RIGA:", row.get_attribute("class"),
                "CLASSI CELLE:", [
                    c.get_attribute("class") for c in celle
                ]
            )

        # 6. Legge le righe della tabella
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

                lines = [
                    l.strip()
                    for l in text.splitlines()
                    if l.strip()
                ]

                evento_corrente = {
                    "summary": "\n".join(lines),
                    "text_upper": text.upper(),
                    "colore": get_colore(html),
                    "html_debug": html[:400],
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

        if eventi and eventi[0]["colore"] is None:
            print(
                "ATTENZIONE - HTML colore non riconosciuto "
                "nel primo evento."
            )

        # 7. Filtra e prepara i messaggi Telegram
        for ev in eventi:
            if any(
                word in ev["text_upper"]
                for word in ESCLUDI
            ):
                continue

            ha_mezzo_rosso = any(
                m["colore"] == "ROSSO"
                for m in ev["mezzi"]
            )

            is_rosso = (
                ev["colore"] == "ROSSO"
                or ha_mezzo_rosso
            )

            is_giallo = ev["colore"] == "GIALLO"

            if not is_rosso and not is_giallo:
                continue

            id_base = "\n".join(
                ev["summary"].splitlines()[:2]
            )

            event_id = hashlib.md5(
                id_base.encode("utf-8")
            ).hexdigest()

            record = seen.get(
                event_id,
                {"stato": None, "esito_hash": ""}
            )

            esiti = [
                f"• [{m['colore'] or '?'}] {m['testo']}"
                for m in ev["mezzi"]
                if any(
                    k in m["testo"].upper()
                    for k in [
                        "OSPEDALE",
                        "DECEDUT",
                        "RIFIUT",
                        "NON TRASP",
                        "POSTO",
                        "INVIAT"
                    ]
                )
            ]

            esito_testo = "\n".join(esiti)

            esito_hash = (
                hashlib.md5(
                    esito_testo.encode("utf-8")
                ).hexdigest()
                if esiti else ""
            )

            if (
                is_giallo
                and not is_rosso
                and record["stato"] is None
            ):
                seen[event_id] = {
                    "stato": "GIALLO",
                    "esito_hash": esito_hash
                }

            elif is_rosso:
                if record["stato"] != "ROSSO":
                    titolo = (
                        "⚠️ <b>GIALLO ➔ ROSSO</b>"
                        if record["stato"] == "GIALLO"
                        else "🚨 <b>CODICE ROSSO</b>"
                    )

                    msg = (
                        f"{titolo} | AREU MILANO\n\n"
                        f"{ev['summary']}"
                    )

                    if esito_testo:
                        msg += (
                            "\n\n🚑 <b>Mezzi / Esito:</b>\n"
                            f"{esito_testo}"
                        )

                    alerts.append(msg)

                    seen[event_id] = {
                        "stato": "ROSSO",
                        "esito_hash": esito_hash
                    }

                elif (
                    esito_hash
                    and esito_hash != record.get("esito_hash")
                ):
                    msg = (
                        "🏥 <b>AGGIORNAMENTO ROSSO</b> "
                        "| AREU MILANO\n\n"
                        f"{ev['summary']}\n\n"
                        "<b>Mezzi / Esito:</b>\n"
                        f"{esito_testo}"
                    )

                    alerts.append(msg)
                    seen[event_id]["esito_hash"] = esito_hash

        browser.close()

    for alert in reversed(alerts):
        send_telegram(alert)

    save_seen(seen)


if __name__ == "__main__":
    main()
