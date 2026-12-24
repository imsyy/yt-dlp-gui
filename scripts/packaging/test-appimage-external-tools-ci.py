import contextlib
import functools
import http.server
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request

root = pathlib.Path(tempfile.mkdtemp(prefix="ydl-appimage-smoke-"))
root.chmod(0o755)
artifacts = pathlib.Path("trial-packages")
def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)
def fetch(url, path):
    run("curl", "-fLsS", "--retry", "2", url, "-o", path)
    path.chmod(0o755)
stock = root / "stock.AppImage"
fetch("https://github.com/imsyy/yt-dlp-gui/releases/download/v1.1.1/YDL.GUI_1.1.1_amd64.AppImage", stock)
candidate = next(artifacts.rglob("*.AppImage")).resolve()
candidate.chmod(0o755)
deb = next(artifacts.rglob("*.deb")).resolve()
def extract(image, name):
    d = root / name
    d.mkdir()
    run(image, "--appimage-extract", cwd=d, stdout=subprocess.DEVNULL)
    appdir = d / "squashfs-root"
    launch = d / "launch.sh"
    launch.write_text(f'#!/bin/sh\nexport APPDIR="{appdir}" APPIMAGE="{image}"\nexec "{appdir}/AppRun" "$@"\n')
    launch.chmod(0o755)
    return launch
stock_app = extract(stock, "stock")
candidate_app = extract(candidate, "candidate")
run("sudo", "apt-get", "install", "-y", deb)
deb_app = pathlib.Path("/usr/bin/yt-dlp-gui")
assert deb_app.exists()
tools = root / "tools"
tools.mkdir()
for asset, name in [("yt-dlp", "yt-dlp-python"), ("yt-dlp_linux", "yt-dlp-standalone")]:
    fetch(f"https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/{asset}", root / name)
# Force the same versioned dependency as the reported Samba ABI. The app and
# AppRun are untouched; the fixture only adds that dependency to host tools.
c = root / "abi.c"
c.write_text("#include <gnutls/crypto.h>\nvoid *ydl_test_symbol(void) { return (void*)gnutls_cipher_encrypt3; }\n")
abi = root / "abi.so"
run("cc", "-shared", "-fPIC", c, "-o", abi, "-lgnutls")
assert "GNUTLS_3_7_7" in subprocess.check_output(["readelf", "--version-info", str(abi)], text=True)
for name in ["ffmpeg", "ffprobe"]:
    tool = tools / name
    tool.write_text(f'#!/bin/sh\nexport LD_PRELOAD="{abi}"\nexec /usr/bin/{name} "$@"\n')
    tool.chmod(0o755)
    run(tool, "-version", stdout=subprocess.DEVNULL)
media = root / "media"
media.mkdir()
run("/usr/bin/ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=10:d=1", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-map", "0:v", "-map", "1:a", "-t", "1", "-c:v", "libx264", "-c:a", "aac", "-f", "dash", media / "sample.mpd")
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=media))
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}/sample.mpd"
def request(method, path, payload=None):
    req = urllib.request.Request("http://127.0.0.1:4444" + path, method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as res:
        return json.load(res)["value"]
def smoke(name, application, expected):
    profile = root / ("profile-" + name)
    profile.mkdir()
    env = os.environ.copy()
    env.update(PATH=str(tools)+":"+env["PATH"], XDG_CONFIG_HOME=str(profile/"config"),
               XDG_DATA_HOME=str(profile/"data"), XDG_CACHE_HOME=str(profile/"cache"),
               XDG_STATE_HOME=str(profile/"state"), WEBKIT_DISABLE_COMPOSITING_MODE="1")
    appdata = profile/"data"/"com.imsyy.yt-dlp-gui"
    appdata.mkdir(parents=True)
    shutil.copy2(root/"yt-dlp-standalone", appdata/"yt-dlp")
    log = (root/(name+".log")).open("w+")
    proc = subprocess.Popen(["tauri-driver"], env=env, stdout=log, stderr=subprocess.STDOUT)
    sid = None
    try:
        for _ in range(60):
            if proc.poll() is not None: raise RuntimeError("driver exited")
            try:
                request("GET", "/status")
                break
            except Exception:
                time.sleep(1)
        sid = request("POST", "/session", {"capabilities":{"alwaysMatch":{
            "browserName":"wry","tauri:options":{"application":str(application)}}}})["sessionId"]
        base = "/session/" + sid
        request("POST", base+"/timeouts", {"script":60000})
        for _ in range(30):
            loaded = request("POST",base+"/execute/sync",{"script":"return !!window.__TAURI_INTERNALS__ && document.readyState === 'complete';","args":[]})
            if loaded: break
            time.sleep(1)
        # Allow the initial frontend settings sync to settle before selecting test tools.
        time.sleep(4)
        def invoke(command, args=None):
            result = request("POST",base+"/execute/async",{"script":
              "const [cmd,args,done]=arguments; window.__TAURI_INTERNALS__.invoke(cmd,args).then(v=>done({ok:true,v}),e=>done({ok:false,e:String(e)}));",
              "args":[command,args or {}]})
            if not result["ok"]: raise RuntimeError(f"{command}: {result['e']}")
            return result["v"]
        def select(source):
            invoke("set_tool_sources",{"ytdlp":source,"deno":"system","ffmpeg":"system",
                "ytdlpLocalPath":str(root/"yt-dlp-python")})
        select("local")
        f = invoke("get_ffmpeg_status")
        p = invoke("get_ytdlp_status")
        print(name, "ffmpeg", f, "python", p, flush=True)
        assert f["runnable"] == expected and p["runnable"] == expected
        if not expected:
            assert "GNUTLS_3_7_7" in str(f), f
            return
        for source in ["local","managed"]:
            select(source)
            y = invoke("get_ytdlp_status")
            assert y["runnable"], y
            dest = profile / source
            dest.mkdir()
            invoke("start_download", {"params": {
                "id":"fixture-"+source,"url":url,"downloadDir":str(dest),
                "downloadMode":"default","videoFormat":"0","audioFormat":"1",
                "videoHasAudio":False,"noPlaylist":True,"outputTemplate":"fixture.%(ext)s"}})
            output = dest/"fixture.mp4"
            for _ in range(60):
                if output.is_file():
                    types = subprocess.run(["/usr/bin/ffprobe","-v","error","-show_entries","stream=codec_type",
                        "-of","csv=p=0",str(output)], capture_output=True,text=True)
                    if types.returncode == 0 and set(types.stdout.split()) == {"video","audio"}:
                        break
                time.sleep(1)
            else: raise RuntimeError(f"no complete video+audio output: {list(dest.iterdir())}")
            assert invoke("tool_probe_media",{"path":str(output)})
            print(name, source, "merged video and audio; toolbox probe passed", flush=True)
    finally:
        if sid:
            with contextlib.suppress(Exception):
                request("DELETE", "/session/"+sid)
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)
        if proc.poll() is None: proc.kill()
        log.seek(0)
        print(log.read()[-10000:],flush=True)
        log.close()
for name, app, expected in [("stock",stock_app,False),("candidate",candidate_app,True),("deb",deb_app,True)]:
    smoke(name,app,expected)
