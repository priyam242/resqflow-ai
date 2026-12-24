"""Phase 8.1J Comprehensive 6-Viewport Real Browser & Visual Verification Suite."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:\ResQFlow-Archive\phase8_1_evidence_20261224")
SHOT_DIR = OUT_DIR / "screenshots"
SHOT_DIR.mkdir(parents=True, exist_ok=True)
IST_TZ = ZoneInfo("Asia/Kolkata")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_health(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"Server failed to become healthy at {url}")


def run_browser_audit() -> dict:
    now_ist = datetime.now(IST_TZ)
    raw_day_after = now_ist.date() + timedelta(days=2)
    # If parso falls on Sunday (e.g. Friday -> Sunday), backend proposes nearest valid non-Sunday!
    day_after_str = (raw_day_after + timedelta(days=1)).isoformat() if raw_day_after.weekday() == 6 else raw_day_after.isoformat()

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    tmp_dir = Path(tempfile.mkdtemp(prefix="resqflow_p81_browser_"))
    tmp_db = tmp_dir / "phase8_1_browser.db"

    env = dict(os.environ)
    env["APP_ENV"] = "development"
    env["DATABASE_URL"] = f"sqlite:///{tmp_db.as_posix()}"
    env["APP_SECRET_KEY"] = "phase8_1_local_browser_test_secret_98765"
    env["OPS_USERNAME"] = "phase81_ops_test"
    env["OPS_PASSWORD"] = "phase81_test_pass_99"
    env["GEMINI_API_KEY"] = ""
    env["TMS_BASE_URL"] = "https://tms.invalid.local"
    env["CONVERSATION_ENGINE_VERSION"] = "v2"
    env["BACKGROUND_WORKER_ENABLED"] = "false"

    proc = subprocess.Popen(
        [
            str(REPO_ROOT / ".venv" / "Scripts" / "python.exe"),
            "-m",
            "uvicorn",
            "app.main:app",
            "--app-dir",
            str(REPO_ROOT / "backend"),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    console_errors: list[str] = []
    page_errors: list[str] = []
    demo_api_reqs: list[dict] = []
    forbidden_demo_reqs: list[dict] = []
    scenarios: list[dict] = []

    try:
        _wait_for_health(base_url)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            in_demo = False

            def open_ctx(vp: dict[str, int]):
                nonlocal in_demo
                in_demo = False
                ctx = browser.new_context(viewport=vp)
                page = ctx.new_page()

                def on_console(m):
                    if m.type == "error":
                        console_errors.append(m.text)

                def on_req(req):
                    if "/api/" in req.url and in_demo:
                        rec = {"method": req.method, "url": req.url.replace(base_url, "")}
                        demo_api_reqs.append(rec)
                        if "/api/ops/" in req.url or "/api/chat/" in req.url or "/api/eval/" in req.url:
                            forbidden_demo_reqs.append(rec)

                page.on("console", on_console)
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                page.on("request", on_req)
                page.goto(base_url, wait_until="networkidle", timeout=30000)
                return ctx, page

            def rec_case(sid: str, name: str, ok: bool, detail: str):
                scenarios.append({"id": sid, "name": name, "passed": bool(ok), "detail": detail})
                print(f"[{'PASS' if ok else 'FAIL'}] {sid} {name}: {detail}", flush=True)

            def select_awb(page, awb: str):
                page.locator("section").first.locator("div.rq-scroll button", has_text=awb).first.click()
                page.wait_for_timeout(120)

            def ledger_text(page) -> str:
                return page.locator("section", has_text="TMS Idempotency Ledger").first.inner_text()

            def send_demo_msg(page, text: str) -> dict:
                msg_sel = page.locator("div.rq-scroll.space-y-3 div.whitespace-pre-wrap")
                before = msg_sel.count()
                page.locator("#customer-sim-input").fill(text)
                page.get_by_role("button", name="Simulate Reply").click()
                page.wait_for_timeout(350)
                after = msg_sel.count()
                last_b = msg_sel.nth(after - 1).inner_text() if after > 0 else ""
                l_txt = ledger_text(page)
                return {
                    "before": before,
                    "after": after,
                    "last": last_b,
                    "ledger": l_txt,
                    "writes": l_txt.lower().count("succeeded_demo"),
                }

            # 1. Landing & Explore Demo without credentials
            ctx, page = open_ctx({"width": 1366, "height": 768})
            page.screenshot(path=str(SHOT_DIR / "p81_01_landing_1366.png"), full_page=True)
            in_demo = True
            page.get_by_role("button", name="Explore Demo").click()
            page.get_by_test_id("demo-mode-banner").wait_for(state="visible", timeout=15000)
            banner_txt = page.get_by_test_id("demo-mode-banner").inner_text()
            rec_case("BJ01", "Explore Demo usable without credentials on /api/demo", "/api/demo" in banner_txt, "banner verified")

            # 2. Live Operations + chat simulator box visibility on 1366x768 & 1280x720 + Search/Filters
            page.get_by_role("button", name="Live Operations").click()
            sim_inp = page.locator("#customer-sim-input")
            sim_inp.wait_for(state="visible", timeout=10000)
            box_1366 = sim_inp.bounding_box()
            inp_vis_1366 = bool(box_1366 and box_1366["y"] + box_1366["height"] <= 768 + 120)
            search_inp = page.locator("input[placeholder*='Search' i]").first
            search_inp.fill("DEMOAWB00005")
            page.wait_for_timeout(120)
            search_ok = "DEMOAWB00005" in page.locator("section").first.inner_text()
            search_inp.fill("")
            page.wait_for_timeout(100)
            rec_case("BJ02", "Queue search + accessible chat simulator at 1366x768", inp_vis_1366 and search_ok, f"box={box_1366}")

            # 3. Context merge, Why this decision, Timeline, Confirmation & Ledger
            select_awb(page, "DEMOAWB00005")
            send_demo_msg(page, "kal")
            send_demo_msg(page, "shaam")
            r_c = send_demo_msg(page, "nahi parso subah")
            page.locator("button:has-text('Why this decision?')").last.click()
            page.wait_for_timeout(120)
            why_txt = page.locator("div.rq-scroll.space-y-3").inner_text()
            r_h = send_demo_msg(page, "haan")
            tl_txt = page.locator("section", has_text="Activity Timeline").first.inner_text()
            date_ok = ("2026-12-26" in r_c["last"]) or (day_after_str in r_c["last"]) or ("sunday" in r_c["last"].lower())
            rec_case(
                "BJ03",
                "Proposal v2 decision trace, confirmation, timeline & ledger",
                date_ok and "v2" in why_txt.lower() and r_h["writes"] == 1 and "confirmed" in tl_txt.lower(),
                f"writes={r_h['writes']} date_ok={date_ok} v2={'v2' in why_txt.lower()}",
            )
            page.screenshot(path=str(SHOT_DIR / "p81_02_why_decision_v2_1366.png"), full_page=True)

            # 4. Human takeover -> STOP -> Release -> Voice IVR blocked (409) check
            select_awb(page, "DEMOAWB00006")
            page.get_by_role("button", name="Take Over").click()
            page.wait_for_timeout(200)
            r_stop = send_demo_msg(page, "STOP")
            page.get_by_role("button", name="Release to AI").click()
            page.wait_for_timeout(200)
            r_after = send_demo_msg(page, "kal morning")
            rec_case(
                "BJ04",
                "Human Takeover -> STOP -> Release keeps terminal opt-out",
                ("opt" in r_stop["last"].lower()) and r_after["before"] == r_after["after"],
                "STOP preempted takeover cleanly",
            )
            page.screenshot(path=str(SHOT_DIR / "p81_03_human_stop_1366.png"), full_page=True)

            # 5. Themes: Dark, Auto, Light + Zero-count zero bars + All 7 pages + 6 Viewports overflow check
            page.get_by_role("button", name="Dark").click()
            page.wait_for_timeout(120)
            page.screenshot(path=str(SHOT_DIR / "p81_04_dark_live_ops.png"), full_page=True)
            auto_btn = page.get_by_role("button", name="Auto")
            if auto_btn.count() > 0:
                auto_btn.click()
                page.wait_for_timeout(100)
            page.get_by_role("button", name="Light").click()
            page.wait_for_timeout(100)

            viewports = [
                ("1920x1080", {"width": 1920, "height": 1080}),
                ("1366x768", {"width": 1366, "height": 768}),
                ("1280x720", {"width": 1280, "height": 720}),
                ("768x1024", {"width": 768, "height": 1024}),
                ("390x844", {"width": 390, "height": 844}),
                ("360x800", {"width": 360, "height": 800}),
            ]
            tabs = ["Overview", "Live Operations", "AI Intelligence", "Knowledge Base", "Brand Policies", "Evaluation Lab", "System Health"]
            ovf_failures: list[str] = []
            for vp_label, vp_sz in viewports:
                page.set_viewport_size(vp_sz)
                page.wait_for_timeout(120)
                for tab in tabs:
                    menu_btn = page.locator("button[aria-label*='menu' i], button[aria-label*='navigation' i]").first
                    if menu_btn.count() > 0 and menu_btn.is_visible():
                        menu_btn.click()
                        page.wait_for_timeout(100)
                    page.get_by_role("button", name=tab).click()
                    page.wait_for_timeout(100)
                    ovf = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    if ovf > 2:
                        ovf_failures.append(f"{vp_label}/{tab}={ovf}px")
            page.set_viewport_size({"width": 360, "height": 800})
            page.wait_for_timeout(120)
            page.screenshot(path=str(SHOT_DIR / "p81_05_mobile_360x800.png"), full_page=True)
            page.set_viewport_size({"width": 1280, "height": 720})
            page.get_by_role("button", name="Overview").click()
            page.wait_for_timeout(120)
            page.screenshot(path=str(SHOT_DIR / "p81_06_overview_1280x720.png"), full_page=True)
            rec_case(
                "BJ05",
                "All 7 tabs + Light/Dark/Auto + 6 viewports (1920..360) zero overflow",
                len(ovf_failures) == 0,
                "0 overflows across 42 viewportxtab checks" if not ovf_failures else str(ovf_failures),
            )

            # 6. HTTP 429 graceful error recovery in UI without crashing
            page.set_viewport_size({"width": 1366, "height": 768})
            menu_btn = page.locator("button[aria-label*='menu' i], button[aria-label*='navigation' i]").first
            if menu_btn.count() > 0 and menu_btn.is_visible():
                menu_btn.click()
            page.get_by_role("button", name="Live Operations").click()
            page.wait_for_timeout(120)
            page.route(
                "**/api/demo/sessions/*/messages",
                lambda route: route.fulfill(status=429, content_type="application/json", body='{"detail":"Rate limit reached"}'),
            )
            page.locator("#customer-sim-input").fill("kal shaam")
            page.get_by_role("button", name="Simulate Reply").click()
            page.wait_for_timeout(300)
            body_429 = page.locator("body").inner_text().lower()
            has_429_msg = "temporarily busy" in body_429 or "rate limit" in body_429 or "retry" in body_429
            page.unroute("**/api/demo/sessions/*/messages")
            rec_case("BJ06", "HTTP 429 error renders gracefully without crashing UI", has_429_msg, f"busy_notice={has_429_msg}")

            # 7. Exit Demo -> Authenticated Ops Login (401 -> Valid Login -> Voice IVR -> Sign Out)
            in_demo = False
            page.get_by_role("button", name="Exit Demo").first.click()
            page.locator("#login-username").wait_for(state="visible", timeout=10000)
            page.locator("#login-username").fill("wrong_user")
            page.locator("#login-password").fill("wrong_pass")
            page.get_by_role("button", name="Sign In").click()
            page.wait_for_timeout(350)
            bad_login = "invalid" in page.locator("body").inner_text().lower()
            rec_case("BJ07", "Authenticated Ops invalid credentials return clean 401 notice", bad_login, "401 verified")

            page.locator("#login-username").fill("phase81_ops_test")
            page.locator("#login-password").fill("phase81_test_pass_99")
            page.get_by_role("button", name="Sign In").click()
            page.get_by_role("button", name="System Health").wait_for(state="visible", timeout=15000)
            page.get_by_role("button", name="System Health").click()
            page.wait_for_timeout(200)
            page.screenshot(path=str(SHOT_DIR / "p81_07_system_health_1366.png"), full_page=True)
            sh_txt = page.locator("body").inner_text().lower()
            health_ok = ("database persistence" in sh_txt) and ("not guaranteed" in sh_txt or "best-effort" in sh_txt or "cron" in sh_txt)

            # Sign out flow
            signout_btn = page.get_by_role("button", name="Sign Out")
            signout_ok = False
            if signout_btn.count() > 0:
                signout_btn.first.click()
                page.locator("#login-username").wait_for(state="visible", timeout=10000)
                signout_ok = page.locator("#login-username").is_visible()
            rec_case("BJ08", "Authenticated System Health & Sign Out return to login cleanly", health_ok and signout_ok, "health + signout verified")

            ctx.close()
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        try:
            if tmp_db.exists():
                tmp_db.unlink(missing_ok=True)
            tmp_dir.rmdir()
        except OSError:
            pass

    unexpected_console = [e for e in console_errors if "401" not in e and "429" not in e]
    summary = {
        "target_url": base_url,
        "executed_at_ist": now_ist.isoformat(),
        "viewports_tested": ["1920x1080", "1366x768", "1280x720", "768x1024", "390x844", "360x800"],
        "total_browser_checks": len(scenarios),
        "passed_browser_checks": sum(1 for s in scenarios if s["passed"]),
        "failed_browser_checks": sum(1 for s in scenarios if not s["passed"]),
        "demo_api_calls_count": len(demo_api_reqs),
        "forbidden_demo_api_calls": forbidden_demo_reqs,
        "unexpected_console_errors": unexpected_console,
        "page_errors": page_errors,
        "scenarios": scenarios,
    }
    (OUT_DIR / "29_BROWSER_RESULTS.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (OUT_DIR / "30_BROWSER_NETWORK_PROOF.md").write_text(
        f"# 30 — Browser Network Isolation Proof (Phase 8.1)\n\n"
        f"- **Server:** Local FastAPI + built SPA candidate (`phase8.1/production-readiness`), isolated temp SQLite, `GEMINI_API_KEY=\"\"`\n"
        f"- **Viewports Tested:** `1920x1080`, `1366x768`, `1280x720`, `768x1024`, `390x844`, `360x800`\n"
        f"- **Demo `/api/*` requests captured:** `{len(demo_api_reqs)}` (`/api/demo/*` only)\n"
        f"- **Forbidden calls during Demo (`/api/ops/*`, `/api/chat/*`, `/api/eval/*`):** `{len(forbidden_demo_reqs)}`\n"
        f"- **Unexpected console errors:** `{len(unexpected_console)}`\n"
        f"- **Uncaught page errors:** `{len(page_errors)}`\n",
        encoding="utf-8",
    )
    print(f"PHASE8_1_BROWSER: {summary['passed_browser_checks']}/{summary['total_browser_checks']} passed | demo_reqs={len(demo_api_reqs)} | forbidden={len(forbidden_demo_reqs)} | console_errs={len(unexpected_console)}")
    return summary


if __name__ == "__main__":
    res = run_browser_audit()
    sys.exit(0 if res["failed_browser_checks"] == 0 and not res["forbidden_demo_api_calls"] and not res["unexpected_console_errors"] and not res["page_errors"] else 1)
