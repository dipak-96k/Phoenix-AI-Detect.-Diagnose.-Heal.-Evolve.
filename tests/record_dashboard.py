"""Optional browser capture. Invoke explicitly with pytest and a disposable rehearsal fixture."""

import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from conftest import login, post
from phoenix.core import WEB


@pytest.fixture
def capture_browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel=os.getenv("PHOENIX_BROWSER", "msedge"))
        try:
            yield browser
        finally:
            browser.close()


def connect_page(context, client):
    # Reserve a non-routable origin for the browser. All app traffic goes through
    # the disposable TestClient, including forms, CSS and background polling.
    def dispatch(route):
        req = route.request
        url = urlsplit(req.url)
        if url.scheme != "http" or url.netloc != "phoenix-rehearsal.invalid":
            route.abort()
            return
        headers = {}
        if req.method == "POST":
            origin = req.all_headers().get("origin")
            if origin != "http://phoenix-rehearsal.invalid":
                route.abort()
                raise AssertionError(f"Browser supplied {origin!r} for a same-origin form")
            headers = {"Origin": WEB, "Content-Type": req.headers["content-type"]}
        path = url.path + ("?" + url.query if url.query else "")
        response = client.request(req.method, path, content=req.post_data_buffer, headers=headers)
        assert response.status_code < 400, (req.method, path, response.status_code)
        route.fulfill(
            status=response.status_code, headers=dict(response.headers), body=response.content
        )

    context.route("**/*", dispatch)
    page = context.new_page()
    page.goto("http://phoenix-rehearsal.invalid/")
    return page


def output_dir(tmp_path):
    path = Path(os.environ.get("PHOENIX_MEDIA_DIR", tmp_path)).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_record_restart(rehearsal, home, capture_browser, tmp_path):
    client, advance = rehearsal
    login(home, client, "approver")
    out = output_dir(tmp_path)
    viewport = {"width": 1280, "height": 800}
    ctx = capture_browser.new_context(
        viewport=viewport,
        record_video_dir=str(tmp_path),
        record_video_size=viewport,
        service_workers="block",
    )
    try:
        page = connect_page(ctx, client)
        assert page.locator("[data-freshness]").inner_text() == "FRESH"
        page.get_by_role("button", name="Run exercise").click()
        advance(10)
        page.wait_for_function(
            "document.querySelector('[data-service-status]')?.textContent === 'UNHEALTHY'",
            timeout=15000,
        )
        assert page.locator("[data-service-status]").inner_text() == "UNHEALTHY"
        page.screenshot(path=out / "overview.png")
        page.wait_for_timeout(1200)
        page.locator("#incident-list tbody a").first.click()
        for decision in ("Reject", "Approve and execute"):
            page.locator("#op").select_option("restart")
            page.get_by_role("button", name="Request approval").click()
            button = page.get_by_role("button", name=decision, exact=True)
            button.scroll_into_view_if_needed()
            if decision == "Reject":
                page.locator("#recovery").screenshot(path=out / "approval.png")
            page.wait_for_timeout(1100)
            button.click()
            page.locator("#recovery").scroll_into_view_if_needed()
            page.wait_for_timeout(850)
        advance(20)
        iid = page.url.split("/")[-1]
        login(home, client, "viewer")
        page.reload()
        assert "RESOLVED" in page.locator(".summary").inner_text()
        assert page.get_by_role("button", name="Request approval").count() == 0
        page.get_by_role("link", name="Timeline", exact=True).click()
        page.get_by_text("recovery verified", exact=True).scroll_into_view_if_needed()
        page.wait_for_timeout(1900)
        with page.expect_download() as download:
            page.get_by_role("link", name="Download postmortem").click()
        download.value.save_as(out / "sample-postmortem.txt")
        assert iid in (out / "sample-postmortem.txt").read_text(encoding="utf-8")
        video = page.video
    finally:
        ctx.close()
    video.save_as(out / "restart-walkthrough.webm")


def test_capture_verified_patch(rehearsal, home, capture_browser, tmp_path):
    client, _ = rehearsal
    csrf = login(home, client, "operator")
    assert post(client, "/lab", csrf, scenario="missing_discount").status_code == 303
    iid = client.get("/api/incidents").json()[0]["id"]
    path = "/incidents/" + iid
    assert post(client, path + "/investigate", csrf, task="verify").status_code == 303
    assert client.get("/api/reports/" + iid).json()["status"] == "VERIFIED_CANDIDATE"
    client.cookies.clear()
    ctx = capture_browser.new_context(
        viewport={"width": 1280, "height": 800}, service_workers="block"
    )
    try:
        page = connect_page(ctx, client)
        page.get_by_label("Local access key").fill(home.login_key("viewer"))
        page.get_by_role("button", name="Sign in").click()
        page.locator(f'a[href="{path}"]').click()
        page.get_by_role("heading", name="Rule-based hypothesis · unverified").evaluate(
            "node => node.scrollIntoView({block: 'center'})"
        )
        page.screenshot(path=output_dir(tmp_path) / "evidence.png")
        page.get_by_role("heading", name="Proposed payment rule change").evaluate(
            "node => node.scrollIntoView({block: 'start'})"
        )
        assert "2 of 3" in page.get_by_role("table", name="Pricing regression results").inner_text()
        page.screenshot(path=output_dir(tmp_path) / "verified-patch.png")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        ctx.close()
