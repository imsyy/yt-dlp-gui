"""Disposable Windows x64 NSIS cover-upgrade smoke via actual WebView2 CDP."""
import contextlib
import json
import os
import pathlib
import struct
import subprocess
import tempfile
import time
import urllib.request
import websocket
from v120_native_common import *

PORT=47656

class CDP:
    def __init__(self,url):
        self.ws=websocket.create_connection(url,timeout=120,suppress_origin=True)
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
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list",timeout=2) as response:
        pages=json.load(response)
    for page in pages:
        if page.get("type")=="page" and page.get("webSocketDebuggerUrl"):
            return page["webSocketDebuggerUrl"]
    return None

@contextlib.contextmanager
def windows_session(app,env,version):
    # All process and user-data state belongs to the disposable CI runner.
    assert not port_alive(), "unexpected preexisting debugger"
    proc=subprocess.Popen([str(app)],env=env)
    client=None
    try:
        url=wait(app_page,"native WebView2 CDP endpoint",90)
        client=CDP(url)
        wait(lambda:client.js("return !!window.__TAURI_INTERNALS__ && document.readyState==='complete';"),"native ready")
        wait(lambda:client.js("return document.querySelector('.logo-version')?.textContent.trim();")=="v"+version,
             "visible native version "+version)
        assert client.invoke("plugin:app|version")==version
        print("Actual Windows GUI and native version",version,flush=True)
        time.sleep(4)
        yield client.js,client.invoke
    finally:
        if client:
            # Ask the actual application to exit, rather than closing a browser shell.
            with contextlib.suppress(Exception):
                client.invoke("plugin:process|exit",{"code":0})
            with contextlib.suppress(Exception):
                client.close()
        try:
            proc.wait(timeout=25)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=10)
            raise AssertionError("Native application failed to exit cleanly")
        wait(lambda:not port_alive(),"debugger released",30)

def port_alive():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version",timeout=2):
            return True
    except Exception:
        return False

def install(nsis, directory):
    # /D must be last for NSIS; Windows runner has a private install directory.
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
    with tempfile.TemporaryDirectory(prefix="ydl-v120-windows-") as td:
        root=pathlib.Path(td)
        install_dir=root/"installation"
        install_dir.mkdir()
        stock=root/f"YDL.GUI_{OLD}_x64-setup.exe"
        fetch_stock(stock.name,stock,"nsis")
        # GitHub creates a clean runner per job; do not touch unrelated profiles.
        db=pathlib.Path(os.environ["APPDATA"])/"com.imsyy.yt-dlp-gui"/"app.db"
        assert not db.exists(),"unexpected existing app profile on CI runner"
        env=os.environ.copy()
        env.update(WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={PORT} --remote-debugging-address=127.0.0.1",
                   WEBVIEW2_USER_DATA_FOLDER=str(root/"webview-profile"))
        existing=root/"prior-download.mp4"
        existing.write_bytes(b"disposable prior download fixture")
        existing_hash=sha256(existing)
        app=install(stock,install_dir)
        with windows_session(app,env,OLD) as (js,invoke):
            seed_profile(js,invoke,db,existing,existing_hash,6)
        assert_storage(db,existing,existing_hash)
        assert install(candidate,install_dir)==app
        with windows_session(app,env,VERSION) as (js,invoke):
            settings(js,True)
            assert_existing(invoke,existing,existing_hash)
            mark_after_migration(invoke)
        with windows_session(app,env,VERSION) as (js,invoke):
            settings(js,True)
            assert_existing(invoke,existing,existing_hash)
            assert_archive_marked(invoke)
        assert_storage(db,existing,existing_hash)
        assert_schema7(db)
        write_report(report,"verification/windows-x64-nsis-upgrade.json",{
            "candidate_sha256":sha256(candidate),"stock_sha256":sha256(stock),"actual_version":VERSION,
            "same_install_path":True,"prior_setting_history_task_file_preserved":True,
            "schema6_to7_archive_preserved":True,"manual_mark_relaunch_persisted":True,
            "candidate_relaunch":True,"prior_download_sha256":existing_hash,
            "method":"native Windows x64 silent NSIS cover installation and genuine WebView2 IPC; not live updater"})

if __name__=="__main__":
    main()
