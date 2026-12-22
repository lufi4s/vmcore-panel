"""Headless-browser smoke test of a running panel (needs `pip install playwright` + chromium).

    python3 tests/ui/ui_smoke.py https://panel:8443 <admin-login.txt> <screenshot dir>
Creates a throwaway plan and customer and removes them. Opens a console if any server is running.
"""
import re
import secrets
import sys

from playwright.sync_api import sync_playwright

URL, LOGIN, SHOTS = sys.argv[1:4]
with open(LOGIN) as h:
    CRED = dict(re.findall(r"^(Admin|Password): (\S+)", h.read(), re.M))
TAG = "ui" + secrets.token_hex(3)
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(detail)[:300]}"), flush=True)
    fails += not ok


with sync_playwright() as p:
    browser = p.chromium.launch()
    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1400, "height": 900})
    page = ctx.new_page()
    page.set_default_timeout(300000)  # generous: the test host may be emulated
    errors = []
    ctx.on("page", lambda pg: pg.on("console", lambda m: m.type == "error" and errors.append(m.text)))
    page.on("console", lambda m: m.type == "error" and "401" not in m.text and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: d.accept())

    def login(pg, email, pw):
        pg.goto(URL)
        pg.fill("#lf [name=email]", email)
        pg.fill("#lf [name=password]", pw)
        pg.click("#lf button")
        pg.wait_for_selector("#nav h1")

    login(page, CRED["Admin"], CRED["Password"])
    for route, heading in (("dashboard", "Dashboard"), ("vms", "Virtual Machines"), ("users", "Users"), ("plans", "Plans"),
                           ("ippools", "IP Pools & Subnets"), ("images", "OS Template Library"), ("nodes", "Nodes"),
                           ("audit", "Audit Log"), ("account", "Account")):
        page.goto(f"{URL}/#/{route}")
        page.wait_for_selector(f"#main h2:has-text('{heading}')")
        check(f"admin page: {route}", True)
    page.screenshot(path=f"{SHOTS}/admin-account.png")
    page.goto(f"{URL}/#/plans")
    page.click("text=Create plan")
    for k, v in (("name", TAG), ("cores", "1"), ("ram", "1024"), ("disk", "10")):
        page.fill(f"#mbox [name={k}]", v)
    page.click("#mbox button.pri")
    page.wait_for_selector(f"#main td:has-text('{TAG}')")
    check("create a plan through the form", True)
    page.goto(f"{URL}/#/users")
    page.click("text=Add user")
    page.fill("#mbox [name=email]", f"{TAG}@example.invalid")
    page.fill("#mbox [name=password]", "UiTest-Passw0rd!")
    page.click("#mbox button.pri")
    page.wait_for_selector("#mbox :has-text('User created')")
    page.click("#mbox button.pri")
    check("create a customer through the form", True)

    cust = browser.new_context(ignore_https_errors=True, viewport={"width": 1400, "height": 900}).new_page()
    cust.on("pageerror", lambda e: errors.append(str(e)))
    login(cust, f"{TAG}@example.invalid", "UiTest-Passw0rd!")
    cust.click("text=New server")
    cust.wait_for_selector("#mbox [name=image]")
    options = cust.locator("#mbox [name=image] option").all_inner_texts()
    plans = cust.locator("#mbox [name=plan_id] option").all_inner_texts()
    check("customer order form offers OS versions, plans, hostname, password",
          "Debian 13" in options and "AlmaLinux 9" in options and any(TAG in x for x in plans)
          and cust.locator("#mbox [name=name]").count() == 1 and cust.locator("#mbox [name=password]").count() == 1,
          (options, plans))
    cust.screenshot(path=f"{SHOTS}/customer-order.png")
    check("customer menu has no admin pages", "Nodes" not in cust.locator("#nav").inner_text())

    page.goto(f"{URL}/#/vms")
    page.wait_for_selector("#main h2:has-text('Virtual Machines')")
    if page.locator("#main a:has-text('Manage')").count():
        page.locator("#main a:has-text('Manage')").first.click()
        page.wait_for_selector("#main h3:has-text('Power and access')")
        page.screenshot(path=f"{SHOTS}/vm-detail.png", full_page=True)
        check("server page renders", True)
        vid = page.url.rsplit("/", 1)[1]
        if page.locator("button[data-a=con]").is_enabled():
            with ctx.expect_page() as opened:
                page.click("button[data-a=con]")
            con = opened.value
        else:  # console is allowed while booting even though the button row is not enabled yet
            tok = page.evaluate(f"api('/vms/{vid}/console','POST')")
            page.evaluate("t => sessionStorage.setItem('con', JSON.stringify(t))", tok)
            con = page
            con.goto(f"{URL}/console/{vid}")
        con.wait_for_selector("#s:not(:has-text('Connecting'))")  # CSP forbids wait_for_function
        con.wait_for_timeout(8000)
        status = con.inner_text("#s")
        check("noVNC console connects in the browser", status == "Connected" and con.locator("#v canvas").count() == 1, status)
        con.screenshot(path=f"{SHOTS}/console.png")

    page.goto(f"{URL}/#/plans")
    page.wait_for_selector(f"tr:has-text('{TAG}')")
    page.locator(f"tr:has-text('{TAG}') button:has-text('Delete')").click()
    page.goto(f"{URL}/#/users")
    page.wait_for_selector(f"tr:has-text('{TAG}')")
    page.locator(f"tr:has-text('{TAG}') button:has-text('Delete')").click()
    page.wait_for_timeout(3000)
    check("no JavaScript or CSP errors in the browser console", not errors, errors)
    browser.close()
sys.exit(1 if fails else 0)
