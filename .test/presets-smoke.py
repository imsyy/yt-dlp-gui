from pathlib import Path
from playwright.sync_api import sync_playwright
import json
url="http://127.0.0.1:15766/.test/presets.html"
with sync_playwright() as pw:
    browser=pw.chromium.launch(headless=True)
    page=browser.new_page(viewport={"width":800,"height":600})
    errors=[]
    page.on("pageerror", lambda e: errors.append(str(e)))
    def state(): return page.evaluate("window.getSettings()")
    def presets(): return state()["presets"]
    def open_settings():
        page.get_by_role("button",name="Quick download settings",exact=True).click()
        page.get_by_role("textbox",name="Preset name",exact=True).wait_for()
    def save_as(name):
        page.get_by_role("textbox",name="Preset name",exact=True).fill(name)
        page.get_by_role("button",name="Save As",exact=True).click()
        page.wait_for_function("(name)=>window.getSettings().presets.some(x=>x.name===name)",arg=name)
    def choose_quality(label):
        page.get_by_text("Maximum quality",exact=True).locator("..").locator(".n-select").click()
        page.get_by_text(label,exact=True).last.click()
    def save():
        page.get_by_role("button",name="Save",exact=True).click()
        page.get_by_role("textbox",name="Preset name",exact=True).wait_for(state="hidden")
    try:
        page.goto(url)
        page.get_by_role("button",name="Quick download settings",exact=True).wait_for(timeout=60000)
        base_height=page.locator(".input-stage").bounding_box()["height"]
        open_settings()
        save_as("480p archive")
        first=state()["id"]
        choose_quality("480p")
        page.get_by_role("button",name="Select",exact=True).click()
        page.wait_for_function("window.getSettings().presets[0]?.options.downloadDir==='/recipe-folder'")
        page.get_by_text("Filename",exact=True).locator("..").locator("input").first.fill("%(id)s.%(ext)s")
        assert state()["defaultDir"]=="/default-folder"
        assert state()["defaultTemplate"]!="%(id)s.%(ext)s"
        page.screenshot(path=".test/template.png")
        save_as("Copy")
        page.get_by_role("textbox",name="Preset name",exact=True).fill("Second")
        page.get_by_role("button",name="Rename",exact=True).click()
        page.get_by_role("button",name="Move up",exact=True).click()
        assert [x["name"] for x in presets()]==["Second","480p archive"],presets()
        page.get_by_role("button",name="Remove",exact=True).click()
        page.get_by_role("button",name="Confirm",exact=True).click()
        page.wait_for_function("window.getSettings().presets.length===1 && !window.getSettings().id")
        save()
        page.locator(".settings-action .preset-select").click()
        page.get_by_text("480p archive",exact=True).last.click()
        assert state()["id"]==first
        assert abs(page.locator(".input-stage").bounding_box()["height"]-base_height)<1
        page.set_viewport_size({"width":420,"height":600})
        assert page.locator(".home-page").evaluate("e=>e.scrollWidth-e.clientWidth<=1")
        assert abs(page.locator(".input-stage").bounding_box()["height"]-base_height)<1
        page.screenshot(path=".test/narrow.png")
        page.set_viewport_size({"width":800,"height":600})
        page.reload()
        page.locator(".settings-action .preset-select").wait_for(timeout=30000)
        assert state()["id"]==first
        assert presets()[0]["options"]["quickMaxHeight"]==480
        assert presets()[0]["options"]["downloadDir"]=="/recipe-folder"
        page.get_by_role("button",name="Batch",exact=True).click()
        page.locator("textarea").fill("https://example.invalid/video1\nhttps://example.invalid/video2")
        page.locator(".input-panel").filter(has=page.locator("textarea")).get_by_role("button",name="Download",exact=True).click()
        page.wait_for_function("window.getCalls().filter(x=>x.cmd==='start_download').length===2",timeout=30000)
        downloads=page.evaluate("window.getCalls().filter(x=>x.cmd==='start_download').map(x=>x.args.params)")
        for task in downloads:
            assert task['videoFormat']=="480" and task['maxVideoResolution']==480,task
            assert task['downloadDir']=="/recipe-folder" and task['outputTemplate']=="%(id)s.%(ext)s",task
        page.evaluate("window.goHome()")
        page.locator("textarea").fill("https://example.invalid/too-high")
        page.locator(".input-panel").filter(has=page.locator("textarea")).get_by_role("button",name="Download",exact=True).click()
        page.wait_for_function("window.getCalls().some(x=>x.cmd==='db_upsert_task' && x.args.task.url.endsWith('/too-high') && x.args.task.status==='error')",timeout=30000)
        assert page.evaluate("window.getCalls().filter(x=>x.cmd==='start_download').length")==2
        assert page.evaluate("window.retryFirst()")
        page.wait_for_function("window.getCalls().filter(x=>x.cmd==='start_download').length===3",timeout=30000)
        retry=page.evaluate("window.getCalls().filter(x=>x.cmd==='start_download').at(-1).args.params")
        assert retry['videoFormat']=="480" and retry['maxVideoResolution']==480 and retry['downloadDir']=="/recipe-folder", retry
        page.evaluate("window.goHome()")
        open_settings()
        choose_quality("Unlimited")
        save()
        page.locator("textarea").fill("https://example.invalid/unlimited")
        page.locator(".input-panel").filter(has=page.locator("textarea")).get_by_role("button",name="Download",exact=True).click()
        page.wait_for_function("window.getCalls().filter(x=>x.cmd==='start_download').length===4",timeout=30000)
        unlimited=page.evaluate("window.getCalls().filter(x=>x.cmd==='start_download').at(-1).args.params")
        assert unlimited["videoFormat"]=="2160" and not unlimited.get("maxVideoResolution"),unlimited
        page.evaluate("window.goHome()")
        page.locator("textarea").fill("https://example.invalid/sparse-unlimited")
        page.locator(".input-panel").filter(has=page.locator("textarea")).get_by_role("button",name="Download",exact=True).click()
        page.wait_for_function("window.getCalls().filter(x=>x.cmd==='start_download').length===5",timeout=30000)
        sparse=page.evaluate("window.getCalls().filter(x=>x.cmd==='start_download').at(-1).args.params")
        assert sparse["videoFormat"]=="silent" and sparse["audioFormat"]=="original-opus" and not sparse.get("maxVideoResolution"),sparse
        page.evaluate("window.goHome()")
        open_settings()
        choose_quality("480p")
        save()
        page.locator("textarea").fill("https://example.invalid/sparse-capped")
        page.locator(".input-panel").filter(has=page.locator("textarea")).get_by_role("button",name="Download",exact=True).click()
        page.wait_for_function("window.getCalls().filter(x=>x.cmd==='start_download').length===6",timeout=30000)
        sparse=page.evaluate("window.getCalls().filter(x=>x.cmd==='start_download').at(-1).args.params")
        assert sparse["videoFormat"]=="silent" and sparse["audioFormat"]=="original-opus" and sparse["maxVideoResolution"]==480,sparse
        assert not errors,errors
        print(json.dumps({"sparseMuxedKeepsOriginalAudio":True,"unlimitedHighestQuality":True,"noMatchBlocked":True,"retrySnapshot":True,"templates":"create/copy/rename/reorder/delete/quick select/reload","batch":len(downloads),"sourceResolution":480,"unchangedDefaults":True,"layoutHeight":base_height}))
    except Exception:
        page.screenshot(path=".test/failure.png")
        print("Errors:",errors)
        print("Synthetic tasks:", page.evaluate("window.getCalls().filter(x=>x.cmd==='start_download' || x.cmd==='db_upsert_task').map(x=>({cmd:x.cmd,url:x.args?.task?.url || x.args?.params?.url,status:x.args?.task?.status,video:x.args?.params?.videoFormat,error:x.args?.task?.error}))"))
        print("Page:",page.locator("body").inner_text()[:3000])
        raise
    finally:
        browser.close()
