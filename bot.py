import os
import re
from playwright.sync_api import sync_playwright

AREU_USER = os.environ["AREU_USER"]
AREU_PASS = os.environ["AREU_PASS"]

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

        print("NUMERO FRAMES:", len(page.frames))
        for idx, f in enumerate(page.frames):
            print(f"FRAME {idx} URL:", f.url)
            els = f.get_by_text(re.compile(r"Milano", re.I)).all()
            print(f"FRAME {idx} match 'Milano':", len(els))
            for i, el in enumerate(els):
                try:
                    print(f"  [{i}] TAG/HTML:", el.evaluate("e => e.outerHTML")[:250])
                    el.click(force=True, timeout=2000)
                    page.wait_for_timeout(3000)
                    righe = [r.strip() for r in f.inner_text("body").splitlines() if r.strip()]
                    if "Varese" in righe:
                        v_i = righe.index("Varese")
                        print(f"  [{i}] DOPO VARESE:", righe[v_i+1:v_i+20])
                except Exception as ex:
                    print(f"  [{i}] ERR:", ex)

        browser.close()

if __name__ == "__main__":
    main()
