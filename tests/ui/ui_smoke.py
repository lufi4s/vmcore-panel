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
        pg.get_by_label("Email").fill(email)
        pg.get_by_label("Password").fill(pw)
        pg.get_by_role("button", name="Sign in").click()
        pg.get_by_role("heading", level=1).wait_for()

    def heading(pg, text):
        pg.get_by_role("heading", level=1, name=text).wait_for()

    def delete_row(pg, text):
        row = pg.get_by_role("row", name=text)
        row.get_by_role("button", name="More options").click()
        pg.get_by_role("menuitem", name="Delete").click()
        pg.get_by_role("alertdialog").get_by_role("button", name="Delete").click()
        row.wait_for(state="detached")

    login(page, CRED["Admin"], CRED["Password"])
    for route, title in (("dashboard", "Dashboard"), ("vms", "Virtual machines"), ("users", "Users"), ("plans", "Plans"),
                         ("ippools", "IP pools"), ("images", "OS templates"), ("nodes", "Nodes"), ("email", "Email"),
                         ("audit", "Audit log"), ("account", "Account")):
        page.goto(f"{URL}/#/{route}")
        heading(page, title)
        check(f"admin page: {route}", True)
    page.screenshot(path=f"{SHOTS}/admin-account.png")
    page.goto(f"{URL}/#/plans")
    page.get_by_role("button", name="Create plan").click()
    box = page.get_by_role("dialog")
    for label, value in (("Name", TAG), ("vCPU cores", "1"), ("RAM (MB)", "1024"), ("Disk (GB)", "10")):
        box.get_by_label(label).fill(value)
    box.get_by_role("button", name="Create").click()
    page.get_by_role("cell", name=TAG).wait_for()
    check("create a plan through the form", True)
    page.goto(f"{URL}/#/users")
    page.get_by_role("button", name="Add user").click()
    box = page.get_by_role("dialog")
    box.get_by_label("Email").fill(f"{TAG}@example.invalid")
    box.get_by_label("Password (blank = generate)").fill("UiTest-Passw0rd!")
    box.get_by_role("button", name="Create").click()
    page.get_by_text("User created").wait_for()
    page.get_by_role("button", name="Done").click()
    check("create a customer through the form", True)

    cust = browser.new_context(ignore_https_errors=True, viewport={"width": 1400, "height": 900}).new_page()
    cust.on("pageerror", lambda e: errors.append(str(e)))
    login(cust, f"{TAG}@example.invalid", "UiTest-Passw0rd!")
    cust.get_by_role("button", name="New server").click()
    box = cust.get_by_role("dialog")
    box.get_by_role("combobox", name="Operating system and version").click()
    options = cust.get_by_role("option").all_inner_texts()
    cust.keyboard.press("Escape")
    box.get_by_role("combobox", name="Plan").click()
    plans = cust.get_by_role("option").all_inner_texts()
    cust.keyboard.press("Escape")
    check("customer order form offers OS versions, plans, hostname, password",
          "Debian 13" in options and "AlmaLinux 9" in options and any(TAG in x for x in plans)
          and box.get_by_label("Hostname").count() == 1 and box.get_by_label("Root / Administrator password").count() == 1,
          (options, plans))
    cust.screenshot(path=f"{SHOTS}/customer-order.png")
    check("customer menu has no admin pages", cust.get_by_role("button", name="Compute").count() == 0 and cust.get_by_role("link", name="Nodes").count() == 0)

    page.goto(f"{URL}/#/vms")
    heading(page, "Virtual machines")
    page.wait_for_timeout(3000)
    servers = page.locator("td a")
    if servers.count():
        servers.first.click()
        page.get_by_role("button", name="Open console").wait_for()
        page.screenshot(path=f"{SHOTS}/vm-detail.png", full_page=True)
        check("server page renders", True)
        button = page.get_by_role("button", name="Open console")
        if button.is_enabled():
            with ctx.expect_page() as opened:
                button.click()
            con = opened.value
            con.wait_for_selector("#s:not(:has-text('Connecting'))")  # CSP forbids wait_for_function
            con.wait_for_timeout(8000)
            status = con.inner_text("#s")
            check("noVNC console connects in the browser", status == "Connected" and con.locator("#v canvas").count() == 1, status)
            con.screenshot(path=f"{SHOTS}/console.png")

    page.goto(f"{URL}/#/plans")
    delete_row(page, TAG)
    page.goto(f"{URL}/#/users")
    delete_row(page, TAG)
    check("no JavaScript or CSP errors in the browser console", not errors, errors)
    browser.close()
sys.exit(1 if fails else 0)
