"""Native, test-key-only Debian updater smoke, with isolated XDG profile."""
import contextlib
import functools
import hashlib
import http.server
import json
import os
import pathlib
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

OLD="1.1.2"
NEW="1.1.3"
PORT=47654
URL="https://example.invalid/arm64-upgrade-fixture"
TITLE="ARM64 upgrade history"
TASK="arm64-upgrade-task"
CHANNEL="arm64-upgrade-channel"

def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)

def sha256(path):
    h=hashlib.sha256()
    with pathlib.Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()

def wait(fn, label, seconds=60):
    until = time.monotonic() + seconds
    error = None
    while time.monotonic() < until:
        try:
            result = fn()
            if result:
                return result
        except Exception as err:
            error = err
        time.sleep(1)
    raise RuntimeError(f"Timed out: {label}") from error

def request(method, path, payload=None, timeout=160):
    req = urllib.request.Request(
        "http://127.0.0.1:4444" + path, method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.load(res)["value"]

@contextlib.contextmanager
def session(name, application, env, root, version):
    log = (root / (name + ".log")).open("w+")
    proc = subprocess.Popen(["tauri-driver"], env=env, stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True)
    sid = None
    try:
        def ready():
            assert proc.poll() is None, "driver exited"
            return request("GET", "/status", timeout=4)
        wait(ready, "native driver ready")
        sid = request("POST", "/session", {"capabilities":{"alwaysMatch":{
            "browserName":"wry", "tauri:options":{"application":str(application)}}}})["sessionId"]
        base = "/session/" + sid
        request("POST", base+"/timeouts", {"script":150000})
        def js(script, args=None):
            return request("POST", base+"/execute/sync", {"script":script, "args":args or []})
        def invoke(command, args=None):
            result = request("POST", base+"/execute/async", {"script":
                "const [cmd,args,done]=arguments; window.__TAURI_INTERNALS__.invoke(cmd,args).then(v=>done({ok:true,v}),e=>done({ok:false,e:String(e)}));",
                "args":[command,args or {}]})
            if not result["ok"]:
                raise RuntimeError(f"{command}: {result['e']}")
            return result["v"]
        wait(lambda: js("return !!window.__TAURI_INTERNALS__ && document.readyState === 'complete';"), "GUI ready")
        wait(lambda: js("return document.querySelector('.logo-version')?.textContent?.trim();") == "v"+version,
             "actual visible app version v"+version)
        assert invoke("plugin:app|version") == version
        # Same settling time as the established #132 IPC smoke.
        time.sleep(4)
        print(name, "visible and native version", version, flush=True)
        yield js, invoke
    finally:
        if sid:
            with contextlib.suppress(Exception):
                request("DELETE", "/session/"+sid, timeout=20)
        # Only the private driver's new process group, not any other apps.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)
        log.seek(0)
        print(log.read()[-10000:], flush=True)
        log.close()


def settings(js, expected, change=False):
    # The real settings button and switch are source-verified at v1.1.1/v1.1.2.
    if not js("return location.pathname === '/settings';"):
        assert js("""const b=Array.from(document.querySelectorAll('.header-side-right button')).at(-1);
            if (!b) return false; b.click(); return true;""")
    selector = '[aria-describedby="fast-playlist-analysis-hint"]'
    wait(lambda: js("return location.pathname==='/settings' && !!document.querySelector(arguments[0]);", [selector]),
         "download options settings switch")
    before = js("return document.querySelector(arguments[0]).getAttribute('aria-checked');", [selector])
    if change:
        assert before == "false", before
        assert js("document.querySelector(arguments[0]).click(); return true;", [selector])
    wait(lambda: js("return document.querySelector(arguments[0]).getAttribute('aria-checked');",[selector]) == ("true" if expected else "false"),
         "real switch state")
    wait(lambda: js("const s=localStorage.getItem('setting');return s && JSON.parse(s).fastPlaylistAnalysis;",[]) is expected,
         "persisted setting")
    print("Fast playlist analysis real switch and persisted preference:", expected, flush=True)


def assert_existing(invoke, existing, existing_hash):
    health = invoke("db_health_check")
    assert health["healthy"] and {"tasks", "parse_history"}.issubset(health["tables"]), health
    history = [row for row in invoke("db_get_history") if row["url"] == URL]
    assert len(history) == 1 and history[0]["title"] == TITLE, history
    tasks = [row for row in invoke("db_get_tasks") if row["id"] == TASK]
    assert len(tasks) == 1 and tasks[0]["status"] == "completed" and tasks[0]["outputFile"] == str(existing), tasks
    assert sha256(existing) == existing_hash

def assert_storage(db, existing, existing_hash):
    assert db.is_file(), db
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert con.execute("SELECT title FROM parse_history WHERE url=?", (URL,)).fetchall() == [(TITLE,)]
        assert con.execute("SELECT status,output_file FROM tasks WHERE id=?", (TASK,)).fetchall() == [("completed", str(existing))]
    assert sha256(existing) == existing_hash


def installed_version():
    return subprocess.check_output(["dpkg-query","-W","-f=${Version}","ydl-gui"],text=True).strip()

def download(invoke, js, update):
    channel=js("return '__CHANNEL__:'+window.__TAURI_INTERNALS__.transformCallback(()=>{});")
    assert isinstance(channel,str) and channel.startswith("__CHANNEL__:")
    return invoke("plugin:updater|download",{"rid":update["rid"],"onEvent":channel,"timeout":60000})

def seed_channel(db):
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA user_version").fetchone()==(6,)
        con.execute("INSERT INTO channels(id,url,title,created_at) VALUES(?,?,?,?)",
                    (CHANNEL,"https://example.invalid/channel","Synthetic channel",1000))
        for kind in ("video","short","stream"):
            con.execute("""INSERT INTO channel_videos(id,channel_id,video_id,url,title,content_type,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        ("fixture-"+kind,CHANNEL,kind,f"https://example.invalid/{kind}",kind,kind,1000))

def archive(invoke):
    rows=invoke("channel_get_videos",{"query":{"channelId":CHANNEL,"page":1,"pageSize":100}})["items"]
    assert {r["contentType"] for r in rows}=={"video","short","stream"},rows
    return {r["id"]:r["manuallyDownloaded"] for r in rows}

def main():
    assert os.uname().machine=="aarch64"
    old=pathlib.Path(sys.argv[1]).resolve()
    new=pathlib.Path(sys.argv[2]).resolve()
    signature=pathlib.Path(str(new)+".sig").read_text()
    assert signature
    assert subprocess.check_output(["dpkg-deb","-f",str(old),"Architecture"],text=True).strip()=="arm64"
    assert subprocess.check_output(["dpkg-deb","-f",str(new),"Architecture"],text=True).strip()=="arm64"
    assert installed_version()==OLD
    with tempfile.TemporaryDirectory(prefix="ydl-arm64-updater-") as td:
        root=pathlib.Path(td)
        profile=root/"profile"
        profile.mkdir()
        env=os.environ.copy()
        env.update(XDG_CONFIG_HOME=str(profile/"config"), XDG_DATA_HOME=str(profile/"data"),
                   XDG_CACHE_HOME=str(profile/"cache"), XDG_STATE_HOME=str(profile/"state"),
                   WEBKIT_DISABLE_COMPOSITING_MODE="1")
        # This is a headless runner, so simulate unavailable graphical privilege
        # frontends. The updater's unmodified final sudo/dpkg path actually
        # installs the candidate; no sudo or dpkg stub, no GUI prompt claim.
        headless=root/"headless"
        headless.mkdir()
        for name in ("pkexec","zenity","kdialog"):
            shim=headless/name
            shim.write_text("#!/bin/sh\nexit 1\n")
            shim.chmod(0o755)
        env["PATH"]=str(headless)+":"+env["PATH"]
        run("sudo","-n","true")
        appdata=profile/"data"/"com.imsyy.yt-dlp-gui"
        db=appdata/"app.db"
        existing=root/"existing-download.mp4"
        existing.write_bytes(b"disposable prior download fixture")
        existing_hash=sha256(existing)
        web=root/"web"
        web.mkdir()
        shutil.copy2(new,web/"valid.deb")
        shutil.copy2(new,web/"invalid.deb")
        with (web/"invalid.deb").open("ab") as f:
            f.write(b"tampered after signing")
        assert sha256(web/"valid.deb")==sha256(new) != sha256(web/"invalid.deb")
        routes=[]
        class Handler(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                routes.append(self.path)
                super().do_GET()
        server=http.server.ThreadingHTTPServer(("127.0.0.1",PORT),functools.partial(Handler,directory=web))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        def manifest(version, file, generic=None):
            base=f"http://127.0.0.1:{PORT}"
            data={"version":version,"notes":"Isolated native updater test",
                  "pub_date":"2026-12-25T00:00:00Z","platforms":{
                   "linux-aarch64-deb":{"url":f"{base}/{file}","signature":signature},
                   "linux-aarch64":{"url":f"{base}/{generic or file}","signature":signature}}}
            temp=web/"latest.tmp"
            temp.write_text(json.dumps(data))
            temp.replace(web/"latest.json")
        manifest(OLD,"valid.deb")
        app=pathlib.Path(shutil.which("yt-dlp-gui"))
        try:
            with session("old-schema6",app,env,root,OLD) as (js,invoke):
                settings(js,True,change=True)
                invoke("db_add_history",{"url":URL,"title":TITLE})
                invoke("db_upsert_task",{"task":{"id":TASK,"url":URL,"title":"Prior download fixture",
                    "status":"completed","percent":100.0,"fileSizeBytes":existing.stat().st_size,
                    "outputFile":str(existing),"createdAt":int(time.time()*1000),
                    "params":{"url":URL,"downloadDir":str(root),"downloadMode":"default"}}})
                assert_existing(invoke,existing,existing_hash)
                seed_channel(db)
                assert len(invoke("channel_get_videos",{"query":{"channelId":CHANNEL,"page":1,"pageSize":100}})["items"])==3
                manifest(NEW,"invalid.deb","generic-must-not-be-used.deb")
                invalid=invoke("plugin:updater|check",{"timeout":30000})
                assert invalid["currentVersion"]==OLD and invalid["version"]==NEW
                try:
                    download(invoke,js,invalid)
                except RuntimeError as error:
                    assert "signature" in str(error).lower() or "verification" in str(error).lower(),str(error)
                    print("Tampered package rejected by updater signature verification",str(error),flush=True)
                else:
                    raise AssertionError("Tampered update accepted")
                assert "/invalid.deb" in routes and "/generic-must-not-be-used.deb" not in routes
                assert installed_version()==OLD
                assert_existing(invoke,existing,existing_hash)
                manifest(NEW,"valid.deb","generic-must-not-be-used.deb")
                update=invoke("plugin:updater|check",{"timeout":30000})
                assert update["version"]==NEW
                data_rid=download(invoke,js,update)
                assert isinstance(data_rid,int)
                assert "/valid.deb" in routes and "/generic-must-not-be-used.deb" not in routes
                invoke("plugin:updater|install",{"updateRid":update["rid"],"bytesRid":data_rid})
                assert installed_version()==NEW
                assert_existing(invoke,existing,existing_hash)
                print("Real native updater installed the signed candidate via sudo/dpkg",flush=True)
                time.sleep(2)
            assert_storage(db,existing,existing_hash)
            # Publish a correctly aliased local manifest, as tauri-action would.
            manifest(NEW,"valid.deb")
            with session("updated-schema7",app,env,root,NEW) as (js,invoke):
                settings(js,True)
                assert_existing(invoke,existing,existing_hash)
                assert archive(invoke)=={"fixture-video":False,"fixture-short":False,"fixture-stream":False}
                invoke("channel_set_videos_downloaded",{"channelId":CHANNEL,"recordIds":["fixture-stream"],"downloaded":True})
                assert archive(invoke)=={"fixture-video":False,"fixture-short":False,"fixture-stream":True}
                time.sleep(2)
            with session("relaunch-schema7",app,env,root,NEW) as (js,invoke):
                settings(js,True)
                assert_existing(invoke,existing,existing_hash)
                assert archive(invoke)=={"fixture-video":False,"fixture-short":False,"fixture-stream":True}
            assert_storage(db,existing,existing_hash)
            with sqlite3.connect(db) as con:
                assert con.execute("PRAGMA user_version").fetchone()==(7,)
        finally:
            server.shutdown()
            server.server_close()
        result={"baseline_version":OLD,"candidate_version":NEW,
                "baseline_deb_sha256":sha256(old),"candidate_deb_sha256":sha256(new),
                "candidate_signature_sha256":sha256(str(new)+".sig"),
                "tampered_payload_rejected":True,"installer_specific_selector_preferred":True,
                "real_sudo_dpkg_install":True,"settings_history_task_file_preserved":True,
                "schema6_to7_archive_preserved":True,"manual_mark_relaunch_persisted":True,
                "scope":"Test-only updater key and localhost endpoint, graphical authentication unavailable; real native sudo/dpkg fallback, no production signing or tag."}
        pathlib.Path("arm64-signed-upgrade-report.json").write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result,indent=2),flush=True)

if __name__=="__main__":
    main()
