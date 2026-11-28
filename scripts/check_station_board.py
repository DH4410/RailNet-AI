"""Browser acceptance checks for the illustrative station arrival board."""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html",type=Path)
    parser.add_argument("--screenshot-dir",type=Path,required=True)
    args=parser.parse_args()
    args.screenshot_dir.mkdir(parents=True,exist_ok=True)
    html=args.html.read_text(encoding="utf-8")
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:
            page=browser.new_page(viewport={"width":1360,"height":920},device_scale_factor=1)
            errors=[]
            network=[]
            page.on("pageerror",lambda e: errors.append(str(e)))
            page.on("request",lambda r: network.append(r.url) if r.url.startswith(("http:","https:")) else None)
            # set_content avoids browser-specific file:// restrictions.
            page.set_content(html,wait_until="load")
            assert "SYNTHETIC DEMONSTRATION" in page.locator("#source-header").inner_text()
            assert "Fabricated" in page.locator("#notice").inner_text()
            assert page.locator("#station option").count()==4
            page.locator("#station").select_option("HFD")
            assert page.locator("#board-title").inner_text()=="HFD arrivals"
            assert page.locator("#rows tr").count()==4
            assert "stale" in page.locator("#audit").inner_text()
            page.screenshot(path=str(args.screenshot_dir/"arrival-board-desktop.png"),full_page=True)
            page.locator("#search").fill("99006")
            assert page.locator("#rows tr").count()==1
            assert "99006" in page.locator("#rows").inner_text()
            page.locator("#search").fill("unknown-train")
            assert "No captured estimates match" in page.locator("#rows").inner_text()
            page.locator("#station").select_option("ASD")
            assert page.locator("#search").input_value()==""
            assert "1 stale" in page.locator("#audit").inner_text()
            assert "1 abstained" in page.locator("#audit").inner_text()
            page.set_viewport_size({"width":390,"height":844})
            page.locator("#station").select_option("HFD")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert page.locator(".table-scroll").evaluate("el => el.scrollWidth > el.clientWidth")
            page.screenshot(path=str(args.screenshot_dir/"arrival-board-mobile.png"),full_page=True)
            assert not errors,errors
            assert not network,network
        finally:
            browser.close()
    print("Station board browser checks passed: filtering, station selection, mobile overflow, offline requests and console errors.")


if __name__=="__main__":
    main()
