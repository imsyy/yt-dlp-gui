"""Temporary native lifecycle smoke for #124; no external media or real accounts."""
import contextlib
import functools
import http.server
import json
import os
import pathlib
import shlex
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

CANDIDATE = "7a449626072f5a199b9c21d9c45098769002446e"


def run(*args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def wait(fn, label, seconds=60):
    deadline = time.monotonic() + seconds
    error = None
    while time.monotonic() < deadline:
        try:
            value = fn()
            if value:
                return value
        except Exception as exc:
            error = exc
        time.sleep(0.2)
    raise RuntimeError(f"Timed out: {label}") from error


def request(method, path, payload=None, timeout=120):
    req = urllib.request.Request(
        "http://127.0.0.1:4444" + path, method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.load(res)["value"]


@contextlib.contextmanager
def session(app, env, root):
    # Same W3C Tauri driver and Xvfb approach as the v1.2.0 native release acceptance.
    with (root / "driver.log").open("w+") as log:
        proc = subprocess.Popen(["tauri-driver"], env=env, stdout=log,
                                stderr=subprocess.STDOUT, start_new_session=True)
        sid = None
        try:
            wait(lambda: request("GET", "/status", timeout=4), "driver ready")
            sid = request("POST", "/session", {"capabilities": {"alwaysMatch": {
                "browserName": "wry", "tauri:options": {"application": str(app)},
            }}})["sessionId"]
            base = "/session/" + sid
            request("POST", base + "/timeouts", {"script": 90000})

            def js(script, args=None):
                return request("POST", base + "/execute/sync", {"script": script, "args": args or []})

            def invoke(command, args=None):
                result = request("POST", base + "/execute/async", {
                    "script": """const [cmd,args,done]=arguments;
                        window.__TAURI_INTERNALS__.invoke(cmd,args).then(
                        v=>done({ok:true,v}),e=>done({ok:false,e:String(e)}));""",
                    "args": [command, args or {}],
                })
                assert result["ok"], (command, result)
                return result["v"]

            wait(lambda: js("return !!window.__TAURI_INTERNALS__ && document.readyState==='complete';"),
                 "native app ready")
            wait(lambda: js("return document.querySelector('.logo-version')?.textContent?.trim();")
                 == "v1.2.0", "visible app version")
            assert invoke("plugin:app|version") == "1.2.0"
            time.sleep(4)  # allow real frontend bootstrap to finish before direct IPC
            result = request("POST", base + "/execute/async", {"script": """
                const done=arguments[arguments.length-1], internal=window.__TAURI_INTERNALS__;
                window.__clipEvents=[];
                Promise.all(['download-complete','download-error'].map(event=>
                    internal.invoke('plugin:event|listen',{
                        event,target:{kind:'Any'},
                        handler:internal.transformCallback(
                            message=>window.__clipEvents.push({event,payload:message.payload}),false)
                    })
                )).then(()=>done(true),e=>done(String(e)));
            """, "args": []})
            assert result is True, result
            yield js, invoke
        finally:
            if sid:
                with contextlib.suppress(Exception):
                    request("DELETE", "/session/" + sid, timeout=20)
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
            if proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
            log.seek(0)
            print(log.read()[-8000:], flush=True)


def make_fixture(path, delayed=False):
    args = ["/usr/bin/ffmpeg", "-v", "error", "-y"]
    if delayed:
        # FFmpeg 4.4's default frame synchronization can fill a delayed
        # lavfi video stream from zero. Encode it first, then copy the
        # packets at a five-second offset; stream copy cannot insert frames.
        video_only = path.with_name("video-only.mp4")
        run(*args, "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=25:d=5",
            "-an", "-c:v", "libx264", video_only)
        run(*args, "-copyts", "-itsoffset", "5", "-i", video_only,
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-map", "0:v", "-map", "1:a", "-t", "10",
            "-c:v", "copy", "-c:a", "aac", path)
        # Verify the actual track timestamps, not just the presence of video.
        start = run("/usr/bin/ffprobe", "-v", "error", "-select_streams", "V:0",
                    "-show_entries", "stream=start_time", "-of", "csv=p=0",
                    path, capture_output=True, text=True).stdout.strip()
        print("delayed source video start_time:", start, flush=True)
        assert float(start) >= 4.5, f"delayed-source fixture starts at {start}"
    else:
        run(*args, "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=25",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-map", "0:v", "-map", "1:a", "-t", "3",
            "-c:v", "libx264", "-c:a", "aac", path)


def probe(path):
    result = run("/usr/bin/ffprobe", "-v", "error", "-protocol_whitelist", "file",
                 "-select_streams", "V", "-read_intervals", "%+#1", "-show_packets",
                 "-show_entries", "packet=stream_index", "-of", "csv=p=0", "-i",
                 path, capture_output=True, text=True, timeout=10)
    assert not result.stderr, result.stderr
    return bool(result.stdout)


def main():
    assert os.environ["CANDIDATE_SHA"] == CANDIDATE
    fixture_only = sys.argv[1] == "--fixture-only"
    app, yt_source = map(lambda v: pathlib.Path(v).resolve(), sys.argv[1:])
    with tempfile.TemporaryDirectory(prefix="ydl-clip-124-") as td:
        root = pathlib.Path(td)
        media, dest, tools = (root / name for name in ("media", "output", "bin"))
        for directory in (media, dest, tools):
            directory.mkdir()
        good, bad = media / "good.mp4", media / "delayed.mp4"
        make_fixture(good)
        make_fixture(bad, delayed=True)
        assert probe(good) and probe(bad), "both sources must contain real video packets"
        marker = root / "probe-entered"
        # Only the cancellation fixture is delayed; all other FFprobe work calls the system binary.
        ffprobe = tools / "ffprobe"
        ffprobe.write_text(f"#!{sys.executable}\n"
                           "import os, pathlib, sys, time\n"
                           "if '-show_packets' in sys.argv and pathlib.Path(sys.argv[-1]).name == 'cancel.mp4':\n"
                           f"    pathlib.Path({str(marker)!r}).write_text('entered')\n"
                           "    time.sleep(3)\n"
                           "os.execv('/usr/bin/ffprobe', ['/usr/bin/ffprobe', *sys.argv[1:]])\n")
        ffprobe.chmod(0o755)
        yt = tools / "yt-dlp"
        yt.write_text("#!/bin/sh\nPYTHONPATH=" + shlex.quote(str(yt_source))
                      + " exec " + shlex.quote(sys.executable) + ' -m yt_dlp "$@"\n')
        yt.chmod(0o755)
        assert run(yt, "--version", capture_output=True, text=True).stdout.strip() == "2026.12.12"

        env = os.environ.copy()
        env.update(XDG_DATA_HOME=str(root / "data"), XDG_CONFIG_HOME=str(root / "config"),
                   XDG_CACHE_HOME=str(root / "cache"), XDG_STATE_HOME=str(root / "state"),
                   WEBKIT_DISABLE_COMPOSITING_MODE="1", PATH=str(tools) + os.pathsep + env["PATH"])
        db = root / "data/com.imsyy.yt-dlp-gui/app.db"
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=media)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        evidence = {"candidate_sha": CANDIDATE, "yt_dlp": "2026.12.12",
                    "ffmpeg": run("/usr/bin/ffmpeg", "-version", capture_output=True,
                                  text=True).stdout.splitlines()[0], "cases": {}}

        def row(task_id):
            with sqlite3.connect(db) as con:
                return con.execute(
                    "SELECT status,error,output_file FROM tasks WHERE id=?", (task_id,)
                ).fetchone()

        try:
            # Prove the runner's actual yt-dlp/FFmpeg combination reproduces the
            # zero-exit, valid after_move path, no-video result before testing the GUI.
            baseline_record = root / "baseline-path.txt"
            run(yt, "--ignore-config", "--no-playlist", "-f", "mp4",
                "--download-sections", "*0-1", "--print-to-file",
                "after_move:filepath", baseline_record, "-o", root / "baseline.%(ext)s",
                f"http://127.0.0.1:{server.server_port}/delayed.mp4",
                timeout=90)
            baseline_file = pathlib.Path(baseline_record.read_text().strip())
            assert baseline_file.is_file() and baseline_file.stat().st_size > 0
            assert not probe(baseline_file), "fixture did not reproduce the no-video result"
            evidence["baseline"] = {"exit_code":0, "bytes":baseline_file.stat().st_size,
                                    "has_video_packet":False}
            if fixture_only:
                print(json.dumps(evidence, indent=2), flush=True)
                return

            with session(app, env, root) as (js, invoke):
                assert invoke("get_platform") == "linux"
                assert invoke("db_health_check")["healthy"]
                invoke("set_tool_sources", {"ytdlp":"local", "ytdlpLocalPath":str(yt),
                                            "deno":"system", "ffmpeg":"system"})
                invoke("set_js_runtime", {"runtime":"node"})
                assert invoke("get_ytdlp_status")["runnable"]
                assert invoke("get_ffmpeg_status")["runnable"]

                def start(task_id, source):
                    url = f"http://127.0.0.1:{server.server_port}/{source}"
                    params = {"id":task_id, "url":url, "downloadDir":str(dest),
                              "downloadMode":"default", "videoFormat":"mp4",
                              "videoHasAudio":True, "noPlaylist":True,
                              "startTime":0, "endTime":1, "outputTemplate":task_id+".%(ext)s"}
                    invoke("db_upsert_task", {"task":{"id":task_id, "url":url, "title":task_id,
                                                     "status":"queued", "createdAt":int(time.time()*1000),
                                                     "params":params}})
                    invoke("start_download", {"params":params})

                def events(task_id):
                    return js("return window.__clipEvents.filter(e=>e.payload.id===arguments[0]);",
                              [task_id])

                for task_id, source, expected_status, event_name, expected_video in (
                    ("positive","good.mp4","completed","download-complete",True),
                    ("negative","delayed.mp4","error","download-error",False),
                ):
                    start(task_id, source)
                    wait(lambda: events(task_id), task_id + " terminal event", 90)
                    recorded = events(task_id)
                    assert len(recorded) == 1 and recorded[0]["event"] == event_name, recorded
                    state = row(task_id)
                    assert state[0] == expected_status, state
                    file = dest / (task_id + ".mp4")
                    assert file.is_file() and file.stat().st_size > 0
                    assert probe(file) == expected_video
                    if expected_video:
                        assert state[1] is None and state[2] == str(file)
                        assert recorded[0]["payload"]["outputFile"] == str(file)
                    else:
                        assert state[1] == "err_clip_no_video"
                        assert recorded[0]["payload"]["error"] == "err_clip_no_video"
                    evidence["cases"][task_id] = {"status": state[0], "event": event_name,
                                                  "error": state[1], "bytes":file.stat().st_size,
                                                  "has_video_packet":expected_video}
                # Wait for a real post-exit probe before cancellation, not merely a download.
                start("cancel", "good.mp4")
                wait(marker.exists, "post-exit FFprobe entered", 90)
                invoke("cancel_download", {"id":"cancel", "deleteFiles":False})
                assert row("cancel")[0] == "cancelled"
                time.sleep(6)  # exceed the production 5s bound
                assert row("cancel")[0] == "cancelled" and not events("cancel")
                evidence["cases"]["cancel"] = {"status":"cancelled", "probe_entered":True,
                                                "terminal_events":0}
            with sqlite3.connect(db) as con:
                assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert row("positive")[0] == "completed" and row("negative")[0] == "error"
            assert row("cancel")[0] == "cancelled"
        finally:
            server.shutdown()
            server.server_close()
        pathlib.Path("clip-124-native-report.json").write_text(json.dumps(evidence, indent=2)+"\n")
        print(json.dumps(evidence, indent=2), flush=True)


if __name__ == "__main__":
    main()
