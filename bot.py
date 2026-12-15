
import os
import json
import re
import html
import hashlib
import requests
from playwright.sync_api import sync_playwright

AREU_USER = os.environ["AREU_USER"]
AREU_PASS = os.environ["AREU_PASS"]
TG_TOKEN = os.environ["TG_TOKEN"]
TG_CHAT_ID = os.environ["TG_CHAT_ID"]

BASE_AREU = "https://www.areu.lombardia.it"

LOGIN_URL = (
    BASE_AREU + "/web/home/login"
    "?p_p_id=com_liferay_login_web_portlet_LoginPortlet"
    "&p_p_lifecycle=0"
    "&_com_liferay_login_web_portlet_LoginPortlet_redirect="
    "%2Fit%2Fweb%2Fhome%2Fmass-media-interventi-118"
)

INTERVENTI_URL = (
    BASE_AREU + "/it/web/home/mass-media-interventi-118"
)

API_URL = (
    BASE_AREU
    + "/api/jsonws/giornalistieventijson.giornalistieventijson/"
    + "eventi-oggi/aat/milano/"
)

SEEN_FILE = "seen.json"
ESCLUDI = ["MEDICO ACUTO"]


def load_seen():
    if os.path.exists(SEEN_FILE):
        try:
            with open(SEEN_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, OSError):
            print("ATTENZIONE: seen.json non leggibile.")
    return {}


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen, f, indent=2, ensure_ascii=False)


def send_telegram(message):
    url = (
        "https://api.telegram.org/bot"
        + TG_TOKEN
        + "/sendMessage"
    )

    try:
        r = requests.post(
            url,
            json={
                "chat_id": TG_CHAT_ID,
                "text": message,
                "parse_mode": "HTML"
            },
            timeout=20
        )

        if not r.ok:
            print("Errore Telegram:", r.status_code, r.text)

    except requests.RequestException as e:
        print("Errore connessione Telegram:", e)


def pulisci_html(value):
    value = str(value or "")
    value = re.sub(r"<br\s*/?>", "\n", value, flags=re.I)
    value = re.sub(r"<[^>]+>", "", value)
    return html.unescape(value).strip()


def get_maps_link(ev):
    point = str(ev.get("point") or "").strip()

    coordinate = re.fullmatch(
        r"\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*",
        point
    )

    if not coordinate:
        return ""

    latitudine = float(coordinate.group(1))
    longitudine = float(coordinate.group(2))

    if not (-90 <= latitudine <= 90):
        return ""

    if not (-180 <= longitudine <= 180):
        return ""

    return (
        "https://www.google.com/maps?q="
        f"{latitudine},{longitudine}"
    )


def codice_valido(value):
    value = str(value or "").strip().upper()
    return value if value in ("R", "G", "V") else ""


def get_event_id(ev):
    identificativo = str(ev.get("sc_id_soccorso") or "").strip()

    if identificativo:
        return identificativo

    base = "|".join([
        str(ev.get("soccorso_data", "")),
        str(ev.get("soccorso_ora", "")),
        str(ev.get("sc_ds_comune", "")),
        str(ev.get("evento", ""))
    ])

    return hashlib.md5(base.encode("utf-8")).hexdigest()


def get_esiti(ev):
    risultati = []

    for campo in (
        "esito_missione",
        "luogo_destinazione",
        "ora_ospedale"
    ):
        valore = str(ev.get(campo) or "").strip()

        if valore:
            risultati.append(
                f"• {campo.replace('_', ' ').title()}: {valore}"
            )

    return "\n".join(risultati)


def aggiungi_posizione(messaggio, ev):
    maps_link = get_maps_link(ev)

    if maps_link:
        messaggio += (
            "\n\n📍 <b>POSIZIONE INTERVENTO</b>\n"
            f'<a href="{maps_link}">Apri su Google Maps</a>'
        )
    else:
        print(
            "Coordinate GPS non disponibili per intervento:",
            get_event_id(ev)
        )

    return messaggio


def leggi_interventi(page):
    risultato = page.evaluate("""
        async () => {
            const token = window.Liferay?.authToken;

            if (!token) {
                throw new Error(
                    "Token Liferay non trovato nella pagina."
                );
            }

            const url = new URL(
                "/api/jsonws/giornalistieventijson.giornalistieventijson/eventi-oggi/aat/milano/",
                window.location.origin
            );

            url.searchParams.set("p_auth", token);

            const response = await fetch(url.toString(), {
                method: "GET",
                credentials: "same-origin",
                headers: {
                    "Accept": "application/json",
                    "X-Requested-With": "XMLHttpRequest"
                }
            });

            const body = await response.text();

            return {
                status: response.status,
                body: body
            };
        }
    """)

    if risultato["status"] != 200:
        raise RuntimeError(
            "API AREU: risposta HTTP "
            + str(risultato["status"])
        )

    try:
        dati = json.loads(risultato["body"])
    except json.JSONDecodeError:
        raise RuntimeError("La risposta AREU non è JSON valido.")

    if (
        not isinstance(dati, dict)
        or not isinstance(dati.get("entry"), list)
    ):
        raise RuntimeError(
            "Risposta API inattesa: manca l'elenco entry."
        )

    return dati["entry"]


def main():
    seen = load_seen()
    alerts = []
    alerts_deceduto = []
    alerts_mangiagalli = []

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

        try:
            # 1. Login AREU
            page.goto(
                LOGIN_URL,
                wait_until="domcontentloaded",
                timeout=60000
            )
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

            user_input = page.locator(
                'input[type="text"]:visible, '
                'input[type="email"]:visible'
            ).first

            pass_input = page.locator(
                'input[type="password"]:visible'
            ).first

            user_input.fill(AREU_USER)
            pass_input.fill(AREU_PASS)

            accedi_btn = page.locator(
                'button:has-text("Accedi"):visible'
            ).first

            if accedi_btn.count() > 0:
                accedi_btn.click()
            else:
                pass_input.press("Enter")

            page.wait_for_timeout(5000)

            # 2. Pagina interventi
            if "mass-media-interventi-118" not in page.url:
                page.goto(
                    INTERVENTI_URL,
                    wait_until="domcontentloaded",
                    timeout=60000
                )
                page.wait_for_timeout(4000)

            # 3. Selezione Milano
            milano_btn = page.locator(
                '#lista-aat a:has-text("Milano")'
            ).first

            milano_btn.wait_for(
                state="visible",
                timeout=15000
            )

            milano_btn.click()
            page.wait_for_timeout(3000)

            # 4. Lettura diretta API
            eventi = leggi_interventi(page)

            print(
                "Interventi ricevuti dall'API AREU:",
                len(eventi)
            )

            for ev in eventi:
                motivo = str(
                    ev.get("sc_ds_motivo") or ""
                ).upper()

                if any(parola in motivo for parola in ESCLUDI):
                    continue

                codice_iniziale = codice_valido(
                    ev.get("mi_id_codice_e")
                )

                codice_successivo = codice_valido(
                    ev.get("mi_id_codice_t")
                )

                if not codice_successivo:
                    codice_successivo = codice_iniziale

                event_id = get_event_id(ev)

                testo_aggressione = " ".join([
                    str(ev.get("evento") or ""),
                    str(ev.get("sc_ds_det_mot") or ""),
                    str(ev.get("sc_ds_motivo") or "")
                ])

                destinazione = str(
                    ev.get("luogo_destinazione") or ""
                )

                # Riconoscimento sesso femminile nel testo evento.
                # Formato previsto: F seguito dall'età, es. F 37.
                testo_evento_pulito = pulisci_html(
                    testo_aggressione
                )

                sesso_femminile = bool(
                    re.search(
                        r"\bF\s*\d{1,3}\b",
                        testo_evento_pulito,
                        flags=re.IGNORECASE
                    )
                )

                # Il nuovo alert riguarda esclusivamente il giallo.
                codice_giallo = (
                    codice_iniziale == "G"
                    or codice_successivo == "G"
                )

                # Diagnostica del riconoscimento Mangiagalli F.
                if (
                    "AGGRESSIONE" in testo_aggressione.upper()
                    and "MANGIAGALLI" in destinazione.upper()
                    and codice_giallo
                    and sesso_femminile
                ):
                    print(
                        "DEBUG ALERT MANGIAGALLI F:",
                        "ID AREU =", ev.get("sc_id_soccorso"),
                        "| DESTINAZIONE =", destinazione,
                        "| CODICE INIZIALE =", codice_iniziale,
                        "| CODICE SUCCESSIVO =", codice_successivo,
                        "| SESSO FEMMINILE =", sesso_femminile
                    )

                record = seen.get(
                    event_id,
                    {"stato": None, "esito_hash": ""}
                )

                stato_precedente = record.get("stato")

                # 5. Alert autonomo:
                # aggressione femminile, codice giallo, Mangiagalli.
                if (
                    "AGGRESSIONE" in testo_aggressione.upper()
                    and "MANGIAGALLI" in destinazione.upper()
                    and codice_giallo
                    and sesso_femminile
                    and not record.get(
                        "mangiagalli_f_notificato",
                        False
                    )
                ):
                    messaggio_mangiagalli = (
                        "⚠️ <b>AGGRESSIONE FEMMINILE | MANGIAGALLI</b>\n\n"
                        f"{pulisci_html(ev.get('evento') or '')}"
                    )

                    messaggio_mangiagalli = aggiungi_posizione(
                        messaggio_mangiagalli,
                        ev
                    )

                    alerts_mangiagalli.append(
                        messaggio_mangiagalli
                    )

                    record["mangiagalli_f_notificato"] = True
                    seen[event_id] = record

                # 6. Identificazione del codice rosso
                is_rosso = (
                    codice_successivo == "R"
                    or codice_iniziale == "R"
                )

                passaggio_giallo_rosso = (
                    codice_iniziale == "G"
                    and codice_successivo == "R"
                )

                is_giallo = (
                    codice_iniziale == "G"
                    or codice_successivo == "G"
                )

                esito_testo = get_esiti(ev)

                esito_hash = (
                    hashlib.md5(
                        esito_testo.encode("utf-8")
                    ).hexdigest()
                    if esito_testo else ""
                )

                summary = pulisci_html(
                    ev.get("evento", "")
                )

                if not summary:
                    summary = (
                        str(ev.get("sc_ds_comune") or "")
                        + " - "
                        + str(ev.get("sc_ds_motivo") or "")
                    )

                # 7. Alert DECEDUTO indipendente dal codice colore
                testo_deceduto = " ".join([
                    str(ev.get("evento") or ""),
                    str(ev.get("sc_ds_det_mot") or ""),
                    str(ev.get("sc_ds_motivo") or ""),
                    str(ev.get("esito_missione") or "")
                ])

                if re.search(
                    r"\bDECEDUTO\b",
                    testo_deceduto,
                    flags=re.IGNORECASE
                ):
                    if not record.get(
                        "deceduto_notificato",
                        False
                    ):
                        messaggio_deceduto = (
                            "🚨 <b>DECEDUTO | AREU MILANO</b>\n\n"
                            f"{summary}"
                        )

                        if esito_testo:
                            messaggio_deceduto += (
                                "\n\n🚑 <b>Esito:</b>\n"
                                f"{esito_testo}"
                            )

                        messaggio_deceduto = aggiungi_posizione(
                            messaggio_deceduto,
                            ev
                        )

                        alerts_deceduto.append(
                            messaggio_deceduto
                        )

                        record["deceduto_notificato"] = True
                        seen[event_id] = record

                # 8. Memorizza i gialli senza inviare notifiche
                if not is_rosso:
                    if is_giallo and stato_precedente is None:
                        record["stato"] = "GIALLO"
                        record["esito_hash"] = esito_hash
                        seen[event_id] = record
                    continue

                # 9. Una sola notifica per missione rossa
                if stato_precedente != "ROSSO":
                    if (
                        passaggio_giallo_rosso
                        or stato_precedente == "GIALLO"
                    ):
                        titolo = "⚠️ <b>GIALLO ➔ ROSSO</b>"
                    else:
                        titolo = "🚨 <b>CODICE ROSSO</b>"

                    messaggio = (
                        f"{titolo} | AREU MILANO\n\n"
                        f"{summary}"
                    )

                    if esito_testo:
                        messaggio += (
                            "\n\n🚑 <b>Esito:</b>\n"
                            f"{esito_testo}"
                        )

                    messaggio = aggiungi_posizione(
                        messaggio,
                        ev
                    )

                    alerts.append(messaggio)

                    record["stato"] = "ROSSO"
                    record["esito_hash"] = esito_hash
                    seen[event_id] = record

                # Nessun messaggio per aggiornamenti di esito,
                # destinazione o chiusura della missione.

            save_seen(seen)

        finally:
            # 10. LOGOUT ESPLICITO DA AREU
            try:
                if not page.is_closed():
                    print("Esecuzione logout AREU...")

                    page.goto(
                        BASE_AREU + "/c/portal/logout",
                        wait_until="domcontentloaded",
                        timeout=15000
                    )

                    page.wait_for_timeout(1000)

                    print("Richiesta logout AREU completata.")

            except Exception as e:
                print("ATTENZIONE: logout AREU non confermato:", e)

            finally:
                # Chiusura del contesto e del browser
                try:
                    context.close()
                    print("Contesto Playwright chiuso.")
                except Exception as e:
                    print("Errore chiusura contesto:", e)

                try:
                    browser.close()
                    print("Browser Chromium chiuso.")
                except Exception as e:
                    print("Errore chiusura browser:", e)

    # Invio degli alert
    for alert in reversed(alerts_mangiagalli):
        send_telegram(alert)

    for alert in reversed(alerts_deceduto):
        send_telegram(alert)

    for alert in reversed(alerts):
        send_telegram(alert)

    print(
        "Alert Mangiagalli F da inviare:",
        len(alerts_mangiagalli)
    )

    print(
        "Alert DECEDUTO da inviare:",
        len(alerts_deceduto)
    )

    print(
        "Notifiche da inviare:",
        len(alerts)
    )

    print("Controllo completato.")


if __name__ == "__main__":
    main()
