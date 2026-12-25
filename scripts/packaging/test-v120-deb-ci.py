"""Exact formal Linux Debian package smoke: x64 cover upgrade, ARM64 first install."""
import functools
import http.server
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from v120_native_common import *

def verify_elf(path,machine):
    with pathlib.Path(path).open("rb") as handle:
        header=handle.read(20)
    assert header[:6]==b"\x7fELF\x02\x01" and struct.unpack_from("<H",header,18)[0]==machine,path
    print("ELF machine",machine,path,flush=True)

def main():
    arch=sys.argv[1]
    assert arch in {"amd64","arm64"}
    machine=62 if arch=="amd64" else 183
    assert os.uname().machine==("x86_64" if arch=="amd64" else "aarch64")
    report=get_report()
    name=f"YDL.GUI_{VERSION}_{arch}.deb"
    selector="linux-x86_64-deb" if arch=="amd64" else "linux-aarch64-deb"
    assert report["updater_selectors"][selector]==name
    candidate=candidate_asset(report,name,"*.deb")
    assert run("dpkg-deb","-f",candidate,"Architecture",text=True,stdout=subprocess.PIPE).stdout.strip()==arch
    if arch=="arm64":
        signature=next(candidate.parent.glob("*.deb.sig"))
        sig_name=name+".sig"
        assert sha256(signature)==report["assets"][sig_name]["sha256"]==report["ci_signature_matches"][sig_name]["sha256"]
    with tempfile.TemporaryDirectory(prefix="ydl-v120-deb-") as td:
        root=pathlib.Path(td)
        root.chmod(0o755)
        env=os.environ.copy()
        env.update(XDG_DATA_HOME=str(root/"data"),XDG_CONFIG_HOME=str(root/"config"),
                   XDG_CACHE_HOME=str(root/"cache"),XDG_STATE_HOME=str(root/"state"),
                   WEBKIT_DISABLE_COMPOSITING_MODE="1")
        appdata=root/"data"/"com.imsyy.yt-dlp-gui"
        db=appdata/"app.db"
        media=root/"media"
        media.mkdir()
        run("/usr/bin/ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=160x90:r=10:d=1",
            "-f","lavfi","-i","anullsrc=r=44100:cl=stereo","-map","0:v","-map","1:a","-t","1",
            "-c:v","libx264","-c:a","aac","-f","dash",media/"sample.mpd")
        existing=root/"prior-download.mp4"
        run("/usr/bin/ffmpeg","-v","error","-i",media/"sample.mpd","-c","copy",existing)
        existing_hash=sha256(existing)
        evidence={"candidate_sha256":sha256(candidate),"actual_version":VERSION,"architecture":arch,
                  "prior_download_sha256":existing_hash,"tools":{}}
        if arch=="amd64":
            old=root/f"YDL.GUI_{OLD}_amd64.deb"
            fetch_stock(old.name,old,"deb")
            evidence["stock_sha256"]=sha256(old)
            run("sudo","apt-get","install","-y",old)
            app=pathlib.Path(shutil.which("yt-dlp-gui"))
            verify_elf(app,machine)
            with session("old-schema6",app,env,root,OLD) as (js,invoke):
                seed_profile(js,invoke,db,existing,existing_hash,6)
            assert_storage(db,existing,existing_hash)
        # The official new signed package installs into the native system path.
        run("sudo","apt-get","install","-y",candidate)
        app=pathlib.Path(shutil.which("yt-dlp-gui"))
        verify_elf(app,machine)
        assert subprocess.check_output(["dpkg-query","-W","-f=${Version}","ydl-gui"],text=True).strip()==VERSION
        server=http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(http.server.SimpleHTTPRequestHandler,directory=media))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        query_url=f"http://127.0.0.1:{server.server_port}/sample.mpd"
        try:
            with session("exact-signed-candidate",app,env,root,VERSION) as (js,invoke):
                assert invoke("get_platform")=="linux" and invoke("db_health_check")["healthy"]
                if arch=="arm64":
                    seed_profile(js,invoke,db,existing,existing_hash,7)
                else:
                    settings(js,True)
                    assert_existing(invoke,existing,existing_hash)
                mark_after_migration(invoke)
                select_managed_ffmpeg(js,invoke)
                for channel in ("stable","nightly","master","stable"):
                    invoke("set_ytdlp_channel",{"channel":channel})
                    invoke("download_ytdlp" if not (appdata/"yt-dlp").exists() else "update_ytdlp")
                    status=invoke("get_ytdlp_status")
                    assert status["runnable"] and status["isManaged"] and status["version"],status
                    assert pathlib.Path(status["path"])==appdata/"yt-dlp",status
                    verify_elf(status["path"],machine)
                    evidence["tools"]["yt-dlp-"+channel]=status["version"]
                for tool in ("deno","ffmpeg"):
                    invoke("download_"+tool)
                    status=invoke("get_"+tool+"_status")
                    expected=appdata/"deno" if tool=="deno" else appdata/"ffmpeg"/"ffmpeg"
                    assert status["runnable"] and status["isManaged"] and pathlib.Path(status["path"])==expected,status
                    verify_elf(status["path"],machine)
                    evidence["tools"][tool]=status["version"]
                ffprobe=appdata/"ffmpeg"/"ffprobe"
                verify_elf(ffprobe,machine)
                evidence["tools"]["ffprobe"]=subprocess.check_output([str(ffprobe),"-version"],text=True).splitlines()[0]
                status=invoke("get_ffmpeg_status")
                assert status["isManaged"] and pathlib.Path(status["path"])==appdata/"ffmpeg"/"ffmpeg",status
                dest=root/"output"
                dest.mkdir()
                invoke("start_download",{"params":{
                    "id":f"v120-{arch}-mux","url":query_url,"downloadDir":str(dest),"downloadMode":"default",
                    "videoFormat":"0","audioFormat":"1","videoHasAudio":False,"noPlaylist":True,
                    "outputTemplate":"fixture.%(ext)s"}})
                output=dest/"fixture.mp4"
                def complete():
                    if not output.is_file():
                        return False
                    p=subprocess.run(["/usr/bin/ffprobe","-v","error","-show_entries","stream=codec_type",
                        "-of","csv=p=0",str(output)],capture_output=True,text=True)
                    return p.returncode==0 and set(p.stdout.split())=={"video","audio"}
                wait(complete,"native managed dual-stream merge",90)
                run("/usr/bin/ffmpeg","-v","error","-xerror","-i",output,"-f","null","-")
                assert invoke("tool_probe_media",{"path":str(output)})
                evidence["merged_media_sha256"]=sha256(output)
                assert_existing(invoke,existing,existing_hash)
            with session("candidate-relaunch",app,env,root,VERSION) as (js,invoke):
                settings(js,True)
                assert_existing(invoke,existing,existing_hash)
                assert_archive_marked(invoke)
                assert invoke("get_ffmpeg_status")["isManaged"] and invoke("get_ffmpeg_status")["runnable"]
                assert invoke("get_ytdlp_status")["isManaged"] and invoke("get_ytdlp_status")["runnable"]
            assert_storage(db,existing,existing_hash)
            assert_schema7(db)
        finally:
            server.shutdown()
            server.server_close()
        evidence.update(prior_setting_history_task_file_preserved=True,manual_mark_relaunch_persisted=True,
                        schema6_to7_archive_preserved=(arch=="amd64"),fresh_schema7=(arch=="arm64"),
                        candidate_relaunch=True,actual_managed_setting=True,
                        method="native exact signed Debian install/upgrade via apt; no live updater or graphical auth")
        write_report(report,f"verification/linux-deb-{arch}.json",evidence)

if __name__=="__main__":
    main()
