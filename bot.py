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

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()

        # 1. Login
        page.goto(LOGIN_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)

        for btn_text in ["Chiudi il banner informativo", "Accetta", "Accetto", "Chiudi"]:
            btn = page.locator(f"button:has-text('{btn_text}'):visible, a:has-text('{btn_text}'):visible").first
            if btn.count() > 0:
                btn.click()
                page.wait_for_timeout(500)

        page.locator('input[type="text"]:visible, input[type="email"]:visible').first.fill(AREU_USER)
        pass_input = page.locator('input[type="password"]:visible').first
        pass_input.fill(AREU_PASS)

        accedi_btn = page.locator('button:has-text("Accedi"):visible').first
        if accedi_btn.count() > 0:
            accedi_btn.click()
        else:
            pass_input.press("Enter")

        page.wait_for_timeout(5000)

        if "mass-media-interventi-118" not in page.url:
            page.goto(INTERVENTI_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(5000)

        # 2. Trova tutti gli elementi visibili con testo "Milano" nel body
        els = page.locator("body").get_by_text(re.compile(r"^\s*Milano\s*$", re.I)).all()
        print(f"Trovati {len(els)} elementi 'Milano' nel body")
        for i, el in enumerate(els):
            outer = el.evaluate("e => e.outerHTML")
            parent_outer = el.evaluate("e => e.parentElement ? e.parentElement.outerHTML : ''")
            print(f"--- Elemento {i} ---")
            print("OUTER:", outer[:250])
            print("PARENT:", parent_outer[:300])
            try:
                el.click(force=True)
                page.wait_for_timeout(4000)
                testo_dopo = [r.strip() for r in page.inner_text("body").splitlines() if r.strip()]
                # Stampa le righe dopo "Varese" (che è l'ultima voce del menu sinistro)
                if "Varese" in testo_dopo:
                    idx_v = testo_dopo.index("Varese")
                    print("Contenuto dopo Varese:", testo_dopo[idx_v+1:idx_v+25])
            except Exception as e:
                print("Errore clic:", e)

        browser.close()

if __name__ == "__main__":
    main()
