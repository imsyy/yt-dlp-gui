"""Native ARM64 .deb smoke on a disposable Ubuntu ARM64 runner."""
import contextlib
import functools
import hashlib
import http.server
import json
import os
import pathlib
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request

def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)

def verify_arm64(path):
    with pathlib.Path(path).open("rb") as handle:
        header = handle.read(20)
    assert header[:6] == b"\x7fELF\x02\x01", str(path)
    assert struct.unpack_from("<H", header, 18)[0] == 183, str(path)
    print("ELF AArch64:", path, flush=True)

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


def main():
    assert os.uname().machine == "aarch64"
    application = pathlib.Path(shutil.which("yt-dlp-gui"))
    assert application.is_file()
    verify_arm64(application)
    package = next(pathlib.Path("src-tauri/target").rglob("*.deb"))
    assert subprocess.check_output(["dpkg-deb", "-f", str(package), "Architecture"], text=True).strip() == "arm64"
    result = {"package": str(package), "package_sha256": hashlib.sha256(package.read_bytes()).hexdigest(), "tools": {}}
    with tempfile.TemporaryDirectory(prefix="ydl-arm64-smoke-") as td:
        root = pathlib.Path(td)
        env = os.environ.copy()
        env.update(XDG_DATA_HOME=str(root/"data"), XDG_CONFIG_HOME=str(root/"config"),
                   XDG_CACHE_HOME=str(root/"cache"), XDG_STATE_HOME=str(root/"state"),
                   WEBKIT_DISABLE_COMPOSITING_MODE="1")
        appdata = root/"data"/"com.imsyy.yt-dlp-gui"
        media = root/"media"
        media.mkdir()
        # Synthetic non-musical input, independent of the managed FFmpeg binary.
        run("/usr/bin/ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=160x90:r=10:d=1",
            "-f","lavfi","-i","anullsrc=r=44100:cl=stereo","-map","0:v","-map","1:a","-t","1",
            "-c:v","libx264","-c:a","aac","-f","dash",media/"sample.mpd")
        server = http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(http.server.SimpleHTTPRequestHandler,directory=media))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with session("native-arm64", application, env, root, "1.1.2") as (js, invoke):
                assert invoke("get_platform") == "linux"
                assert invoke("db_health_check")["healthy"]
                invoke("set_tool_sources", {"ytdlp":"managed","deno":"managed","ffmpeg":"managed"})
                for channel in ["stable","nightly","master","stable"]:
                    invoke("set_ytdlp_channel", {"channel":channel})
                    invoke("download_ytdlp" if not (appdata/"yt-dlp").exists() else "update_ytdlp")
                    status=invoke("get_ytdlp_status")
                    assert status["runnable"] and status["isManaged"] and status["version"], status
                    assert pathlib.Path(status["path"]) == appdata/"yt-dlp", status
                    verify_arm64(status["path"])
                    result["tools"]["yt-dlp-"+channel] = status["version"]
                    print("Native managed yt-dlp",channel,status["version"],flush=True)
                for name in ["deno","ffmpeg"]:
                    invoke("download_"+name)
                    status=invoke("get_"+name+"_status")
                    assert status["runnable"] and status["isManaged"] and status["version"], status
                    verify_arm64(status["path"])
                    result["tools"][name] = status["version"]
                    print("Native managed",name,status["version"],flush=True)
                verify_arm64(appdata/"ffmpeg"/"ffprobe")
                result["tools"]["ffprobe"]=subprocess.check_output([str(appdata/"ffmpeg"/"ffprobe"),"-version"],text=True).splitlines()[0]
                dest=root/"output"
                dest.mkdir()
                invoke("start_download", {"params":{
                    "id":"native-arm64-mux","url":f"http://127.0.0.1:{server.server_port}/sample.mpd",
                    "downloadDir":str(dest),"downloadMode":"default","videoFormat":"0","audioFormat":"1",
                    "videoHasAudio":False,"noPlaylist":True,"outputTemplate":"fixture.%(ext)s"}})
                output=dest/"fixture.mp4"
                def complete():
                    if not output.is_file():
                        return False
                    p=subprocess.run(["/usr/bin/ffprobe","-v","error","-show_entries","stream=codec_type",
                        "-of","csv=p=0",str(output)],capture_output=True,text=True)
                    return p.returncode==0 and set(p.stdout.split())=={"video","audio"}
                wait(complete,"actual ARM64 dual-stream mux",90)
                run("/usr/bin/ffmpeg","-v","error","-xerror","-i",output,"-f","null","-")
                assert invoke("tool_probe_media",{"path":str(output)})
                result["merged_media_sha256"]=hashlib.sha256(output.read_bytes()).hexdigest()
                result["native_gui_and_db"]=True
                print("Native GUI, managed tools, local dual-stream mux/decode/toolbox passed",flush=True)
        finally:
            server.shutdown()
            server.server_close()
    pathlib.Path("arm64-smoke.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2),flush=True)

if __name__ == "__main__":
    main()
