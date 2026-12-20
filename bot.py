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

    # Il testo "evento" può cambiare tra le righe dei diversi mezzi.
    # Non lo usiamo nel ripiego: altrimenti le righe dello stesso
    # soccorso potrebbero finire in gruppi separati.
    base = "|".join([
        str(ev.get("soccorso_data", "")),
        str(ev.get("soccorso_ora", "")),
        str(ev.get("sc_ds_comune", "")),
        str(ev.get("sc_ds_motivo", "")),
        str(ev.get("sc_ds_det_mot", ""))
    ])

    return hashlib.md5(base.encode("utf-8")).hexdigest()


# ============================================================
# RAGGRUPPAMENTO DI TUTTI I MEZZI PER SOCCORSO
# ============================================================

def costruisci_mezzi_per_evento(eventi):
    """Raggruppa i mezzi senza scartare veicoli privi di codice mezzo."""
    mezzi_per_evento = {}

    for indice, ev in enumerate(eventi):
        event_id = get_event_id(ev)

        tipo = str(ev.get("mi_ds_tp_mezzo") or "").strip().upper()
        codice_mezzo = str(ev.get("mi_cd_mezzo") or "").strip()
        ente = str(ev.get("mi_ac_ente") or "").strip()

        if not tipo:
            tipo = "ALTRO MEZZO"

        # Se il codice del veicolo esiste, è la chiave più affidabile.
        # Se manca, NON usiamo il solo ente: lo stesso ente può avere
        # più ambulanze nello stesso intervento. In quel caso teniamo
        # ogni riga API separata, per non perdere un mezzo.
        if codice_mezzo:
            chiave = (tipo, "CODICE", codice_mezzo.upper())
        else:
            chiave = (tipo, "RIGA_SENZA_CODICE", str(indice))

        mezzi_per_evento.setdefault(event_id, {})[chiave] = {
            "tipo": tipo,
            "codice": codice_mezzo,
            "ente": ente
        }

    return mezzi_per_evento


def diagnostica_mezzi(eventi, mezzi_per_evento):
    """Stampa dati tecnici essenziali per controllare i mezzi dei casi critici."""
    gia_stampati = set()

    for ev in eventi:
        testo = " ".join([
            str(ev.get("evento") or ""),
            str(ev.get("sc_ds_det_mot") or ""),
            str(ev.get("sc_ds_motivo") or ""),
            str(ev.get("esito_missione") or "")
        ])
        comune = str(ev.get("sc_ds_comune") or "").strip().upper()
        critico = (
            comune == "PIOLTELLO"
            or re.search(r"\bDECEDUTO\b", testo, flags=re.IGNORECASE)
        )

        if not critico:
            continue

        event_id = get_event_id(ev)
        if event_id in gia_stampati:
            continue
        gia_stampati.add(event_id)

        righe_evento = [r for r in eventi if get_event_id(r) == event_id]
        print("=== DIAGNOSTICA MEZZI INTERVENTO ===")
        print("ID SOCCORSO:", event_id)
        print("COMUNE:", comune)
        print("RIGHE API PER QUESTO SOCCORSO:", len(righe_evento))

        for riga in righe_evento:
            print("RIGA MEZZO:", {
                "tipo": riga.get("mi_ds_tp_mezzo"),
                "codice": riga.get("mi_cd_mezzo"),
                "ente": riga.get("mi_ac_ente"),
                "codice_iniziale": riga.get("mi_id_codice_e"),
                "codice_aggiornato": riga.get("mi_id_codice_t"),
                "esito": riga.get("esito_missione"),
                "id_soccorso": riga.get("sc_id_soccorso")
            })

        print("MEZZI RAGGRUPPATI:", json.dumps(
            list(mezzi_per_evento.get(event_id, {}).values()),
            ensure_ascii=False
        ))
        print("=== FINE DIAGNOSTICA ===")


# ============================================================
# INSERIMENTO MEZZI NEL MESSAGGIO TELEGRAM
# ============================================================

def aggiungi_mezzi(messaggio, event_id, mezzi_per_evento):
    mezzi = mezzi_per_evento.get(event_id, {})

    if not mezzi:
        return messaggio

    raggruppati = {}
    for mezzo in mezzi.values():
        raggruppati.setdefault(mezzo["tipo"], []).append(mezzo)

    righe = ["\n\n🚑 <b>MEZZI IMPIEGATI</b>"]

    for tipo in sorted(raggruppati):
        elenco = sorted(
            raggruppati[tipo],
            key=lambda item: (item["codice"] or item["ente"]).upper()
        )

        quantita = len(elenco)

        plurali = {
            "AMBULANZA": "AMBULANZE",
            "AUTOMEDICA": "AUTOMEDICHE",
        }

        nome_tipo = tipo if quantita == 1 else plurali.get(
            tipo,
            tipo
        )

        nome_tipo = html.escape(nome_tipo)

        righe.append(f"\n<b>{quantita} {nome_tipo}</b>")

        for mezzo in elenco:
            identificativo = mezzo["codice"] or mezzo["ente"]

            if identificativo:
                righe.append(f"\n• {html.escape(identificativo)}")
            else:
                righe.append("\n• Identificativo non disponibile")

    return messaggio + "".join(righe)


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
    alerts_finali = []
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

            # Elenco completo dei mezzi per ogni soccorso.
            mezzi_per_evento = costruisci_mezzi_per_evento(eventi)

            # Diagnostica temporanea: aiuta a capire se AREU restituisce
            # una sola riga/mezzo oppure se le righe vengono separate.
            diagnostica_mezzi(eventi, mezzi_per_evento)

            for indice_ev, ev in enumerate(eventi):
                motivo = str(
                    ev.get("sc_ds_motivo") or ""
                ).upper()

                if any(parola in motivo for parola in ESCLUDI):
                    continue

                codice_iniziale = codice_valido(
                    ev.get("mi_id_codice_e")
                )

                # Codice aggiornato restituito dall'API.
                codice_finale = codice_valido(
                    ev.get("mi_id_codice_t")
                )

                codice_successivo = (
                    codice_finale or codice_iniziale
                )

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

                codice_giallo = (
                    codice_iniziale == "G"
                    or codice_successivo == "G"
                )

                record = seen.get(
                    event_id,
                    {"stato": None, "esito_hash": ""}
                )

                stato_precedente = record.get("stato")

                # 5. Alert aggressione femminile Mangiagalli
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

                    messaggio_mangiagalli = aggiungi_mezzi(
                        messaggio_mangiagalli,
                        event_id,
                        mezzi_per_evento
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

                # 6. Identificazione dei codici
                is_rosso = (
                    codice_iniziale == "R"
                    or codice_successivo == "R"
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

                        messaggio_deceduto = aggiungi_mezzi(
                            messaggio_deceduto,
                            event_id,
                            mezzi_per_evento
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

                # ==================================================
                # 8. STATO E NOTIFICHE DEL SINGOLO MEZZO
                # ==================================================

                tipo_mezzo = str(
                    ev.get("mi_ds_tp_mezzo") or "ALTRO MEZZO"
                ).strip().upper()

                codice_mezzo = str(
                    ev.get("mi_cd_mezzo") or ""
                ).strip()

                ente_mezzo = str(
                    ev.get("mi_ac_ente") or ""
                ).strip()

                identificativo_mezzo = (
                    codice_mezzo
                    or ente_mezzo
                    or "IDENTIFICATIVO NON DISPONIBILE"
                )

                if codice_mezzo:
                    chiave_mezzo = (
                        tipo_mezzo + "|CODICE|" + codice_mezzo
                    ).upper()
                else:
                    # Senza codice veicolo, non accorpare mezzi diversi
                    # solo perché appartengono allo stesso ente.
                    chiave_mezzo = (
                        tipo_mezzo + "|RIGA|" + str(indice_ev)
                    ).upper()

                # mi_id_codice_t è il codice aggiornato del mezzo.
                # Se manca, viene utilizzato quello iniziale.
                codice_corrente_mezzo = (
                    codice_finale or codice_iniziale
                )

                # Memoria separata per ogni singolo mezzo.
                stato_mezzi = record.setdefault("stato_mezzi", {})

                stato_precedente_mezzo = stato_mezzi.get(
                    chiave_mezzo
                )

                if codice_corrente_mezzo == "R":

                    # Notifica soltanto quando il mezzo entra in rosso.
                    # Se al controllo successivo è ancora rosso,
                    # non viene inviato un secondo messaggio.
                    if stato_precedente_mezzo != "R":

                        if codice_iniziale == "G":
                            titolo = (
                                "⚠️ <b>MEZZO PASSATO DA GIALLO A ROSSO</b>"
                            )
                        elif codice_iniziale == "V":
                            titolo = (
                                "🚨 <b>MEZZO PASSATO DA VERDE A ROSSO</b>"
                            )
                        else:
                            titolo = (
                                "🚨 <b>MEZZO IN CODICE ROSSO</b>"
                            )

                        messaggio_mezzo = (
                            f"{titolo} | AREU MILANO\n\n"
                            f"{summary}\n\n"
                            "🚑 <b>MEZZO:</b> "
                            f"{html.escape(tipo_mezzo)} - "
                            f"{html.escape(identificativo_mezzo)}"
                        )

                        if esito_testo:
                            messaggio_mezzo += (
                                "\n\n🚑 <b>Esito:</b>\n"
                                f"{esito_testo}"
                            )

                        messaggio_mezzo = aggiungi_posizione(
                            messaggio_mezzo,
                            ev
                        )

                        alerts.append(messaggio_mezzo)

                # Aggiornamento della memoria del singolo veicolo.
                if codice_corrente_mezzo:
                    stato_mezzi[chiave_mezzo] = (
                        codice_corrente_mezzo
                    )

                record["stato_mezzi"] = stato_mezzi

                # ==================================================
                # 9. NOTIFICA FINALE IN CODICE ROSSO
                # ==================================================

                esito_missione = str(
                    ev.get("esito_missione") or ""
                ).strip().upper()

                missione_conclusa = (
                    bool(esito_missione)
                    and esito_missione != "MISSIONE IN CORSO"
                )

                rosso_finale = (
                    codice_finale == "R"
                    and missione_conclusa
                )

                if (
                    rosso_finale
                    and not record.get(
                        "rosso_finale_notificato",
                        False
                    )
                ):
                    messaggio_finale = (
                        "🚨 <b>CODICE ROSSO CONFERMATO ALLA FINE</b>"
                        " | AREU MILANO\n\n"
                        f"{summary}"
                    )

                    if esito_testo:
                        messaggio_finale += (
                            "\n\n🚑 <b>Esito:</b>\n"
                            f"{esito_testo}"
                        )

                    messaggio_finale = aggiungi_mezzi(
                        messaggio_finale,
                        event_id,
                        mezzi_per_evento
                    )

                    messaggio_finale = aggiungi_posizione(
                        messaggio_finale,
                        ev
                    )

                    alerts_finali.append(messaggio_finale)

                    record["rosso_finale_notificato"] = True

                record["esito_hash"] = esito_hash
                seen[event_id] = record

            save_seen(seen)

        finally:
            # LOGOUT AREU AUTOMATICO
            try:
                page.goto(
                    BASE_AREU + "/c/portal/logout",
                    wait_until="domcontentloaded",
                    timeout=15000
                )

                page.wait_for_timeout(1000)

                print("Logout AREU completato.")

            except Exception as e:
                print("Avviso durante logout AREU:", e)

            browser.close()

    # ============================================================
    # INVIO DEGLI ALERT
    # ============================================================

    for alert in reversed(alerts_mangiagalli):
        send_telegram(alert)

    for alert in reversed(alerts_deceduto):
        send_telegram(alert)

    # Prima le notifiche dei singoli mezzi.
    for alert in reversed(alerts):
        send_telegram(alert)

    # Poi le eventuali conferme finali.
    for alert in reversed(alerts_finali):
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
        len(alerts) + len(alerts_finali)
    )

    print("Controllo completato.")


if __name__ == "__main__":
    main()
