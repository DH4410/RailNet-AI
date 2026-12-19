"""Browser acceptance checks for generated offline timetable reports."""
import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def check(browser, html_path, screenshot_dir, *, historical=None):
    """Render as an offline document and exercise native train-detail controls."""
    page = browser.new_page(viewport={"width": 1360, "height": 920}, device_scale_factor=1)
    errors, network = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: network.append(request.url)
            if request.url.startswith(("http:", "https:")) else None)
    try:
        page.set_content(html_path.read_text(encoding="utf-8"), wait_until="load")
        heading = page.locator("h1")
        notice = page.locator(".notice")
        articles = page.locator("article")
        details = page.locator("article details")
        if historical is None:
            assert heading.inner_text() == "LEDN → HFD"
            assert "Synthetic demonstration" in notice.inner_text()
            assert "invented trains and times" in notice.inner_text()
            assert articles.count() == 2
            assert "Scheduled transfer at SHL" in articles.first.inner_text()
            assert "Direct" in articles.nth(1).inner_text()
        else:
            assert historical["source_kind"] == "historical_archive"
            assert heading.inner_text() == f'{historical["origin"]} → {historical["destination"]}'
            assert "Historical scheduled archive" in notice.inner_text()
            assert "not a current timetable" in notice.inner_text()
            assert "Synthetic demonstration" not in notice.inner_text()
            assert articles.count() == historical["returned_count"]
            count_text = f'{historical["returned_count"]:,} of {historical["candidate_count"]:,}'
            assert count_text in page.locator(".meta").inner_text()
            assert len(historical["journeys"]) >= 2

        assert "No actual running status" in notice.inner_text()
        assert "Earliest scheduled arrival" in articles.first.inner_text()
        assert details.count() == articles.count()
        assert details.first.get_attribute("open") is not None
        assert details.nth(1).get_attribute("open") is None
        second = details.nth(1).locator("summary")

        # Native details must be keyboard- and pointer-operable.
        second.focus()
        second.press("Enter")
        assert details.nth(1).get_attribute("open") is not None
        assert details.nth(1).locator(".leg").first.is_visible()
        second.click()
        assert details.nth(1).get_attribute("open") is None

        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        second.evaluate("el => el.blur()")
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=str(screenshot_dir / f"{html_path.stem}-desktop.png"),
                        full_page=historical is None)
        for width in (390, 320):
            page.set_viewport_size({"width": width, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (
                f"{html_path.name} overflows at {width}px"
            )
            second.click()
            assert details.nth(1).locator(".leg").first.is_visible()
            assert page.locator(".meta").evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length") == 2
            assert page.locator(".timing").first.evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length") == 2
            if width == 390:
                second.evaluate("el => el.blur()")
                page.evaluate("window.scrollTo(0, 0)")
                page.screenshot(path=str(screenshot_dir / f"{html_path.stem}-mobile.png"),
                                full_page=historical is None)
            second.click()

        assert not errors, errors
        assert not network, network
        assert page.locator("script").count() == 0
    finally:
        page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("demo_html", type=Path)
    parser.add_argument("--historical", type=Path, nargs=2, action="append", default=[],
                        metavar=("HTML", "JSON"))
    parser.add_argument("--screenshot-dir", type=Path, required=True)
    args = parser.parse_args()
    args.screenshot_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            check(browser, args.demo_html, args.screenshot_dir)
            for html, report in args.historical:
                check(browser, html, args.screenshot_dir,
                      historical=json.loads(report.read_text(encoding="utf-8")))
        finally:
            browser.close()
    print("Timetable browser checks passed: source labels, journey counts, keyboard/pointer details, viewport overflow, offline requests and console errors.")


if __name__ == "__main__":
    main()
