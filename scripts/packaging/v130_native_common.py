"""Shared native formal-draft smoke helpers, adapted from verified v1.2.0 harness."""
import contextlib
import hashlib
import json
import os
import pathlib
import signal
import sqlite3
import subprocess
import time
import urllib.request

VERSION="1.3.0"
OLD="1.2.0"
URL="https://example.invalid/ydl-v130-upgrade-fixture"
TITLE="v130 verified history"
TASK="v130 verified task"
CHANNEL="v130-upgrade-channel"
STOCK_HASHES={
    "AppImage":"ec2a5d41e35b9f3332b520a3d199db1ffb3a241edd69dc231c5ba6fa3bd9df9c",
    "deb-amd64":"93b4f24e4bd1a1b3f59579d31b341e8c353416a029174013ff5c77414e554256",
    "deb-arm64":"2764da526ad16472b6ddd887e8bd7bc45c1f3065eb27e8deab7b580c67bc81a4",
    "nsis":"508c6a235b4df3dcd9f2eea336c0d6014a0b9a31d180391b497f960771a9acfb",
}

def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)

def sha256(path):
    h=hashlib.sha256()
    with pathlib.Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()

def fetch(url, path):
    run("curl", "--fail", "--location", "--silent", "--show-error", "--retry", "2",
        "--connect-timeout", "20", "--max-time", "180", url, "-o", path)
    path.chmod(0o755)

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

def request(method, path, payload=None, timeout=260):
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
        request("POST", base+"/timeouts", {"script":240000})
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

def select(invoke, local, source):
    invoke("set_tool_sources", {"ytdlp":source, "deno":"system", "ffmpeg":"system", "ytdlpLocalPath":str(local)})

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


def seed_channel(db, schema):
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA user_version").fetchone()==(schema,)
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


def select_managed_ffmpeg(js, invoke):
    # Match the actual UI source, rather than directly overriding backend state
    # that the frontend bootstrap/update checks may subsequently reapply.
    if not js("return location.pathname === '/settings';"):
        assert js("""const b=Array.from(document.querySelectorAll('.header-side-right button')).at(-1);
            if (!b) return false; b.click(); return true;""")
    selector = """const row=Array.from(document.querySelectorAll('.tool-row-content')).find(
        r=>r.querySelector('.tool-heading')?.textContent.includes('FFmpeg + FFprobe'));
        const select=row?.querySelector('.source-select .n-base-selection');"""
    wait(lambda: js(selector + "return !!select && !select.classList.contains('n-base-selection--disabled');"),
         "actual settings FFmpeg source control")
    # A fresh profile defaults to system. Select the first item (Built-in),
    # whose position is defined by ToolManager.sourceOptions, then check
    # both persisted frontend source and live backend before downloading.
    assert invoke("get_ffmpeg_status")["source"] == "system"
    assert js(selector+"if (!select) return false; select.click(); return true;")
    options = """const items=Array.from(document.querySelectorAll('.n-base-select-option')).filter(
        o=>o.getClientRects().length>0 && !o.classList.contains('n-base-select-option--disabled'));"""
    wait(lambda: js(options+"return items.length === 2;"), "visible FFmpeg source options")
    assert js(options+"if(items.length !== 2) return false; items[0].click(); return true;")
    wait(lambda: js("const s=localStorage.getItem('setting');return s && JSON.parse(s).ffmpegSource;") == "managed",
         "persisted managed FFmpeg setting")
    wait(lambda: invoke("get_ffmpeg_status")["source"] == "managed", "managed FFmpeg backend source")
    print("Actual settings selection persisted and backend is managed", flush=True)


def get_report():
    report=json.loads(pathlib.Path("verification/report.json").read_text())
    assert report["tag"]=="v"+VERSION and report["tag_sha"]==os.environ["EXPECTED_TAG_SHA"] and report["draft"] is True
    assert report["release_run"]["run_id"]==int(os.environ["EXPECTED_RELEASE_RUN_ID"])
    assert report["release_id"]==int(os.environ["EXPECTED_RELEASE_ID"])
    assert len(report["assets"])==23 and report["signature_count"]==10 and len(report["updater_selectors"])==16
    assert len(report["ci_package_matches"])==9 and len(report["ci_signature_matches"])==1
    return report

def candidate_asset(report, name, pattern):
    paths=[p for p in pathlib.Path("candidate").rglob(pattern) if p.name.replace(" ",".")==name]
    assert len(paths)==1, (name,paths)
    path=paths[0].resolve()
    assert report["assets"][name]["sha256"]==report["ci_package_matches"][name]["sha256"]==sha256(path)
    return path

def fetch_stock(name, path, kind):
    fetch(f"https://github.com/imsyy/yt-dlp-gui/releases/download/v{OLD}/{name}",path)
    assert sha256(path)==STOCK_HASHES[kind], (name,sha256(path))

def seed_profile(js,invoke,db,existing,existing_hash,schema):
    settings(js,True,change=True)
    invoke("db_add_history",{"url":URL,"title":TITLE})
    invoke("db_upsert_task",{"task":{"id":TASK,"url":URL,"title":"Prior download fixture",
        "status":"completed","percent":100.0,"fileSizeBytes":existing.stat().st_size,
        "outputFile":str(existing),"createdAt":int(time.time()*1000),
        "params":{"url":URL,"downloadDir":str(existing.parent),"downloadMode":"default"}}})
    assert_existing(invoke,existing,existing_hash)
    seed_channel(db,schema)
    assert len(invoke("channel_get_videos",{"query":{"channelId":CHANNEL,"page":1,"pageSize":100}})["items"])==3
    time.sleep(2)

def mark_stock_archive(invoke):
    assert archive(invoke)=={"fixture-video":False,"fixture-short":False,"fixture-stream":False}
    invoke("channel_set_videos_downloaded",{"channelId":CHANNEL,"recordIds":["fixture-stream"],"downloaded":True})
    assert_archive_marked(invoke)

def assert_archive_marked(invoke):
    assert archive(invoke)=={"fixture-video":False,"fixture-short":False,"fixture-stream":True}

def assert_schema7(db):
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA user_version").fetchone()==(7,)
        assert con.execute("SELECT id,manually_downloaded FROM channel_videos WHERE channel_id=? ORDER BY id",(CHANNEL,)).fetchall()==[
            ("fixture-short",0),("fixture-stream",1),("fixture-video",0)]

def write_report(report, path, values):
    result={"tag":"v"+VERSION,"tag_sha":report["tag_sha"],"release_id":report["release_id"],
            "release_run_id":report["release_run"]["run_id"],"manifest_sha256":report["manifest_sha256"],**values}
    pathlib.Path(path).write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    print(json.dumps(result,indent=2,sort_keys=True),flush=True)
