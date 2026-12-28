"""Native AppImage cover upgrade, existing ABI regression and schema7 smoke."""
import functools
import http.server
import os
import pathlib
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from v130_native_common import *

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

def main():
    report = get_report()
    name = f"YDL.GUI_{VERSION}_amd64.AppImage"
    assert report["updater_selectors"]["linux-x86_64-appimage"] == name
    candidate = candidate_asset(report,name,"*.AppImage")
    candidate_hash = sha256(candidate)

    with tempfile.TemporaryDirectory(prefix="ydl-v130-appimage-smoke-") as td:
        root = pathlib.Path(td)
        root.chmod(0o755)
        install = root / "YDL.GUI.AppImage"
        runtime = root / "runtime"
        fetch_stock("YDL.GUI_1.2.0_amd64.AppImage",install,"AppImage")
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
            with session("stock", launch, env, root, OLD) as (js, invoke):
                seed_profile(js,invoke,db,existing,existing_hash,7)
                mark_stock_archive(invoke)
                select(invoke, root/"yt-dlp-python", "local")
                f,p=invoke("get_ffmpeg_status"),invoke("get_ytdlp_status")
                assert f["runnable"] and p["runnable"] and p["source"]=="local", (f,p)
                print("Stable v1.2.0 retains fixed ABI/Python probe; actual settings/history/task/schema7 archive marked",flush=True)
                # Give WebKit persistent storage a chance to flush before closure.
                time.sleep(4)
            assert_storage(db, existing, existing_hash)
            assert_schema7(db)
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
                assert_archive_marked(invoke)
                for source in ["local","managed"]:
                    select(invoke,root/"yt-dlp-python",source)
                    f,y=invoke("get_ffmpeg_status"),invoke("get_ytdlp_status")
                    assert f["runnable"] and y["runnable"] and y["source"]==source, (f,y)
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
                assert_archive_marked(invoke)
            assert_storage(db,existing,existing_hash)
            assert_schema7(db)
            assert sha256(install)==candidate_hash and stat.S_IMODE(install.stat().st_mode)==saved_mode
        finally:
            server.shutdown()
            server.server_close()
        write_report(report,"verification/linux-appimage-upgrade.json",{
            "candidate_sha256":candidate_hash,"stock_sha256":STOCK_HASHES["AppImage"],
            "same_path_and_filename":True,"executable_mode":oct(saved_mode),
            "prior_download_sha256":existing_hash,"actual_version":VERSION,
            "prior_setting_history_task_file_preserved":True,"schema7_archive_preserved":True,
            "manual_mark_relaunch_persisted":True,"candidate_relaunch":True,
            "stock_abi_python_probe_healthy":True,"dual_stream_mux_and_toolbox_sha256":mux_hashes,
            "method":"manual in-place cover upgrade, extracted actual AppRun; no FUSE or live production updater installation"})

if __name__=="__main__":
    main()
