"""Capture the screenshots, screen recordings and diagrams used in the project report.

    .venv\\Scripts\\python report\\capture.py

Starts its own dashboard on port 8765 over a clean folder (report/_data), seeds it with demo
recordings, then drives the installed Microsoft Edge with Playwright:
    report/media/screens/*.png     every page and section
    report/media/videos/*.webm     short screen recordings of the main flows
    report/media/diagrams/*.png    architecture, DFD, use case, class, sequence, activity, data
    report/media/data.json         numbers for the report (benchmark table, sample report, …)
"""

from __future__ import annotations

import json
import shutil
import sys
import threading
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from examples import busy_client, lab, shop_app, ticket_app  # noqa: E402
from ghostbug import Recorder  # noqa: E402
from ghostbug.dashboard.server import TargetApp, create_dashboard_app  # noqa: E402

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
DATA = ROOT / "report" / "_data"
MEDIA = ROOT / "report" / "media"
SCREENS, VIDEOS, DIAGRAMS = MEDIA / "screens", MEDIA / "videos", MEDIA / "diagrams"
VIEW = {"width": 1440, "height": 900}
PRESET = {p["id"]: p for p in lab.PRESETS}
info: dict = {}


def log(msg: str) -> None:
    print(f"[capture] {msg}", flush=True)


# ---------------------------------------------------------------- data and server
def seed() -> None:
    shutil.rmtree(DATA, ignore_errors=True)
    DATA.mkdir(parents=True)
    # 1. the classic demo: busy traffic with the coupon race, as run-demo.bat records it
    for _ in range(3):
        shop_app.carts.clear()
        shop_app.INVENTORY_LATENCY = 0.3
        with Recorder(DATA / "shop.jsonl") as rec:
            status = busy_client.drive(TestClient(shop_app.create_app(rec), raise_server_exceptions=False))
        if status == 500:
            break
    shop_app.carts.clear()
    shop_app.INVENTORY_LATENCY = 0.0
    # 2. Bug Lab runs: both races, a healthy session, the quantity bug, the receipt bug
    for pid in ("seat-race", "receipt-cancelled", "coupon-race", "healthy", "qty-removed"):
        p = PRESET[pid]
        lab.run_scenario(lab.Scenario(app=p["app"], name=p["name"], steps=p["steps"], noise=p["noise"], seed=p["seed"],
                                      slow_inventory=p["slow_inventory"]), DATA)
    log("seeded recordings")


def serve() -> uvicorn.Server:
    app = create_dashboard_app(
        DATA, app_factory=shop_app.replay_app, reset=shop_app.carts.clear,
        app_target="examples.shop_app:replay_app", reset_target="examples.shop_app:carts.clear",
        routers=[lab.router], cache_salt=lab.cache_salt,
        extra_apps=[TargetApp(ticket_app.replay_app, target="examples.ticket_app:replay_app", pattern="tickets*.jsonl")],
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            return server
        time.sleep(0.1)
    raise SystemExit("dashboard did not start")


# ---------------------------------------------------------------- helpers
def shot(page, name: str, *, full: bool = False, el: str | None = None, clip: dict | None = None) -> None:
    path = SCREENS / f"{name}.png"
    if clip or not (el or full):
        page.screenshot(path=path, clip=clip)
    else:
        # the sticky nav and the fixed scan bar would otherwise be stamped over the content
        style = page.add_style_tag(content=".nav{position:relative!important}.scan,.subnav{display:none!important}")
        page.wait_for_timeout(150)
        if el:
            page.locator(el).first.scroll_into_view_if_needed()
            page.wait_for_timeout(300)
            page.locator(el).first.screenshot(path=path)
        else:
            page.screenshot(path=path, full_page=True)
        style.evaluate("s => s.remove()")
    log(f"screen {name}")


def go(page, path: str, wait: str | None = None) -> None:
    page.goto(BASE + path)
    page.wait_for_load_state("networkidle")
    if wait:
        page.wait_for_selector(wait, timeout=30000)
    page.wait_for_timeout(600)


def slow_scroll(page, to: int, step: int = 120, pause: int = 60) -> None:
    """Scroll with the mouse wheel, a step at a time, so recordings show the motion."""
    max_y = page.evaluate("document.documentElement.scrollHeight - innerHeight")
    to = max(0, min(to, max_y))
    y = page.evaluate("scrollY")
    delta = step if to > y else -step
    for _ in range(int(abs(to - y) // step)):
        page.mouse.wheel(0, delta)
        page.wait_for_timeout(pause)
    page.wait_for_timeout(400)


# ---------------------------------------------------------------- screenshots
def screenshots(browser) -> None:
    ctx = browser.new_context(viewport=VIEW, reduced_motion="reduce", accept_downloads=True)
    page = ctx.new_page()

    # Home
    go(page, "/", ".home-hero")
    shot(page, "01-home-hero")
    shot(page, "02-home-full", full=True)
    page.locator(".pipe-node").nth(4).click()
    shot(page, "03-home-pipeline", el="#pipeline")
    shot(page, "04-home-pages", el="#pages")

    # Sessions, with an upload through the drop zone
    go(page, "/sessions", ".session-card")
    shot(page, "05-sessions", full=True)
    upload = DATA.parent / "uploaded-demo.jsonl"
    shutil.copy(DATA / "shop.jsonl", upload)
    with page.expect_file_chooser() as fc:
        page.locator(".dropzone").first.click()
    fc.value.set_files(str(upload))
    page.wait_for_selector(".notice-ok")
    page.wait_for_timeout(500)
    shot(page, "06-sessions-upload", clip={"x": 0, "y": 0, "width": 1440, "height": 900})
    upload.unlink()

    # Investigate: the race recorded in the Bug Lab (lab.jsonl session 1)
    go(page, "/sessions/lab.jsonl/0", ".hero")
    shot(page, "07-investigate-hero")
    shot(page, "08-investigate-crash", el="#crash")
    page.locator(".settings summary").click()
    shot(page, "09-investigate-settings", el=".progress-card")
    page.locator(".progress-card .btn-primary").click()
    page.wait_for_selector(".saved-note", timeout=120000)
    page.wait_for_timeout(4500)
    shot(page, "10-investigation-done", el="#investigation")
    shot(page, "11-answer", el="#answer")
    shot(page, "12-timeline", el="#requests")
    page.locator(".tl-row.is-failed").first.click()
    page.wait_for_selector(".drawer")
    page.wait_for_timeout(400)
    shot(page, "13-request-drawer")
    page.keyboard.press("Escape")
    with page.expect_download() as dl:
        page.locator(".report-card .btn-primary").click()
    report_file = MEDIA / "sample-report.html"
    dl.value.save_as(report_file)
    info["regression_test"] = page.locator("#answer pre.code").first.inner_text()
    page.goto(report_file.as_uri())
    page.wait_for_timeout(400)
    shot(page, "14-downloaded-report", full=True)

    # Sessions again: the investigated badge
    go(page, "/sessions", ".investigated")
    shot(page, "15-sessions-investigated", el=".file-group")

    # Bug Lab: editor, then a run
    go(page, "/lab", ".step-row")
    shot(page, "16-lab", full=True)
    page.get_by_role("button", name="Change quantity of a removed item").click()
    page.wait_for_timeout(300)
    page.get_by_role("button", name="▶ Run and record").click()
    page.wait_for_selector(".result-card", timeout=60000)
    page.wait_for_timeout(600)
    shot(page, "17-lab-result", full=True)
    # bug switch off → the same scenario no longer crashes
    page.locator(".bug-card").nth(1).locator(".switch").click()
    page.wait_for_timeout(300)
    page.get_by_role("button", name="▶ Run and record").click()
    page.wait_for_selector(".result-card.is-ok", timeout=60000)
    shot(page, "18-lab-bug-off", el=".lab-side")
    shot(page, "19-lab-result-ok", el=".result-card")
    page.locator(".bug-card").nth(1).locator(".switch").click()
    page.wait_for_timeout(300)

    # The second app: the cinema in the Bug Lab, and its race investigated
    go(page, "/lab?app=tickets", ".step-row")
    shot(page, "41-lab-tickets", full=True)
    go(page, "/sessions/tickets-lab.jsonl/0", ".hero")
    page.locator(".progress-card .btn-primary").click()
    page.wait_for_selector(".saved-note", timeout=120000)
    page.wait_for_timeout(4500)
    shot(page, "42-tickets-crash", el="#crash")
    shot(page, "43-tickets-answer", el="#answer")

    # Docs
    go(page, "/docs", ".docs")
    shot(page, "20-docs", full=True)
    shot(page, "21-docs-architecture", el="#architecture")
    shot(page, "22-docs-algorithm", el="#algorithm")

    # 404 and API docs
    go(page, "/no-such-page")
    shot(page, "23-not-found")
    try:
        page.goto(BASE + "/api/docs")
        page.wait_for_selector(".swagger-ui .opblock", timeout=15000)
        page.wait_for_timeout(800)
        shot(page, "24-api-docs", full=True)
    except Exception:
        log("api docs need internet for Swagger UI; skipped")
    ctx.close()


def scan_bar(browser) -> None:
    ctx = browser.new_context(viewport=VIEW)
    page = ctx.new_page()
    go(page, "/", ".home-hero")
    max_y = page.evaluate("document.documentElement.scrollHeight - innerHeight")
    for name, frac in (("25-scanbar-start", 0), ("26-scanbar-middle", 0.5), ("27-scanbar-near", 0.9), ("28-scanbar-end", 1)):
        page.evaluate(f"window.scrollTo({{top: {max_y * frac - 60}, behavior: 'instant'}})")
        page.wait_for_timeout(150)
        page.evaluate(f"window.scrollTo({{top: {max_y * frac}, behavior: 'instant'}})")
        page.wait_for_timeout(900)
        shot(page, name, clip={"x": 0, "y": 780, "width": 1440, "height": 120})
    ctx.close()


def live_and_benchmark(browser) -> None:
    ctx = browser.new_context(viewport=VIEW, reduced_motion="reduce")
    page = ctx.new_page()
    go(page, "/live", ".live-source")
    shot(page, "29-live-waiting")
    page.locator(".live-demo select").select_option("coupon-race")
    page.locator(".live-demo .btn-primary").click()
    page.wait_for_selector(".live-row", timeout=20000)
    page.wait_for_timeout(4000)
    shot(page, "30-live-streaming", full=True)
    page.wait_for_selector(".live-alert", timeout=60000)
    page.wait_for_timeout(1500)
    shot(page, "31-live-crash-alert", full=True)
    page.wait_for_function("!document.querySelector('.live-demo .spinner')", timeout=60000)

    go(page, "/benchmark", ".bench-controls")
    shot(page, "32-benchmark-ready")
    page.get_by_role("button", name="▶ Run benchmark").click()
    page.wait_for_selector(".bench-table tr.is-busy", timeout=20000)
    page.wait_for_timeout(2500)
    shot(page, "33-benchmark-running", clip={"x": 0, "y": 0, "width": 1440, "height": 900})
    page.wait_for_function(
        "document.querySelectorAll('.bench-table tbody tr').length > 0 && "
        "!document.querySelector('.bench-table tr.is-busy') && "
        "[...document.querySelectorAll('.bench-table tbody tr td:last-child')].every(td => /Pass|Fail|Error/.test(td.innerText))",
        timeout=300000,
    )
    page.wait_for_timeout(1200)
    shot(page, "34-benchmark-done", full=True)
    shot(page, "35-benchmark-chart", el=".bench-chart-card")
    head = page.locator(".bench-table thead th").all_inner_texts()
    rows = [r.locator("td").all_inner_texts() for r in page.locator(".bench-table tbody tr").all()]
    tiles = page.locator(".bench-stats .stat").all_inner_texts()
    info["benchmark"] = {"head": head, "rows": [[c.replace("\n", " ") for c in r] for r in rows], "tiles": [t.replace("\n", " ") for t in tiles]}
    ctx.close()


# ---------------------------------------------------------------- videos
def video(browser, name: str, script) -> None:
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, record_video_dir=str(VIDEOS / "_tmp"),
                              record_video_size={"width": 1280, "height": 800})
    page = ctx.new_page()
    try:
        script(page)
    finally:
        path = page.video.path()
        ctx.close()
        target = VIDEOS / f"{name}.webm"
        target.unlink(missing_ok=True)
        Path(path).rename(target)
        log(f"video {name}")


def v_tour(page) -> None:
    go(page, "/", ".home-hero")
    page.wait_for_timeout(2500)
    slow_scroll(page, 2600, step=100, pause=90)
    for i in (1, 3, 5):
        page.locator(".pipe-node").nth(i).click()
        page.wait_for_timeout(1300)
    slow_scroll(page, 99999, step=140, pause=70)
    page.wait_for_timeout(1200)
    for label in ("Sessions", "Bug Lab", "Live", "Benchmark", "Docs"):
        page.locator(".nav-links a", has_text=label).click()
        page.wait_for_timeout(2200)
        page.mouse.wheel(0, 700)
        page.wait_for_timeout(1200)


def v_lab_to_answer(page) -> None:
    go(page, "/lab", ".step-row")
    page.wait_for_timeout(1500)
    page.get_by_role("button", name="The ghost: remove races a coupon").click()
    page.wait_for_timeout(1500)
    page.get_by_role("button", name="＋ Add step").click()
    page.wait_for_timeout(800)
    page.locator(".step-row").last.locator("select").first.select_option("checkout")
    page.wait_for_timeout(800)
    page.get_by_role("button", name="▶ Run and record").click()
    page.wait_for_selector(".result-card", timeout=60000)
    page.wait_for_timeout(1500)
    page.get_by_role("link", name="▶ Investigate this crash").click()
    page.wait_for_selector(".saved-note", timeout=120000)
    page.wait_for_timeout(4500)
    slow_scroll(page, page.evaluate("document.getElementById('answer').offsetTop"), step=120, pause=60)
    page.wait_for_timeout(3000)


def v_tickets(page) -> None:
    go(page, "/lab", ".step-row")
    page.wait_for_timeout(1200)
    page.locator(".app-row button", has_text="Cinema").click()
    page.wait_for_timeout(2500)
    page.get_by_role("button", name="▶ Run and record").click()
    page.wait_for_selector(".result-card", timeout=60000)
    page.wait_for_timeout(1500)
    page.get_by_role("link", name="▶ Investigate this crash").click()
    page.wait_for_selector(".saved-note", timeout=120000)
    page.wait_for_timeout(4500)
    slow_scroll(page, page.evaluate("document.getElementById('answer').offsetTop"), step=120, pause=60)
    page.wait_for_timeout(3000)


def v_live(page) -> None:
    go(page, "/live", ".live-source")
    page.wait_for_timeout(1200)
    page.locator(".live-demo select").select_option("qty-removed")
    page.locator(".live-demo .btn-primary").click()
    page.wait_for_selector(".live-alert", timeout=60000)
    page.wait_for_timeout(3000)
    page.locator(".live-alert .btn").first.click()
    page.wait_for_selector(".saved-note", timeout=120000)
    page.wait_for_timeout(5000)


def v_benchmark(page) -> None:
    go(page, "/benchmark", ".bench-controls")
    page.wait_for_timeout(1000)
    page.locator(".segmented button", has_text="×0.5").click()
    page.get_by_role("button", name="▶ Run benchmark").click()
    page.wait_for_selector(".bench-chart-card", timeout=60000)
    page.mouse.wheel(0, 500)
    page.wait_for_function(
        "[...document.querySelectorAll('.bench-table tbody tr td:last-child')].every(td => /Pass|Fail|Error/.test(td.innerText))",
        timeout=300000,
    )
    page.wait_for_timeout(3000)


def v_scanbar(page) -> None:
    go(page, "/", ".home-hero")
    page.wait_for_timeout(1500)
    slow_scroll(page, 99999, step=90, pause=60)
    page.wait_for_timeout(2500)
    slow_scroll(page, 1800, step=120, pause=50)
    page.wait_for_timeout(800)
    page.locator(".scan-head").click()
    page.wait_for_timeout(2500)


# ---------------------------------------------------------------- phones and tablets
def videos(pw) -> None:
    """Every recording in a new browser: one that has been open for long sometimes stops answering."""
    for name, script in (("01-tour-of-the-pages", v_tour), ("02-bug-lab-to-answer", v_lab_to_answer), ("03-live-monitor-crash", v_live),
                         ("04-benchmark-run", v_benchmark), ("05-scan-bar", v_scanbar), ("06-second-app-seat-race", v_tickets)):
        browser = pw.chromium.launch(channel="msedge")
        video(browser, name, script)
        browser.close()


def mobile(browser) -> None:
    """The same dashboard on a phone (390 x 844) and a tablet (768 x 1024)."""
    phone = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                is_mobile=True, has_touch=True, reduced_motion="reduce")
    page = phone.new_page()
    go(page, "/", ".home-hero")
    shot(page, "36-phone-home")
    go(page, "/sessions/lab.jsonl/0?analyze=1", ".hero")
    page.wait_for_selector(".saved-note", timeout=120000)
    page.wait_for_timeout(4500)
    page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
    page.wait_for_timeout(300)
    page.locator(".progress-card").scroll_into_view_if_needed()
    page.evaluate("window.scrollBy({top: -110, behavior: 'instant'})")
    page.wait_for_timeout(500)
    shot(page, "37-phone-investigate")
    page.locator(".story-step").nth(2).scroll_into_view_if_needed()
    page.evaluate("window.scrollBy({top: -110, behavior: 'instant'})")
    page.wait_for_timeout(500)
    shot(page, "38-phone-reorder")
    go(page, "/lab", ".step-row")
    page.locator(".lab-editor").scroll_into_view_if_needed()
    page.evaluate("window.scrollBy({top: -110, behavior: 'instant'})")
    page.wait_for_timeout(400)
    shot(page, "39-phone-lab")
    phone.close()
    tablet = browser.new_context(viewport={"width": 768, "height": 1024}, device_scale_factor=2,
                                 is_mobile=True, has_touch=True, reduced_motion="reduce")
    page = tablet.new_page()
    go(page, "/sessions", ".session-card")
    shot(page, "40-tablet-sessions")
    tablet.close()


# ---------------------------------------------------------------- diagrams
def diagrams(browser) -> None:
    ctx = browser.new_context(viewport={"width": 1200, "height": 900}, device_scale_factor=2)
    page = ctx.new_page()
    page.goto((ROOT / "report" / "diagrams.html").as_uri())
    page.wait_for_timeout(800)
    for el in page.locator(".diagram").all():
        name = el.get_attribute("id").removeprefix("d-")
        el.screenshot(path=DIAGRAMS / f"{name}.png")
        log(f"diagram {name}")
    ctx.close()


def main() -> int:
    if "--diagrams" in sys.argv:
        shutil.rmtree(DIAGRAMS, ignore_errors=True)
        DIAGRAMS.mkdir(parents=True)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")
            diagrams(browser)
            browser.close()
        return 0
    if "--mobile" in sys.argv:  # only the phone and tablet screenshots, keeping everything else
        seed()
        server = serve()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge")
                mobile(browser)
                browser.close()
        finally:
            server.should_exit = True
        return 0
    if "--videos" in sys.argv:  # only the screen recordings
        VIDEOS.mkdir(parents=True, exist_ok=True)
        seed()
        server = serve()
        try:
            with sync_playwright() as pw:
                videos(pw)
        finally:
            server.should_exit = True
            shutil.rmtree(VIDEOS / "_tmp", ignore_errors=True)
        return 0
    for d in (SCREENS, VIDEOS, DIAGRAMS):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    seed()
    server = serve()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")
            diagrams(browser)
            screenshots(browser)
            scan_bar(browser)
            live_and_benchmark(browser)
            browser.close()
            browser = pw.chromium.launch(channel="msedge")
            mobile(browser)
            browser.close()
            if "--no-video" not in sys.argv:
                videos(pw)
    finally:
        server.should_exit = True
        shutil.rmtree(VIDEOS / "_tmp", ignore_errors=True)
    (MEDIA / "data.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
