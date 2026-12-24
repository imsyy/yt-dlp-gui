"""Disposable real-GUI/IPC smoke of a verified AppImage cover upgrade.

Uses extracted AppRun because hosted runners do not guarantee FUSE. This is a
manual in-place replacement, not the live Tauri updater installation protocol.
"""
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
import stat
import subprocess
import tempfile
import threading
import time
import urllib.request

VERSION = "1.1.2"
SHA = "2eb296ed97dd391f09e74d7679117a643d11edfc"
NAME = "YDL.GUI_1.1.2_amd64.AppImage"
STOCK_HASH = "d81f24f0edebec9138901baca1a97524a24d4dcee1b992778bda6d858b2903cb"
URL = "https://example.invalid/ydl-v112-upgrade-fixture"
TITLE = "verified-v111-history"
TASK = "verified-v111-task"

def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)

def sha256(path):
    with pathlib.Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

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

def request(method, path, payload=None, timeout=90):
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
        request("POST", base+"/timeouts", {"script":60000})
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

def extract(image, runtime):
    # Exact source file is installed at the same user-owned path and name before
    # each launch. Use unmodified bundled AppRun, as in prior validated harness.
    if runtime.exists():
        shutil.rmtree(runtime)
    runtime.mkdir()
    run(image, "--appimage-extract", cwd=runtime, stdout=subprocess.DEVNULL)
    appdir = runtime / "squashfs-root"
    launch = runtime / "launch.sh"
    assert (appdir/"AppRun").exists()
    launch.write_text(f'#!/bin/sh\nexport APPDIR="{appdir}" APPIMAGE="{image}"\nexec "{appdir}/AppRun" "$@"\n')
    launch.chmod(0o755)
    return launch, appdir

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

def main():
    report = json.loads(pathlib.Path("verification/report.json").read_text())
    assert report["tag"] == "v"+VERSION and report["tag_sha"] == SHA and report["draft"] is True
    assert report["release_run"]["run_id"] == 51629590768 and report["signature_count"] == 9 and len(report["assets"]) == 21
    assert report["updater_selectors"]["linux-x86_64-appimage"] == NAME
    candidates = list(pathlib.Path("candidate").rglob("*.AppImage"))
    assert len(candidates) == 1 and candidates[0].name.replace(" ", ".") == NAME
    candidate = candidates[0].resolve()
    candidate_hash = report["assets"][NAME]["sha256"]
    assert candidate_hash == report["ci_package_matches"][NAME]["sha256"] == sha256(candidate)

    with tempfile.TemporaryDirectory(prefix="ydl-v112-smoke-") as td:
        root = pathlib.Path(td)
        root.chmod(0o755)
        install = root / "YDL.GUI.AppImage"
        runtime = root / "runtime"
        fetch("https://github.com/imsyy/yt-dlp-gui/releases/download/v1.1.1/YDL.GUI_1.1.1_amd64.AppImage", install)
        assert sha256(install) == STOCK_HASH
        saved_mode = stat.S_IMODE(install.stat().st_mode)
        assert saved_mode == 0o755 and os.access(install, os.W_OK | os.X_OK)
        launch, _ = extract(install, runtime)
        tools = root / "tools"
        tools.mkdir()
        for asset, name in [("yt-dlp", "yt-dlp-python"), ("yt-dlp_linux", "yt-dlp-standalone")]:
            fetch(f"https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/{asset}", root / name)
        # Proven #132 regression fixture: force host GnuTLS ABI, never modify the app.
        c = root / "abi.c"
        c.write_text("#include <gnutls/crypto.h>\nvoid *ydl_test_symbol(void) { return (void*)gnutls_cipher_encrypt3; }\n")
        abi = root / "abi.so"
        run("cc", "-shared", "-fPIC", c, "-o", abi, "-lgnutls")
        assert "GNUTLS_3_7_7" in subprocess.check_output(["readelf","--version-info",str(abi)], text=True)
        for name in ["ffmpeg", "ffprobe"]:
            tool = tools / name
            tool.write_text(f'#!/bin/sh\nexport LD_PRELOAD="{abi}"\nexec /usr/bin/{name} "$@"\n')
            tool.chmod(0o755)
            run(tool, "-version", stdout=subprocess.DEVNULL)
        media = root / "media"
        media.mkdir()
        # Synthetic one-second video with silence; no external audio/video content.
        run("/usr/bin/ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=160x90:r=10:d=1",
            "-f","lavfi","-i","anullsrc=r=44100:cl=stereo","-map","0:v","-map","1:a","-t","1",
            "-c:v","libx264","-c:a","aac","-f","dash",media/"sample.mpd")
        existing = root / "prior-download.mp4"
        run("/usr/bin/ffmpeg","-v","error","-i",media/"sample.mpd","-c","copy",existing)
        existing_hash = sha256(existing)
        profile = root / "profile"
        profile.mkdir()
        env = os.environ.copy()
        env.update(PATH=str(tools)+":"+env["PATH"], XDG_CONFIG_HOME=str(profile/"config"),
                   XDG_DATA_HOME=str(profile/"data"), XDG_CACHE_HOME=str(profile/"cache"),
                   XDG_STATE_HOME=str(profile/"state"), WEBKIT_DISABLE_COMPOSITING_MODE="1")
        appdata = profile/"data"/"com.imsyy.yt-dlp-gui"
        appdata.mkdir(parents=True)
        shutil.copy2(root/"yt-dlp-standalone",appdata/"yt-dlp")
        db = appdata / "app.db"
        server = http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(http.server.SimpleHTTPRequestHandler,directory=media))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        mux_url = f"http://127.0.0.1:{server.server_port}/sample.mpd"
        try:
            with session("stock", launch, env, root, "1.1.1") as (js, invoke):
                settings(js, True, change=True)
                invoke("db_add_history", {"url":URL,"title":TITLE})
                invoke("db_upsert_task", {"task":{"id":TASK,"url":URL,"title":"Prior download fixture",
                    "status":"completed","percent":100.0,"fileSizeBytes":existing.stat().st_size,
                    "outputFile":str(existing),"createdAt":int(time.time()*1000),
                    "params":{"url":URL,"downloadDir":str(root),"downloadMode":"default"}}})
                assert_existing(invoke, existing, existing_hash)
                select(invoke, root/"yt-dlp-python", "local")
                f,p=invoke("get_ffmpeg_status"),invoke("get_ytdlp_status")
                assert not f["runnable"] and "GNUTLS_3_7_7" in str(f), f
                assert not p["runnable"], p
                print("Stock reproduces reported host ABI/Python probe failure; actual settings/history/task seeded", flush=True)
                # Give WebKit persistent storage a chance to flush before closure.
                time.sleep(4)
            assert_storage(db, existing, existing_hash)
            replacement = install.with_name(install.name+".new")
            shutil.copy2(candidate,replacement)
            replacement.chmod(saved_mode)
            assert sha256(replacement)==candidate_hash
            os.replace(replacement, install)
            assert sha256(install)==candidate_hash and stat.S_IMODE(install.stat().st_mode)==saved_mode
            assert os.access(install,os.W_OK | os.X_OK)
            launch, appdir = extract(install,runtime)
            assert not list(appdir.rglob("libwayland-*.so*"))
            assert_storage(db, existing, existing_hash)
            mux_hashes = {}
            with session("candidate", launch, env, root, VERSION) as (js, invoke):
                settings(js, True)
                assert_existing(invoke, existing, existing_hash)
                for source in ["local","managed"]:
                    select(invoke,root/"yt-dlp-python",source)
                    f,y=invoke("get_ffmpeg_status"),invoke("get_ytdlp_status")
                    assert f["runnable"] and y["runnable"], (f,y)
                    dest=profile/source
                    dest.mkdir()
                    invoke("start_download", {"params":{
                        "id":"fixture-"+source,"url":mux_url,"downloadDir":str(dest),
                        "downloadMode":"default","videoFormat":"0","audioFormat":"1",
                        "videoHasAudio":False,"noPlaylist":True,"outputTemplate":"fixture.%(ext)s"}})
                    output=dest/"fixture.mp4"
                    def complete():
                        if not output.is_file():
                            return False
                        p=subprocess.run(["/usr/bin/ffprobe","-v","error","-show_entries","stream=codec_type",
                            "-of","csv=p=0",str(output)],capture_output=True,text=True)
                        return p.returncode==0 and set(p.stdout.split())=={"video","audio"}
                    wait(complete,"complete dual-stream "+source)
                    run("/usr/bin/ffmpeg","-v","error","-xerror","-i",output,"-f","null","-")
                    assert invoke("tool_probe_media",{"path":str(output)})
                    mux_hashes[source] = sha256(output)
                    print("Candidate",source,"dual-stream merged, decoded, toolbox probe passed",flush=True)
                assert_existing(invoke,existing,existing_hash)
            assert_storage(db,existing,existing_hash)
            with session("candidate-relaunch",launch,env,root,VERSION) as (js,invoke):
                settings(js, True)
                assert_existing(invoke,existing,existing_hash)
            assert_storage(db,existing,existing_hash)
            assert sha256(install)==candidate_hash and stat.S_IMODE(install.stat().st_mode)==saved_mode
        finally:
            server.shutdown()
            server.server_close()
        result={"tag":"v"+VERSION,"tag_sha":SHA,"release_id":report["release_id"],"candidate_sha256":candidate_hash,
                "stock_sha256":STOCK_HASH,"manifest_sha256":report["manifest_sha256"],
                "same_path_and_filename":True,"executable_mode":oct(saved_mode),"prior_download_sha256":existing_hash,
                "actual_version":"1.1.2","prior_setting_history_task_file_preserved":True,
                "candidate_relaunch":True,"stock_probe_failure_reproduced":True,
                "dual_stream_mux_and_toolbox_sha256":mux_hashes,
                "method":"manual in-place cover upgrade, extracted actual AppRun; no FUSE or live updater installation"}
        pathlib.Path("verification/linux-upgrade.json").write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
        print("Linux stock v1.1.1 → exact verified v1.1.2 cover upgrade passed",flush=True)

if __name__=="__main__":
    main()
