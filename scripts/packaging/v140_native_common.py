"""Shared native formal-draft smoke helpers, adapted from verified v1.3.0 harness."""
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

VERSION="1.4.0"
OLD="1.3.0"
URL="https://example.invalid/ydl-v140-upgrade-fixture"
TITLE="v140 verified history"
TASK="v140 verified task"
CHANNEL="v140-upgrade-channel"
STOCK_HASHES={
    "AppImage":"657971d992a0ae2f45a868b81e0d4a1e5e785968e80f12ac3e0dc29f32901a41",
    "deb-amd64":"4a6f5c0a860cb6b776680a45875810b7f874322f369147eebbebae519e126af4",
    "deb-arm64":"b17c6d077cf7a2a3fa659f98e53561ccc8176978d689c2bceeac5cc1660f582e",
    "nsis":"1ffeca8cc0c2fbff429c8edb43a24322474613e4113c5d61063a57e89658631a",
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

PRESET = "Native test preset"
PRESET_FILENAME = "preset-%(id)s.%(ext)s"

def seed_download_directory(js, directory):
    # Disposable stock profile: seed a folder so the ordinary native dialog need not be automated.
    assert js("""const s=JSON.parse(localStorage.getItem('setting'));
        s.downloadDir=arguments[0];localStorage.setItem('setting',JSON.stringify(s));
        return JSON.parse(localStorage.getItem('setting')).downloadDir;""", [str(directory)]) == str(directory)


def click_text(js, scope, text, selector="button"):
    return js("""const [scope,selector,text]=arguments;
        const root=document.querySelector(scope);if(!root)return false;
        const el=Array.from(root.querySelectorAll(selector)).find(e=>e.getClientRects().length &&
          e.textContent.trim()===text && !e.disabled);
        if(!el)return false;el.click();return true;""",[scope,selector,text])


def fill_input(js, selector, value):
    assert js("""const e=document.querySelector(arguments[0]);
        if (!e || e.disabled) return false;
        e.focus();e.value=arguments[1];e.dispatchEvent(new Event('input',{bubbles:true}));return true;""",[selector,value])


def persisted_preset(js, directory):
    s=js("return JSON.parse(localStorage.getItem('setting'));")
    preset=next((p for p in s.get('quickPresets',[]) if p['name']==PRESET),None)
    if not preset:return None
    assert s['quickPresetId']==preset['id']
    opt=preset['options']
    assert opt['downloadDir']==str(directory) and opt['outputTemplate']==PRESET_FILENAME
    assert opt['quickMaxHeight']==360 and opt['quickDownloadMode']=='default'
    assert s['downloadDir']==str(directory) and s['outputTemplate']!=PRESET_FILENAME
    return preset['id']


def native_preset_batch(js, invoke, directory, urls):
    # Real packaged Vue controls and actual native IPC against our loopback synthetic DASH files.
    assert js("return JSON.parse(localStorage.getItem('setting')).downloadDir;")==str(directory)
    assert js("document.querySelector('.logo').click();return true;")
    wait(lambda: js("return !!document.querySelector('.home-page');"),"home view")
    assert js("""const icon=document.querySelector('.behavior-tabs [aria-label="Download immediately with default options"]');
        if(!icon)return false;const tab=icon.closest('.n-tabs-tab');if(!tab)return false;tab.click();return true;""")
    wait(lambda: js("""const e=document.querySelector('[aria-label="Quick download settings"]');return !!e && e.getClientRects().length>0;"""),"quick settings button")
    assert js("document.querySelector('[aria-label=\"Quick download settings\"]').click();return true;")
    name_selector='input[aria-label="Preset name"]'
    wait(lambda: js("return !!document.querySelector(arguments[0]);",[name_selector]),"native template editor")
    fill_input(js,name_selector,PRESET)
    wait(lambda: click_text(js,".n-modal","Save As"),"save named template")
    wait(lambda: js("""const s=JSON.parse(localStorage.getItem('setting'));
        return s.quickPresets?.some(p=>p.name===arguments[0]);""",[PRESET]),"persist named template")
    assert js("""const label=Array.from(document.querySelectorAll('.n-modal .option-label')).find(x=>x.textContent.trim()==='Maximum quality');
        const e=label?.parentElement.querySelector('.n-base-selection');if(!e)return false;e.click();return true;""")
    wait(lambda: click_text(js,"body","360p",".n-base-select-option"),"choose capped quality")
    assert js("""const label=Array.from(document.querySelectorAll('.n-modal span')).find(x=>x.textContent.trim()==='Filename');
        const input=label?.parentElement.querySelector('input');if(!input)return false;
        input.focus();input.value=arguments[0];input.dispatchEvent(new Event('input',{bubbles:true}));return true;""",[PRESET_FILENAME])
    preset_id=wait(lambda:persisted_preset(js,directory),"persist actual preset settings")
    assert click_text(js,".n-modal","Save")
    wait(lambda: js("return !document.querySelector('input[aria-label=\"Preset name\"]')?.getClientRects().length;"),"settings modal closed")
    wait(lambda:click_text(js,".home-page","Batch"),"batch mode")
    # Vue keeps the outgoing Single panel during the mode-fade transition.
    # The sentinel URL is still in that input: never submit its Download button.
    textarea=".input-stage.is-batch .input-panel textarea"
    wait(lambda:js("""const stage=document.querySelector('.input-stage.is-batch');
        const panels=stage?.querySelectorAll('.input-panel');
        return panels?.length===1 && !!panels[0].querySelector('textarea');"""),"batch panel settled")
    input_text="\n".join(urls)
    fill_input(js,textarea,input_text)
    wait(lambda:js("""const input=document.querySelector(arguments[0]);
        const panel=input?.closest('.input-panel');
        if(!panel || input.value!==arguments[1] || input.disabled)return false;
        const button=Array.from(panel.querySelectorAll('.submit-row button')).find(e=>
            e.getClientRects().length && !e.disabled && e.textContent.trim()==='Download');
        if(!button)return false;button.click();return true;""",[textarea,input_text]),"submit actual batch")
    last_status=None
    def completed():
        nonlocal last_status
        tasks=[t for t in invoke("db_get_tasks") if t["url"] in urls]
        status=[(t["url"],t["status"],t.get("error") or t.get("errorMessage")) for t in tasks]
        if status!=last_status:
            print("Synthetic preset task statuses",status,flush=True)
            last_status=status
        return tasks if len(tasks)==2 and all(t["status"]=="completed" for t in tasks) else False
    try:
        tasks=wait(completed,"both named preset downloads completed",180)
    except Exception:
        print("Batch route/panel state",js("""return {route:location.hash,panels:
            Array.from(document.querySelectorAll('.input-panel')).map(p=>({
                textarea:!!p.querySelector('textarea'),buttons:Array.from(p.querySelectorAll('.submit-row button')).map(b=>({text:b.textContent.trim(),disabled:b.disabled}))
            }))};"""),flush=True)
        print("Fixture task statuses",[(t['url'],t['status'],t.get('error') or t.get('errorMessage')) for t in invoke("db_get_tasks") if t['url'] in urls],flush=True)
        raise
    results={}
    for task in tasks:
        assert not task["id"].startswith("prepare_")
        params=task["params"]
        assert params["downloadDir"]==str(directory) and params["outputTemplate"]==PRESET_FILENAME
        assert params["maxVideoResolution"]==360 and params["noPlaylist"] is True
        assert params["videoFormat"] and params["audioFormat"]
        output=pathlib.Path(task["outputFile"])
        assert output.parent==directory and output.name.startswith("preset-")
        p=run("/usr/bin/ffprobe","-v","error","-show_entries","stream=codec_type,width,height","-of","json",output,capture_output=True,text=True)
        streams=json.loads(p.stdout)["streams"]
        assert {s["codec_type"] for s in streams}=={"video","audio"}
        assert all(min(s["width"],s["height"])<=360 for s in streams if s["codec_type"]=="video")
        results[str(output)]={"sha256":sha256(output),"task_id":task["id"],"url":task["url"]}
    assert len(results)==2 and {r['url'] for r in results.values()}==set(urls)
    return {"preset_id":preset_id,"outputs":results}


def assert_native_preset_relaunch(js, invoke, directory, result):
    assert persisted_preset(js,directory)==result["preset_id"]
    tasks=invoke("db_get_tasks")
    for file,e in result["outputs"].items():
        assert sha256(pathlib.Path(file))==e["sha256"]
        existing=[t for t in tasks if t['id']==e['task_id']]
        assert len(existing)==1 and existing[0]["status"]=="completed" and existing[0]["outputFile"]==file
    return True

LEGACY_PREP_ID="prepare_legacy_fixture"
LEGACY_DL_ID="dl_legacy_fixture"
LEGACY_PREP_TITLE="Interrupted preparation fixture"


def seed_interrupted_stock(invoke, prep_url, ready_url, directory):
    # Seed the exact two stock row shapes via v1.3.0's actual DB command, in a disposable profile.
    base={"downloadDir":str(directory),"downloadMode":"default","videoFormat":None,
          "audioFormat":None,"outputTemplate":None,"cookieFile":None,"cookieBrowser":None,
          "proxy":None,"customArgs":None,"ffmpegArgs":None,"subtitles":[],"noPlaylist":False}
    for row_id,url,title,status,params in [
        (LEGACY_PREP_ID,prep_url,LEGACY_PREP_TITLE,"preparing",base),
        (LEGACY_DL_ID,ready_url,"Interrupted analyzed fixture","downloading",{**base,
            "videoFormat":"0","audioFormat":"1","videoHasAudio":False,
            "outputTemplate":"legacy.%(ext)s","noPlaylist":True})]:
        invoke("db_upsert_task",{"task":{"id":row_id,"url":url,"title":title,"status":status,
            "createdAt":int(time.time()*1000),"params":{**params,"url":url}}})
    rows={r['id']:r for r in invoke("db_get_tasks")}
    assert rows[LEGACY_PREP_ID]['status']=="preparing" and rows[LEGACY_DL_ID]['status']=="downloading"


def verify_interrupted_retry(js,invoke,prep_url,ready_url,directory,requests_seen):
    rows={r['id']:r for r in invoke("db_get_tasks")}
    assert rows[LEGACY_PREP_ID]['status']==rows[LEGACY_DL_ID]['status']=="error"
    assert rows[LEGACY_PREP_ID]['params']['videoFormat'] is None and rows[LEGACY_PREP_ID]['params']['outputTemplate'] is None
    wait(lambda:click_text(js,".header-nav","Downloads"),"open downloads")
    wait(lambda:click_text(js,".downloads-page","Retry All"),"mixed retry all")
    wait(lambda:click_text(js,".n-dialog","Retry All"),"confirm mixed retry all")
    def completed():
        rows=invoke("db_get_tasks")
        ready=[r for r in rows if r['url']==ready_url]
        prep=[r for r in rows if r['url']==prep_url]
        assert len(prep)==1 and prep[0]['id']==LEGACY_PREP_ID and prep[0]['status']=="error"
        if len(ready)==1 and ready[0]['id']!=LEGACY_DL_ID and ready[0]['status']=="completed":return ready[0]
        return False
    task=wait(completed,"only analyzed stock task retried",120)
    params=task['params'];assert params['downloadDir']==str(directory) and params['outputTemplate']=="legacy.%(ext)s"
    assert params['videoFormat']=="0" and params['audioFormat']=="1"
    file=pathlib.Path(task['outputFile']);assert file==directory/"legacy.mp4" and file.is_file()
    assert js("""const card=Array.from(document.querySelectorAll('.task-card')).find(e=>e.querySelector('.task-title')?.textContent.trim()===arguments[0]);
        const button=card?.querySelector('button[aria-label="Parse"]');if(!button)return false;button.click();return true;""",[LEGACY_PREP_TITLE])
    wait(lambda:js("return document.querySelector('.input-panel input')?.value;" )==prep_url,"preparation URL prefilled in Home")
    time.sleep(3)
    assert not any('/never-prepare.mpd' in path for path in requests_seen)
    assert completed()['id']==task['id']
    return {"seeded_stock_rows":True,"only_analyzed_retried":True,"prefill_no_analysis":True,
            "output_sha256":sha256(file),"replacement_id":task['id']}
