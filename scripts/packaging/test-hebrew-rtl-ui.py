"""Disposable production-frontend smoke; Tauri IPC and records are synthetic."""
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
import functools, http.server, os, threading

repo=Path(__file__).resolve().parents[2]
root=repo/"test-output"
root.mkdir(exist_ok=True)
dist=Path(os.environ.get("YDL_DIST", repo/"dist"))
class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        if self.path in ('/downloads','/settings','/pending'): self.path='/index.html'
        super().do_GET()
server=http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(Handler,directory=dist))
threading.Thread(target=server.serve_forever,daemon=True).start()
origin=f"http://127.0.0.1:{server.server_port}"
init="""(() => {
  const defaults={showTrayIcon:false,autoCheckUpdate:false,showTaskbarProgress:false,showHomeTips:true};
  if(!localStorage.getItem('setting')) localStorage.setItem('setting',JSON.stringify(defaults));
  const rows=[{
    id:'synthetic',url:'https://example.invalid/watch?v=123',title:'סרטון לדוגמה - Demo 123',
    thumbnail:'',formatLabel:'MP4',status:'completed',percent:100,speed:'',eta:'',
    downloaded:'',total:'1 KB',fileSizeBytes:1024,logs:[],outputFile:'/synthetic/Test 123.mp4',createdAt:Date.now(),
    params:{url:'https://example.invalid/watch?v=123',downloadDir:'/synthetic',downloadMode:'default',subtitles:[]}
  }];
  window.testCalls=[];
  window.__TAURI_INTERNALS__ = {
    metadata:{currentWindow:{label:'main'},currentWebview:{label:'main'}},
    transformCallback:(cb)=>Math.floor(Math.random()*10000000),unregisterCallback:()=>{},convertFileSrc:(x)=>x,
    invoke:async(cmd,payload)=>{
      if(cmd==='db_get_tasks') return JSON.parse(JSON.stringify(rows));
      if(cmd==='plugin:app|version') return '1.2.0';
      if(['get_ytdlp_status','get_ffmpeg_status','get_deno_status','get_js_runtime_status'].includes(cmd)) return {installed:true,runnable:true,version:'test',source:'managed',path:'/synthetic/tool',canUpdate:false};
      if(cmd==='plugin:event|listen') return payload.handler;
      if(cmd==='plugin:window|is_maximized') return false;
      if(cmd==='plugin:window|is_visible') return true;
      if(['plugin:deep-link|get_current','get_history','db_get_history','tool_get_running_tasks','channel_sync_active','channel_enrich_active'].includes(cmd)) return [];
      window.testCalls.push({cmd,payload});
      return null;
    }
  };
  window.__TAURI_EVENT_PLUGIN_INTERNALS__={unregisterListener:()=>{}};
})()"""
with sync_playwright() as pw:
    # Keep Chromium's sandbox enabled. The CI machine must support it.
    executable=os.environ.get('CHROMIUM_EXECUTABLE')
    browser=pw.chromium.launch(executable_path=executable,headless=True,chromium_sandbox=True)
    def new_page(locale):
        ctx=browser.new_context(viewport={"width":1000,"height":800},locale=locale)
        ctx.add_init_script(init)
        ctx.route("**/*",lambda route: route.continue_() if route.request.url.startswith(origin) else route.abort())
        return ctx,ctx.new_page()
    def expect_language(page,lang,direction):
        expect(page.locator("html")).to_have_attribute("lang",lang)
        expect(page.locator("html")).to_have_attribute("dir",direction)
        assert page.evaluate("getComputedStyle(document.documentElement).direction")==direction
    def pick(page,label):
        page.locator(".header-side-right button").first.click()
        option=page.locator(".n-base-select-option:visible").filter(has_text=label)
        expect(option).to_have_count(1)
        option.click()
    ctx,page=new_page('en-US')
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    try:
        page.goto(origin)
        expect_language(page,"en-US","ltr")
        expect(page.get_by_placeholder("Enter video URL...")).to_be_visible()
        pick(page,'עברית')
        expect_language(page,"he-IL","rtl")
        expect(page.get_by_placeholder("הזנת כתובת הסרטון...")).to_be_visible()
        expect(page.get_by_text("הדביקו קישור לסרטון והורידו מיד")).to_be_visible()
        # URLs remain intact when entered into the RTL home screen.
        url=page.get_by_placeholder("הזנת כתובת הסרטון...")
        url.fill("https://example.invalid/watch?v=123")
        expect(url).to_have_value("https://example.invalid/watch?v=123")
        page.screenshot(path=str(root/"hebrew-home.png"))
        page.reload()
        expect_language(page,"he-IL","rtl")
        expect(page.get_by_placeholder("הזנת כתובת הסרטון...")).to_be_visible()
        assert page.evaluate("JSON.parse(localStorage.getItem('setting')).locale")=="he-IL"
        page.goto(origin+"/downloads")
        expect_language(page,"he-IL","rtl")
        card=page.locator(".task-card").filter(has_text="סרטון לדוגמה - Demo 123")
        expect(card).to_be_visible()
        card.locator("button.n-button--error-type").click()
        dialog=page.locator(".n-dialog").filter(has_text="להסיר את המשימה הזו מהרשימה?")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_text("מחיקת הקבצים שהורדו",exact=True)).to_be_visible()
        expect(dialog.locator(".n-checkbox")).to_be_visible()
        assert dialog.evaluate("(el)=>getComputedStyle(el).direction")=="rtl"
        page.screenshot(path=str(root/"hebrew-dialog.png"), animations="disabled")
        dialog.get_by_role("button",name="ביטול",exact=True).click()
        expect(dialog).not_to_be_visible()
        page.goto(origin)
        pick(page,"العربية")
        expect_language(page,"ar-EG","rtl")
        expect(page.get_by_placeholder("أدخل رابط الفيديو...")).to_be_visible()
        pick(page,"English")
        expect_language(page,"en-US","ltr")
        expect(page.get_by_placeholder("Enter video URL...")).to_be_visible()
        page.reload()
        expect_language(page,"en-US","ltr")
        assert not errors,errors
        # Fresh automatic Hebrew contexts, including legacy locale code.
        for language in ("he-IL","he","iw-IL"):
            c,p=new_page(language)
            try:
                p.goto(origin)
                assert p.evaluate("navigator.language").split("-")[0] in ("he","iw")
                expect_language(p,"he-IL","rtl")
            finally: c.close()
        print("PASS: production app picker, Hebrew RTL and persistence, URL value, mixed title and localized dialog, Arabic control and restore English; auto Hebrew locales")
    except Exception:
        print("BODY",page.locator("body").inner_text()[:6000]);print("ERRORS",errors)
        page.screenshot(path=str(root/"failure.png"))
        raise
    finally:
        ctx.close()
        browser.close()
        server.shutdown()
