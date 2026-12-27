import json
import os
import shutil
from pathlib import Path
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parent
chrome = os.environ.get("CHROME_BINARY") or shutil.which("google-chrome")
if not chrome:
    chrome = root.parent.parent / "ydl-browser-test-155/chrome-linux64/chrome"
url = "http://127.0.0.1:15755/.test/channel-order-smoke.html"
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=str(chrome), headless=True, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width":800,"height":600})
    errors=[]
    page.on("pageerror", lambda err: errors.append(str(err)))
    try:
        page.goto(url)
        rows = page.locator("[data-channel-id]")
        page.wait_for_function("document.querySelectorAll('[data-channel-id]').length === 3", timeout=20000)
        def ids(): return rows.evaluate_all("(els)=>els.map(x=>x.dataset.channelId)")
        def active(): return page.locator("[data-channel-id].is-active").get_attribute("data-channel-id")
        def order(): return page.evaluate("window.getOrder()")
        def handle(id): return page.locator(f"[data-channel-id='{id}'] .channel-drag-handle")
        def refresh(nextids):
            page.evaluate("(ids)=>window.setChannels(ids)",nextids)
            page.wait_for_function("(ids)=>{const got=[...document.querySelectorAll('[data-channel-id]')].map(e=>e.dataset.channelId);return ids.every(x=>got.includes(x))&&got.length===ids.length&&!document.querySelector('.channel-list-card .n-spin-body')?.classList.contains('n-spin-body--spinning')}",arg=nextids)
            page.wait_for_timeout(250)
        assert ids()==["b","a","c"],ids()
        assert order() is None
        area=page.locator(".channel-scroll-area")
        initial_area=area.bounding_box()
        assert initial_area["height"]>=250,initial_area
        assert area.evaluate("e=>e.scrollHeight-e.clientHeight<=1 && e.scrollTop===0")
        page.locator("[data-channel-id='a'] .channel-name").click()
        assert active()=="a"
        page.wait_for_timeout(200)
        load_before=page.evaluate("window.getCalls().filter(x=>x==='channel_get_videos').length")
        h=handle("c").bounding_box(); dest=page.locator("[data-channel-id='b']").bounding_box()
        print("initial",ids(),active(),h,dest)
        page.mouse.move(h["x"]+h["width"]/2,h["y"]+h["height"]/2)
        page.mouse.down()
        page.mouse.move(dest["x"]+50,dest["y"]+5,steps=8)
        page.wait_for_timeout(150)
        assert page.locator("[data-channel-id='c'].is-dragging").count()==1, "no dragging visual"
        assert page.locator("[data-channel-id='b'].drop-before").count()==1, "no insertion marker"
        page.screenshot(path=str(root/"channel-drag-marker.png"))
        page.mouse.up()
        page.wait_for_timeout(250)
        assert ids()==["c","b","a"],ids()
        assert order()==ids()
        assert active()=="a",active()
        assert load_before==page.evaluate("window.getCalls().filter(x=>x==='channel_get_videos').length")
        assert json.loads(page.evaluate("localStorage.getItem('setting')"))["channelArchiveOrder"]==ids()
        print("drag order persists and active channel unchanged",ids())
        c=handle("c")
        c.focus()
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(100)
        assert ids()==["b","c","a"],ids()
        assert c.evaluate("e=>document.activeElement===e")
        page.keyboard.press("ArrowUp")
        page.wait_for_timeout(100)
        assert ids()==["c","b","a"]
        assert order()==ids() and active()=="a"
        print("keyboard up/down and focus",ids())
        refresh(["d","a","c","b"])
        assert ids()==["c","b","a","d"],ids()
        assert active()=="a"
        refresh(["d","a","c"])
        assert ids()==["c","a","d"],ids()
        assert order()==ids()
        assert active()=="a"
        print("new/deleted channels and live selection",ids())
        page.screenshot(path=str(root/"channel-order.png"))
        page.reload()
        page.wait_for_function("document.querySelectorAll('[data-channel-id]').length===3")
        assert ids()==["c","a","d"],ids()
        assert active()=="c"
        print("reload persisted order",ids(),active())
        page.get_by_role("button",name="Reset channel order").click()
        page.wait_for_timeout(100)
        assert order() is None and ids()==["d","a","c"],(order(),ids())
        assert active()=="c"
        s=handle("a").bounding_box()
        page.mouse.move(s["x"]+10,s["y"]+10)
        page.mouse.down()
        page.mouse.move(750,100,steps=8)
        page.mouse.up()
        page.wait_for_timeout(100)
        assert order() is None and ids()==["d","a","c"],(order(),ids())
        print("reset/drag outside cancels",ids())
        refresh([f"n{i}" for i in range(25)])
        assert ids()==[f"n{i}" for i in range(25)] and order() is None
        h=handle("n0").bounding_box()
        viewport=area.bounding_box()
        assert abs(viewport["height"]-initial_area["height"])<=1,(initial_area,viewport)
        assert area.evaluate("e=>e.scrollHeight-e.clientHeight<=1 && e.scrollTop===0")
        inner_scroll=area.locator(".n-scrollbar-container").first
        assert inner_scroll.evaluate("e=>e.scrollHeight>e.clientHeight+80")
        print("single stable scroll viewport",initial_area,viewport)
        p_x=viewport["x"]+50; p_y=viewport["y"]+viewport["height"]-9
        page.mouse.move(h["x"]+h["width"]/2,h["y"]+h["height"]/2)
        page.mouse.down()
        page.mouse.move(p_x,p_y,steps=8)
        page.wait_for_timeout(1000)
        scroll_top=inner_scroll.evaluate("e=>e.scrollTop")
        assert area.evaluate("e=>e.scrollTop===0")
        assert scroll_top>80,scroll_top
        # Leave the edge zone first: the rows are moving while auto-scroll is active.
        page.mouse.move(p_x,viewport["y"]+viewport["height"]/2)
        page.wait_for_timeout(100)
        settled_scroll=inner_scroll.evaluate("e=>e.scrollTop")
        page.wait_for_timeout(100)
        assert inner_scroll.evaluate("e=>e.scrollTop")==settled_scroll, "scroll did not stop in the interior"
        assert settled_scroll>=scroll_top
        visible = page.evaluate("""area=>[...document.querySelectorAll('[data-channel-id]')].filter(e=>{
          const r=e.getBoundingClientRect();
          return r.top>=area.y+36 && r.bottom<=area.y+area.height-36;
        }).map(e=>e.dataset.channelId)""",viewport)
        print("edge auto-scroll",scroll_top,"settled",settled_scroll,"visible",visible)
        target_id=visible[len(visible)//2]
        assert int(target_id[1:])>=8,target_id
        target=page.locator(f"[data-channel-id='{target_id}']").bounding_box()
        drop_y=target["y"]+target["height"]*.75
        page.mouse.move(p_x,drop_y)
        page.wait_for_timeout(100)
        hit=page.evaluate("([x,y])=>document.elementFromPoint(x,y)?.closest('[data-channel-id]')?.dataset.channelId",[p_x,drop_y])
        print("settled drop target",target_id,"hit",hit,"marker",page.locator(".drop-after").evaluate_all("(els)=>els.map(e=>e.dataset.channelId)"))
        assert hit==target_id and inner_scroll.evaluate("e=>e.scrollTop")==settled_scroll
        assert page.locator(f"[data-channel-id='{target_id}'].drop-after").count()==1
        page.screenshot(path=str(root/"channel-after-scroll-marker.png"))
        expected=ids()
        expected.remove("n0")
        expected.insert(expected.index(target_id)+1,"n0")
        page.mouse.up()
        page.wait_for_timeout(150)
        assert ids()==expected and ids().index("n0")>=8,ids()
        assert order()==ids()
        print("edge-scroll reorder",ids().index("n0"))
        page.screenshot(path=str(root/"channel-order-scroll.png"))
        assert not errors,errors
    except Exception:
        page.screenshot(path=str(root/"channel-order-failure.png"))
        print("Browser errors:",errors)
        print("Visible page:",page.locator("body").inner_text()[:3000])
        raise
    finally:
        browser.close()
