from pathlib import Path
from playwright.sync_api import expect, sync_playwright
import http.server, json, threading, functools
repo=Path(__file__).resolve().parents[2]
root=repo/"test-output"
root.mkdir(exist_ok=True)
dist=repo/"dist"
class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        if self.path=="/downloads": self.path="/index.html"
        super().do_GET()
server=http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(Handler,directory=dist))
threading.Thread(target=server.serve_forever,daemon=True).start()
with sync_playwright() as pw:
    browser=pw.chromium.launch(headless=True)
    page=browser.new_page(viewport={"width":1000,"height":800},locale="en-US")
    page.route("**/*",lambda route: route.continue_() if route.request.url.startswith(f"http://127.0.0.1:{server.server_port}") else route.abort())
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.add_init_script("""(() => {
      localStorage.setItem('setting', JSON.stringify({language:'en-US',locale:'en-US',showTrayIcon:false,autoCheckUpdate:false,showTaskbarProgress:false}));
      let rows = ["first","second"].map((id,i)=>({
        id,url:"http://synthetic/"+id,title:"Synthetic "+id,thumbnail:"",formatLabel:"MP4",status:"completed",percent:100,speed:"",eta:"",downloaded:"",total:"1 KB",fileSizeBytes:1024,logs:[],outputFile:"/synthetic/same.mp4",createdAt:Date.now()+i,params:{url:"http://synthetic/"+id,downloadDir:"/synthetic",downloadMode:"default",subtitles:[]}
      }));
      window.testCalls=[];
      window.testReleaseDelete=null;
      window.__TAURI_INTERNALS__ = {
        metadata:{currentWindow:{label:'main'},currentWebview:{label:'main'}},
        transformCallback:(cb)=>Math.floor(Math.random()*10000000),
        unregisterCallback:()=>{},
        convertFileSrc:(x)=>x,
        invoke:async(cmd,payload)=>{
          if (["delete_task_output_file","db_delete_task","delete_file"].includes(cmd)) window.testCalls.push({cmd,payload});
          if(cmd==="db_get_tasks") return JSON.parse(JSON.stringify(rows));
          if(cmd==="check_files_exist") return payload.paths.map(()=>true);
          if(cmd==="delete_task_output_file") {
            await new Promise(resolve=>{window.testReleaseDelete=resolve;});
            if(rows.length>1) throw "err_shared_output_file";
            return;
          }
          if(cmd==="db_delete_task") {rows=rows.filter(x=>x.id!==payload.id); return;}
          if(cmd==="plugin:app|version") return "1.2.0";
          if(cmd==="get_ytdlp_status"||cmd==="get_ffmpeg_status"||cmd==="get_deno_status"||cmd==="get_js_runtime_status") return {installed:true,runnable:true,version:"test",source:"managed",path:"/synthetic/tool",canUpdate:false};
          if(cmd==="plugin:event|listen") return payload.handler;
          if(cmd==="plugin:window|is_maximized") return false;
          if(cmd==="plugin:window|is_visible") return true;
          if(cmd==="plugin:deep-link|get_current") return [];
          if(["get_history","db_get_history","tool_get_running_tasks","channel_sync_active","channel_enrich_active"].includes(cmd)) return [];
          return null;
        }
      };
      window.__TAURI_EVENT_PLUGIN_INTERNALS__={unregisterListener:()=>{}};
    })()""")
    try:
        page.goto(f"http://127.0.0.1:{server.server_port}/downloads")
        card=page.locator(".task-card:visible").filter(has_text="Synthetic second")
        card.wait_for(timeout=15000)
        print("rendered cards",page.locator(".task-card:visible").count())
        card.locator("button.n-button--error-type").click()
        dialog=page.locator(".n-dialog:visible").filter(has_text="Are you sure you want to remove")
        dialog.wait_for()
        checkbox=dialog.locator(".n-checkbox")
        assert dialog.get_by_text("Also delete downloaded files",exact=True).is_visible()
        assert checkbox.count()==1 and checkbox.get_attribute("aria-checked")=="false"
        checkbox.click()
        button = dialog.get_by_role("button",name="Remove",exact=True)
        button.click()
        # While loading, Naive UI's accessible button name becomes "loading Remove".
        # Hold the simulated IPC until we verify its actual disabled state.
        page.wait_for_function("typeof window.testReleaseDelete === 'function'")
        expect(dialog.locator("button.n-button--loading")).to_be_disabled()
        expect(dialog.get_by_role("button",name="Cancel",exact=True)).to_be_disabled()
        page.screenshot(path=str(root/"shared-delete-loading.png"))
        page.evaluate("window.testReleaseDelete(); window.testReleaseDelete=null")
        page.get_by_text("Another completed task refers to this file. Remove the task record only.").wait_for(timeout=5000)
        expect(dialog.get_by_role("button",name="Remove",exact=True)).to_be_enabled()
        assert card.count()==1 and page.locator(".task-card:visible").count()==2
        assert dialog.is_visible()
        assert [x['cmd'] for x in page.evaluate("window.testCalls")]==["delete_task_output_file"]
        page.screenshot(path=str(root/"shared-delete-warning.png"))
        checkbox.click()
        dialog.get_by_role("button",name="Remove",exact=True).click()
        card.wait_for(state="detached",timeout=5000)
        dialog.wait_for(state="hidden",timeout=5000)
        page.wait_for_function("window.testCalls.length === 2")
        assert page.evaluate("window.testCalls")==[
            {"cmd":"delete_task_output_file","payload":{"id":"second"}},
            {"cmd":"db_delete_task","payload":{"id":"second"}},
        ]
        first=page.locator(".task-card:visible").filter(has_text="Synthetic first")
        first.locator("button.n-button--error-type").click()
        dialog=page.locator(".n-dialog:visible").filter(has_text="Are you sure you want to remove")
        dialog.locator(".n-checkbox").click()
        dialog.get_by_role("button",name="Remove",exact=True).click()
        page.wait_for_function("typeof window.testReleaseDelete === 'function'")
        expect(dialog.locator("button.n-button--loading")).to_be_disabled()
        page.evaluate("window.testReleaseDelete(); window.testReleaseDelete=null")
        first.wait_for(state="detached",timeout=5000)
        page.wait_for_function("window.testCalls.length === 4")
        calls=page.evaluate("window.testCalls")
        assert calls==[
            {"cmd":"delete_task_output_file","payload":{"id":"second"}},
            {"cmd":"db_delete_task","payload":{"id":"second"}},
            {"cmd":"delete_task_output_file","payload":{"id":"first"}},
            {"cmd":"db_delete_task","payload":{"id":"first"}},
        ],calls
        print("PASS: checked delete refuses, row/dialog remain; uncheck removes record only; unique checked delete invokes task-id command then row removal.",json.dumps(calls))
        assert not errors,errors
    except Exception:
        print("BODY:",page.locator("body").inner_text()[:4000])
        print("pageerrors",errors)
        page.screenshot(path=str(root/"failure.png"))
        raise
    finally: browser.close();server.shutdown()
