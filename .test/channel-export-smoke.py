import json, os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
root=Path(__file__).resolve().parent
with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=os.environ["CHROME_BINARY"],headless=True,chromium_sandbox=True)
    page=browser.new_page(viewport={"width":1100,"height":800})
    errors=[]
    page.on("pageerror",lambda e: errors.append(str(e)))
    export=page.get_by_role("button",name="Export List",exact=True)
    def select(channel):
        page.locator(f"[data-channel-id='{channel}'] .channel-name").click()
    try:
        page.goto("http://127.0.0.1:15755/.test/channel-export-smoke.html")
        expect(export).to_be_enabled(timeout=20000)
        expect(page.get_by_text("Video A",exact=True)).to_be_visible()
        select("b")
        page.wait_for_function("window.waitingB()")
        expect(export).to_be_disabled()
        assert page.evaluate("window.getSaves().length") == 0
        page.screenshot(path=str(root/"channel-export-loading.png"))
        page.evaluate("window.finishB()")
        expect(export).to_be_enabled()
        expect(page.get_by_text("Video B",exact=True)).to_be_visible()
        select("a")
        expect(page.get_by_text("Video A",exact=True)).to_be_visible()
        expect(export).to_be_enabled()
        export.click()
        page.get_by_text("Export as JSON",exact=True).click()
        page.wait_for_function("window.getSaves().length === 1")
        assert page.evaluate("window.getSaves()[0].defaultPath") == "Channel A_videos.json"
        select("b")
        page.wait_for_function("window.waitingB()")
        page.evaluate("window.finishB()")
        expect(page.get_by_text("Video B",exact=True)).to_be_visible()
        page.evaluate("window.finishSave('/synthetic/A.json')")
        page.wait_for_function("window.getWrites().length === 1")
        written=page.evaluate("window.getWrites()[0]")
        assert written["filePath"]=="/synthetic/A.json"
        rows=json.loads(written["content"])
        assert [r["channelId"] for r in rows]==["a"],rows
        export.click()
        page.get_by_text("Export as CSV",exact=True).click()
        page.wait_for_function("window.getSaves().length === 2")
        page.evaluate("window.finishSave(null)")
        page.wait_for_timeout(300)
        assert page.evaluate("window.getWrites().length") == 1
        page.screenshot(path=str(root/"channel-export-success.png"))
        assert not errors,errors
        print("PASS: pending B export disabled, matching B enables; deferred A JSON remains A after B loads; cancellation writes nothing")
    except Exception:
        page.screenshot(path=str(root/"channel-export-failure.png"))
        print("Browser errors:",errors)
        print("Visible page:",page.locator("body").inner_text()[:3000])
        raise
    finally: browser.close()
