"""Native Windows x64 exact NSIS cover upgrade; CDP plus UIA verified fallback."""
import contextlib
import json
import os
import pathlib
import struct
import subprocess
import tempfile
import time
import traceback
import urllib.request
import websocket
from pywinauto import Desktop
from v140_native_common import *

PORT=47656
DIRECT=urllib.request.build_opener(urllib.request.ProxyHandler({}))
DESKTOP=Desktop(backend="uia")

class CDP:
    def __init__(self,url):
        self.ws=websocket.create_connection(url,timeout=45,suppress_origin=True,http_no_proxy=['127.0.0.1','localhost','::1'])
        self.seq=0

    def send(self,method,params):
        self.seq+=1
        i=self.seq
        self.ws.send(json.dumps({"id":i,"method":method,"params":params}))
        while True:
            response=json.loads(self.ws.recv())
            if response.get("id")==i:
                if response.get("error"):
                    raise RuntimeError(response["error"])
                return response["result"]

    def js(self,script,args=None):
        expression="(async()=>{return (function(){"+script+"}).apply(null,"+json.dumps(args or [])+");})()"
        response=self.send("Runtime.evaluate",{"expression":expression,"returnByValue":True,"awaitPromise":True})
        if response.get("exceptionDetails"):
            raise RuntimeError(response["exceptionDetails"])
        return response["result"].get("value")

    def invoke(self,command,args=None):
        return self.js("const [cmd,payload]=arguments;return window.__TAURI_INTERNALS__.invoke(cmd,payload);",[command,args or {}])

    def close(self):
        self.ws.close()


def app_page():
    with DIRECT.open(f"http://127.0.0.1:{PORT}/json/list",timeout=2) as response:
        pages=json.load(response)
    for page in pages:
        if page.get("type")=="page" and page.get("webSocketDebuggerUrl"):
            return page["webSocketDebuggerUrl"]
    return None

def visible(control):
    try:
        return control.is_enabled() and not control.element_info.element.CurrentIsOffscreen
    except Exception:
        return False

def control(win,label,kinds=None,timeout=30,enabled=True):
    def find():
        matches=[c for c in win.descendants() if c.element_info.name.strip()==label and
                 (kinds is None or c.element_info.control_type in kinds) and
                 (not enabled or c.is_enabled())]
        return next((c for c in matches if visible(c)),matches[0] if matches else None)
    return wait(find,label,timeout)

def click(c):
    with contextlib.suppress(Exception):
        c.iface_scroll_item.ScrollIntoView()
    try:
        c.iface_invoke.Invoke()
    except Exception:
        c.click_input()

def action(win,label,kinds=None):
    click(control(win,label,kinds))

def dump_controls(win):
    with contextlib.suppress(Exception):
        print("UIA visible controls:",[(c.element_info.control_type,c.element_info.name,c.rectangle().left,c.rectangle().top)
              for c in win.descendants() if c.element_info.name and visible(c)][:180],flush=True)

def diagnose_debugger(pid):
    # Inspect only the spawned app and its native WebView2 children. Do not log
    # command lines or any credentials/proxy URLs; report only flags/listeners.
    ps=f"""$appId={pid}; $p=Get-CimInstance Win32_Process | Where-Object {{
      $_.ProcessId -eq $appId -or ($_.Name -eq 'msedgewebview2.exe' -and
      ($_.ParentProcessId -eq $appId -or $_.CommandLine -match 'remote-debugging-port={PORT}')) }};
      $p | ForEach-Object {{ Write-Output "$($_.Name) pid=$($_.ProcessId) parent=$($_.ParentProcessId) remote-port=$($_.CommandLine -match 'remote-debugging-port={PORT}')" }};
      Get-NetTCPConnection -LocalPort {PORT} -ErrorAction SilentlyContinue | Format-Table LocalAddress,LocalPort,State,OwningProcess -AutoSize"""
    with contextlib.suppress(Exception):
        p=subprocess.run(["powershell.exe","-NoProfile","-Command",ps],capture_output=True,text=True,timeout=15)
        print("Local debugger diagnostics:",p.stdout.strip(),flush=True)

@contextlib.contextmanager
def windows_session(app,env,version):
    proc=subprocess.Popen([str(app)],cwd=str(app.parent),env=env)
    win=None
    client=None
    completed=False
    try:
        # Proven native UIA boot method from the v1.1.1 Windows smoke run.
        win=DESKTOP.window(title="YDL GUI",process=proc.pid).wait("visible ready",timeout=55)
        with contextlib.suppress(Exception):
            win.maximize()
            win.set_focus()
        control(win,"v"+version,timeout=60)
        print("Actual Windows Desktop UIA visible version",version,flush=True)
        time.sleep(3)
        try:
            url=wait(app_page,"direct loopback WebView2 CDP endpoint",8)
            client=CDP(url)
            wait(lambda:client.js("return !!window.__TAURI_INTERNALS__ && document.readyState==='complete';"),"native IPC ready",10)
            assert client.invoke("plugin:app|version")==version
            print("Native CDP/IPC available with direct loopback",flush=True)
        except Exception as err:
            if client:
                with contextlib.suppress(Exception):
                    client.close()
            client=None
            print("CDP unavailable on this runner; native UIA remains responsive:",type(err).__name__,flush=True)
            diagnose_debugger(proc.pid)
        yield win,client
        completed=True
    except BaseException:
        if win:
            dump_controls(win)
        raise
    finally:
        if client:
            with contextlib.suppress(Exception):
                client.invoke("plugin:process|exit",{"code":0})
            with contextlib.suppress(Exception):
                client.close()
        if completed and not client and proc.poll() is None:
            # Real app close, with minimize-to-tray disabled in stock settings.
            # Let WebView2 flush its profile rather than terminating mid-write.
            win.close()
            proc.wait(timeout=30)
            assert proc.returncode==0,proc.returncode
            print("Actual native application exited normally",flush=True)
        if proc.poll() is None:
            if client:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=10)
            if proc.poll() is None:
                # Only the isolated app PID and its descendants; same bounded
                # shutdown used by the prior successful Windows smoke.
                subprocess.run(["taskkill.exe","/PID",str(proc.pid),"/T","/F"],capture_output=True,timeout=30)
                proc.wait(timeout=20)

def settings_uia(win,version,change=False):
    # Current App.vue has an unlabeled cog, rightmost button in WebView header.
    # Restrict to document buttons, then source-confirm visible Settings switch.
    logo=control(win,"v"+version)
    y=logo.rectangle().mid_point().y
    docs=win.descendants(control_type="Document")
    buttons=[]
    for doc in docs:
        buttons.extend(c for c in doc.descendants(control_type="Button") if visible(c))
    if not buttons:
        buttons=[c for c in win.descendants(control_type="Button") if visible(c)]
    top=[c for c in buttons if abs(c.rectangle().mid_point().y-y)<=30 and
         c.rectangle().mid_point().x>win.rectangle().right-180]
    assert top,"Could not identify source-confirmed Settings header button"
    click(max(top,key=lambda c:c.rectangle().mid_point().x))
    def switch():
        for c in win.descendants():
            if c.element_info.name.strip()!="Fast playlist analysis":
                continue
            try:
                c.iface_toggle.CurrentToggleState
                return c
            except Exception:
                continue
        return None
    c=wait(switch,"Fast playlist analysis actual UIA toggle",45)
    with contextlib.suppress(Exception):
        c.iface_scroll_item.ScrollIntoView()
    before=c.iface_toggle.CurrentToggleState
    if change:
        assert before==0,before
        # Physical click can be lost while the hosted runner's desktop changes
        # focus; prefer the real UIA Toggle pattern, then conditionally retry
        # through the input route only if the observed state is still off.
        for attempt in range(4):
            c=switch()
            if c.iface_toggle.CurrentToggleState==1:
                break
            try:
                if attempt%2==0:
                    c.iface_toggle.Toggle()
                else:
                    c.set_focus()
                    c.click_input()
            except Exception:
                pass
            time.sleep(2)
    wait(lambda:switch() and switch().iface_toggle.CurrentToggleState==1,"persisted Fast playlist analysis selected",20)
    print("Actual UIA setting on",flush=True)
    # Configure real app close only once, and require it remains configured.
    # This control is next to the source-confirmed label, not aria-labeled.
    if change:
        label=control(win,"Minimize to tray on close")
        with contextlib.suppress(Exception):
            label.iface_scroll_item.ScrollIntoView()
        def close_switch():
            y=label.rectangle().mid_point().y
            candidates=[]
            for item in win.descendants(control_type="Button"):
                try:
                    state=item.iface_toggle.CurrentToggleState
                    r=item.rectangle()
                    if abs(r.mid_point().y-y)<15 and r.left>label.rectangle().right:
                        candidates.append(item)
                except Exception:
                    pass
            return max(candidates,key=lambda c:c.rectangle().left) if candidates else None
        c=wait(close_switch,"actual minimize to tray switch",20)
        assert c.iface_toggle.CurrentToggleState==1
        # Toggle via native accessibility pattern even if offscreen.
        c.iface_toggle.Toggle()
        wait(lambda:close_switch() and close_switch().iface_toggle.CurrentToggleState==0,
             "minimize to tray disabled",20)
        print("Actual UIA minimize-to-tray switch disabled",flush=True)
    time.sleep(12)

def seed_db(db,existing,existing_hash):
    # Fixture setup only, via genuine schema7 DB created by stock app. The
    # stock app changes download mark through real UI/IPC before upgrading.
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA user_version").fetchone()==(7,)
        now=int(time.time()*1000)
        con.execute("insert into tasks(id,url,title,status,output_file,created_at,params_json) values(?,?,?,?,?,?,?)",
                    (TASK,URL,"Prior download fixture","completed",str(existing),now,"{}"))
        con.execute("insert into parse_history(url,title,accessed_at) values(?,?,?)",(URL,TITLE,now))
    seed_channel(db,7)
    assert_storage(db,existing,existing_hash)

def archive_sql(db,expected):
    with sqlite3.connect(db,timeout=5) as con:
        assert con.execute("PRAGMA user_version").fetchone()==(7,)
        return dict(con.execute("SELECT id,manually_downloaded FROM channel_videos WHERE channel_id=?",(CHANNEL,)))==expected

def open_streams(win, marked=False):
    action(win,"Tools",{"Button"})
    action(win,"Channel Video Archive")
    control(win,"Synthetic channel")
    action(win,"Live Streams")
    row=control(win,"stream Manually marked as downloaded" if marked else "stream")
    return row

def mark_via_uia(win,db,mark):
    row=open_streams(win,marked=not mark)
    if mark:
        initial={"fixture-video":0,"fixture-short":0,"fixture-stream":0}
        assert archive_sql(db,initial)
        # Exactly one visible stream; choose row checkbox nearest row title.
        y=row.rectangle().mid_point().y
        x=row.rectangle().left
        checks=[c for c in win.descendants(control_type="CheckBox") if visible(c) and
                abs(c.rectangle().mid_point().y-y)<=60 and c.rectangle().mid_point().x<x]
        assert checks,"No actual archive selection checkbox near stream row"
        chk=min(checks,key=lambda c:abs(c.rectangle().mid_point().y-y))
        try:
            chk.iface_toggle.Toggle()
        except Exception:
            chk.click_input()
        action(win,"Mark as Downloaded",{"Button"})
        wait(lambda:archive_sql(db,{"fixture-video":0,"fixture-short":0,"fixture-stream":1}),
             "actual UI mark committed to database",25)
    else:
        assert archive_sql(db,{"fixture-video":0,"fixture-short":0,"fixture-stream":1})
    control(win,"Manually marked as downloaded",timeout=30,enabled=False)
    print("Actual UIA archive indicator and independent SQLite mark verified",flush=True)

def install(nsis,directory):
    run(nsis,"/S","/D="+str(directory),timeout=240)
    executable=directory/"yt-dlp-gui.exe"
    wait(lambda:executable.is_file(),"NSIS executable installed")
    with executable.open("rb") as f:
        assert f.read(2)==b"MZ"
        f.seek(0x3c)
        i=struct.unpack("<I",f.read(4))[0]
        f.seek(i)
        assert f.read(4)==b"PE\0\0" and struct.unpack("<H",f.read(2))[0]==0x8664
    return executable

def main():
    assert os.environ["GITHUB_REPOSITORY"]=="imsyy/yt-dlp-gui" and os.environ["RUNNER_OS"]=="Windows"
    report=get_report()
    name=f"YDL.GUI_{VERSION}_x64-setup.exe"
    assert report["updater_selectors"]["windows-x86_64-nsis"]==name
    candidate=candidate_asset(report,name,"*.exe")
    assert sha256(candidate)==report["ci_package_matches"][name]["sha256"]
    with tempfile.TemporaryDirectory(prefix="ydl-v140-windows-",dir=os.environ["RUNNER_TEMP"],ignore_cleanup_errors=True) as td:
        root=pathlib.Path(td)
        install_dir=root/"installation"
        stock=root/f"YDL.GUI_{OLD}_x64-setup.exe"
        fetch_stock(stock.name,stock,"nsis")
        db=pathlib.Path(os.environ["APPDATA"])/"com.imsyy.yt-dlp-gui"/"app.db"
        assert not db.exists(),"unexpected existing app profile on CI runner"
        env=os.environ.copy()
        # Use normal persistent app WebView profile; test only the local port.
        env.update(WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={PORT}",
                   NO_PROXY="127.0.0.1,localhost,::1")
        existing=root/"prior-download.mp4"
        existing.write_bytes(b"disposable prior download fixture")
        existing_hash=sha256(existing)
        app=install(stock,install_dir)
        modes=[]
        seeded_native=False
        with windows_session(app,env,OLD) as (win,client):
            wait(db.is_file,"actual stock app database")
            if client:
                seed_profile(client.js,client.invoke,db,existing,existing_hash,7)
                mark_stock_archive(client.invoke)
                seeded_native=True
                modes.append("stock-CDP+UIA")
            else:
                settings_uia(win,OLD,change=True)
                modes.append("stock-UIA")
            time.sleep(3)
        if not seeded_native:
            # Reopen stock before updating: proves old settings actually reached
            # persistent storage, independently of the candidate's installer.
            with windows_session(app,env,OLD) as (win,client):
                if client:
                    settings(client.js,True)
                else:
                    settings_uia(win,OLD)
                print("Stock version settings persisted through normal relaunch",flush=True)
            seed_db(db,existing,existing_hash)
            with windows_session(app,env,OLD) as (win,client):
                if client:
                    settings(client.js,True)
                    mark_stock_archive(client.invoke)
                else:
                    settings_uia(win,OLD)
                    mark_via_uia(win,db,True)
        assert_storage(db,existing,existing_hash)
        assert_schema7(db)
        assert install(candidate,install_dir)==app
        with windows_session(app,env,VERSION) as (win,client):
            if client:
                settings(client.js,True)
                assert_existing(client.invoke,existing,existing_hash)
                assert_archive_marked(client.invoke)
                modes.append("candidate-CDP+UIA")
            else:
                settings_uia(win,VERSION)
                assert_storage(db,existing,existing_hash)
                mark_via_uia(win,db,False)
                modes.append("candidate-UIA")
            time.sleep(3)
        assert_storage(db,existing,existing_hash)
        assert_schema7(db)
        with windows_session(app,env,VERSION) as (win,client):
            if client:
                settings(client.js,True)
                assert_existing(client.invoke,existing,existing_hash)
                assert_archive_marked(client.invoke)
                modes.append("relaunch-CDP+UIA")
            else:
                settings_uia(win,VERSION)
                assert_storage(db,existing,existing_hash)
                mark_via_uia(win,db,False)
                modes.append("relaunch-UIA")
        assert_storage(db,existing,existing_hash)
        assert_schema7(db)
        write_report(report,"verification/windows-x64-nsis-upgrade.json",{
            "candidate_sha256":sha256(candidate),"stock_sha256":sha256(stock),"actual_version":VERSION,
            "same_install_path":True,"prior_setting_history_task_file_preserved":True,
            "schema7_archive_preserved":True,"manual_mark_relaunch_persisted":True,
            "candidate_relaunch":True,"prior_download_sha256":existing_hash,
            "verification_modes":modes,
            "method":"native Windows x64 silent NSIS cover installation, actual WebView2 UIA/IPC and independent SQLite; normal application exit; bounded process-tree cleanup on failure; not live updater"})

if __name__=="__main__":
    main()
