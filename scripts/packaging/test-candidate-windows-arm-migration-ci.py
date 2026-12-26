"""Native Windows ARM64 candidate check: exact independently built installer and official tools.
Does not download video/audio, sign/publish anything, or use an existing profile.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import time
import urllib.request

import websocket
from pywinauto import Desktop

REPO = "imsyy/yt-dlp-gui"
APP_VERSION = "1.2.0"
APP_TAG_SHA = "781c0a50d35accfc279673c43e50b2d9c16be371"
CANDIDATE_SOURCE_SHA = "58984f8eb3138377ec0c380b499d3ad733a7ac98"
PE_ARM64, PE_AMD64 = 0xAA64, 0x8664
DIR = Path(os.environ["RUNNER_TEMP"])
PORT = 47657
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
DESKTOP = Desktop(backend="uia")
REPORT_PATH = Path("verification/windows-arm64-managed-migration-candidate.json")
report = {"appVersion": APP_VERSION, "baselineTagSha": APP_TAG_SHA,
          "candidateSourceSha": CANDIDATE_SOURCE_SHA, "scenarios": [], "complete": False,
          "reusedCandidateArtifact": {
              "runId": 51907180846, "artifactId": 17895454213,
              "zipSha256": "2edb431168950a579f5b3ac21b5be94074739846c84bfba57ebf079c2fbd11fc"
          }}


def checkpoint():
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")


def record(name, **detail):
    report["scenarios"].append({"name": name, **detail})
    checkpoint()
    print(name, detail, flush=True)


def wait(fn, label, timeout=60):
    end = time.monotonic() + timeout
    error = None
    while time.monotonic() < end:
        try:
            result = fn()
            if result:
                return result
        except Exception as exc:
            error = type(exc).__name__
        time.sleep(0.2)
    raise RuntimeError(f"Timed out: {label}; last error type: {error}")


def api(path):
    req = urllib.request.Request("https://api.github.com/" + path,
                                 headers={"Accept": "application/vnd.github+json",
                                          "User-Agent": "ydl-gui-arm-migration-test"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def asset(release, name, dest):
    entry, = (x for x in release["assets"] if x["name"] == name)
    digest = entry.get("digest", "")
    assert re.fullmatch(r"sha256:[a-f0-9]{64}", digest), f"No official digest for {name}"
    url = entry["browser_download_url"]
    assert url.startswith("https://github.com/"), url
    subprocess.run(["curl.exe", "--fail", "--location", "--silent", "--show-error",
                    "--max-time", "180", "--retry", "2", url, "-o", str(dest)], check=True)
    assert sha256(dest) == digest[7:], "Official asset digest mismatch"
    return digest[7:]


def machine(path):
    with path.open("rb") as f:
        assert f.read(2) == b"MZ"
        f.seek(0x3C)
        offset = struct.unpack("<I", f.read(4))[0]
        f.seek(offset)
        assert f.read(4) == b"PE\x00\x00"
        return struct.unpack("<H", f.read(2))[0]


def version(path):
    text = subprocess.check_output([str(path), "--version"], text=True, timeout=25).strip()
    assert re.fullmatch(r"\d+(?:\.\d+)+", text), text
    return text



class CDP:
    def __init__(self, url):
        self.ws = websocket.create_connection(url, timeout=60, suppress_origin=True,
                                              http_no_proxy=["127.0.0.1", "localhost"])
        self.seq = 0

    def js(self, script, args=None):
        self.seq += 1
        expression = "(async()=>{return (function(){" + script + "}).apply(null," + json.dumps(args or []) + ");})()"
        self.ws.send(json.dumps({"id": self.seq, "method": "Runtime.evaluate",
                                "params": {"expression": expression, "returnByValue": True,
                                           "awaitPromise": True}}))
        while True:
            response = json.loads(self.ws.recv())
            if response.get("id") == self.seq:
                break
        assert "error" not in response, response.get("error")
        result = response["result"]
        assert "exceptionDetails" not in result, result.get("exceptionDetails")
        return result["result"].get("value")

    def invoke(self, name, payload=None):
        return self.js("const [cmd,p]=arguments;return window.__TAURI_INTERNALS__.invoke(cmd,p);",
                       [name, payload or {}])


def app_page():
    with DIRECT.open(f"http://127.0.0.1:{PORT}/json/list", timeout=2) as response:
        return next((p["webSocketDebuggerUrl"] for p in json.load(response)
                     if p.get("type") == "page" and p.get("webSocketDebuggerUrl")), None)


class Surface:
    def __init__(self, win, cdp):
        self.win, self.cdp = win, cdp

    @staticmethod
    def visible(control):
        return not control.element_info.element.CurrentIsOffscreen

    def find(self, label, kind=None):
        return next((c for c in self.win.descendants()
                     if (c.element_info.name or "").strip() == label and (kind is None or c.element_info.control_type == kind)
                     and self.visible(c)), None)

    def text(self, label):
        if self.cdp:
            return self.cdp.js("return document.body.innerText.includes(arguments[0]);", [label])
        return self.find(label) is not None

    def ytdlp_buttons(self, label):
        headings = [x.rectangle().mid_point().y for x in self.win.descendants()
                    if (x.element_info.name or "").strip() == "yt-dlp" and self.visible(x)]
        if not headings:
            return []
        y = min(headings)
        return [x for x in self.win.descendants(control_type="Button")
                if (x.element_info.name or "").strip() == label and x.is_enabled() and self.visible(x)
                and abs(x.rectangle().mid_point().y-y) < 40]

    def button(self, label, *, tool=False, physical=False):
        if self.cdp:
            scope = ".tool-row-content" if tool else "body"
            return self.cdp.js("""
                const [scope,label]=arguments;
                const node=document.querySelector(scope);
                const b=[...(node?.querySelectorAll('button')??[])].find(x=>x.innerText.trim()===label&&!x.disabled);
                if(!b)return false;b.click();return true;
            """, [scope, label])

        candidates = self.ytdlp_buttons(label) if tool else [
            x for x in self.win.descendants(control_type="Button")
            if (x.element_info.name or "").strip() == label and x.is_enabled() and self.visible(x)
        ]
        if not candidates:
            return False
        c = candidates[0]
        with contextlib.suppress(Exception):
            c.iface_scroll_item.ScrollIntoView()
        if physical:
            c.set_focus()
            c.click_input()
        else:
            try:
                c.iface_invoke.Invoke()
            except Exception:
                c.click_input()
        return True

    def click(self, label, *, tool=False, physical=False):
        wait(lambda: self.button(label, tool=tool, physical=physical), f"real button {label}", 35)

    def settings(self):
        if self.cdp:
            assert self.cdp.js("const b=document.querySelector('.header-side-right > button:last-child');if(!b)return false;b.click();return true;")
        else:
            logo = wait(lambda: self.find("v" + APP_VERSION), "app version")
            y = logo.rectangle().mid_point().y
            buttons = [c for c in self.win.descendants(control_type="Button") if self.visible(c)
                       and abs(c.rectangle().mid_point().y-y) <= 30
                       and c.rectangle().mid_point().x > self.win.rectangle().right-180]
            c = max(buttons, key=lambda x: x.rectangle().mid_point().x)
            try:
                c.iface_invoke.Invoke()
            except Exception:
                c.click_input()
        wait(lambda:self.text("Required Setup"), "settings displayed")

    def refresh(self):
        self.click("Refresh")
        # All probes have bounded timeouts; version on the yt-dlp row is re-read.
        time.sleep(3)

    def status(self, expected, source):
        if self.cdp:
            row = self.cdp.invoke("get_ytdlp_status")
            assert row["runnable"] and row["version"] == expected and row["source"] == source, row
            return row
        def version_visible():
            headings=[x.rectangle().mid_point().y for x in self.win.descendants()
                      if (x.element_info.name or "").strip()=="yt-dlp" and self.visible(x)]
            if not headings:
                return False
            top=min(headings)
            labels=[x.rectangle().mid_point().y for x in self.win.descendants()
                    if (x.element_info.name or "").strip()=="Version" and self.visible(x)
                    and top < x.rectangle().mid_point().y < top+220]
            texts=[x.rectangle().mid_point().y for x in self.win.descendants()
                   if (x.element_info.name or "").strip()==expected and self.visible(x)]
            if labels:
                y=min(labels)
                return any(abs(value-y)<20 for value in texts)
            # UIA can flatten the label; still require the version text to be inside
            # the yt-dlp card, above its Path label or the next actual tool heading.
            limits=[x.rectangle().mid_point().y for x in self.win.descendants()
                    if (x.element_info.name or "").strip() in ("Path","Deno JS Runtime")
                    and self.visible(x) and top<x.rectangle().mid_point().y]
            return bool(limits) and any(top<value<min(limits) for value in texts)
        wait(version_visible, f"yt-dlp first-row actual version {expected}",45)
        print("Actual yt-dlp row version:",expected,flush=True)
        return None

    def source_control(self, label):
        headings = [x.rectangle().mid_point().y for x in self.win.descendants()
                    if (x.element_info.name or "").strip()=="yt-dlp" and self.visible(x)]
        if not headings:
            return None
        y=min(headings)
        return next((x for x in self.win.descendants()
                     if (x.element_info.name or "").strip()==label and self.visible(x)
                     and abs(x.rectangle().mid_point().y-y)<40),None)

    @staticmethod
    def control_key(control):
        rect=control.rectangle()
        return (control.element_info.control_type,rect.left,rect.top,rect.right,rect.bottom)

    def choose_source(self, old, new):
        if self.cdp:
            ok = self.cdp.js("""
              const x=document.querySelector('.tool-row-content .source-select');
              if(!x)return false;x.click();return true;
            """)
            assert ok
            wait(lambda:self.cdp.js("""
              const x=[...document.querySelectorAll('.n-base-select-option')]
                .find(e=>e.innerText.trim()===arguments[0]);if(!x)return false;x.click();return true;
            """, [new]), "select source "+new)
            wait(lambda:self.cdp.js("""
              return document.querySelector('.tool-row-content .source-select')?.innerText.includes(arguments[0]);
            """,[new]),"selected yt-dlp source "+new)
        else:
            control=wait(lambda:self.source_control(old),"yt-dlp source "+old)
            anchor=control.rectangle().mid_point()
            # Other cards can already contain the same source label. Only an option
            # newly revealed by clicking the yt-dlp row's selector is eligible.
            preexisting={self.control_key(x) for x in self.win.descendants()
                         if (x.element_info.name or "").strip()==new and self.visible(x)}
            control.click_input()
            def option():
                candidates=[x for x in self.win.descendants()
                            if (x.element_info.name or "").strip()==new and self.visible(x)
                            and self.control_key(x) not in preexisting
                            and abs(x.rectangle().mid_point().x-anchor.x)<200
                            and abs(x.rectangle().mid_point().y-anchor.y)<260]
                return next((x for x in candidates if x.element_info.control_type in ("ListItem","DataItem","MenuItem")),
                            candidates[0] if candidates else None)
            selected=wait(option,"newly opened yt-dlp select option "+new)
            selected.click_input()
            wait(lambda:self.source_control(new),"actual yt-dlp row source switched to "+new,30)
        print("Actual yt-dlp row source selected:",new,flush=True)
        time.sleep(2)



@contextlib.contextmanager
def session(app, env, extra=()):
    p = subprocess.Popen([str(app), *extra], cwd=str(app.parent), env=env)
    cdp = None
    surface = None
    try:
        win = DESKTOP.window(title="YDL GUI", process=p.pid).wait("visible ready", timeout=90)
        with contextlib.suppress(Exception):
            win.maximize()
            win.set_focus()
        time.sleep(2)
        try:
            cdp = CDP(wait(app_page, "loopback CDP", timeout=10))
            assert cdp.invoke("plugin:app|version") == APP_VERSION
        except Exception as exc:
            if cdp:
                cdp.ws.close()
            cdp = None
            print("CDP unavailable; using real desktop UIA:", type(exc).__name__)
        surface = Surface(win, cdp)
        wait(lambda:surface.text("v"+APP_VERSION), "actual app version")
        surface.settings()
        yield surface
    finally:
        if cdp:
            with contextlib.suppress(Exception):
                cdp.invoke("plugin:process|exit", {"code": 0})
            with contextlib.suppress(Exception):
                cdp.ws.close()
        if p.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                p.wait(timeout=5)
        if p.poll() is None:
            # Only the test process tree, not any preexisting user process.
            subprocess.run(["taskkill.exe", "/PID", str(p.pid), "/T", "/F"],
                           capture_output=True, timeout=25, check=False)
            p.wait(timeout=15)


def check_latest(surface, path, expected_hash):
    wait(lambda: not surface.text("Already up to date"), "prior update message cleared", 10)
    surface.click("Check for updates", tool=True)
    wait(lambda: surface.text("Already up to date"), "actual Settings Already up to date response", 45)
    assert sha256(path)==expected_hash


def main():
    assert os.environ["GITHUB_REPOSITORY"] == REPO
    assert os.environ["RUNNER_OS"] == "Windows" and os.environ["RUNNER_ARCH"] == "ARM64"
    assert machine(Path(__import__("sys").executable)) == PE_ARM64, "Python not native ARM64"
    assert os.environ["EXPECTED_CANDIDATE_SHA"] == CANDIDATE_SOURCE_SHA
    package = Path("candidate-package")
    integrity = json.loads((package / "candidate-integrity.json").read_text(encoding="utf-8-sig"))
    assert integrity["sourceSha"] == CANDIDATE_SOURCE_SHA
    nsis = package / integrity["installer"]
    assert nsis.parent == package and nsis.name.endswith("arm64-setup.exe")
    assert sha256(nsis) == integrity["sha256"] == "11cd2c731b9f449271c91b9c800235f81fcebeb5ef23e85b314de4f65e52fc69"
    report["unsignedCandidateInstallerSha256"] = integrity["sha256"]
    tag = api(f"repos/{REPO}/git/ref/tags/v{APP_VERSION}")["object"]
    if tag["type"] == "tag":
        tag = api(f"repos/{REPO}/git/tags/{tag['sha']}")["object"]
    assert tag["sha"] == APP_TAG_SHA
    # These six cases were independently run against the same exact unsigned
    # installer on a native Windows ARM VM. The workflow strictly verifies the
    # previous report ZIP's identity and digest before this script reads it.
    core_path=Path("prior-core-report/windows-arm64-managed-migration-candidate.json")
    core=json.loads(core_path.read_text(encoding="utf-8"))
    assert core["candidateSourceSha"]==CANDIDATE_SOURCE_SHA
    assert core["unsignedCandidateInstallerSha256"]==integrity["sha256"]
    assert core["applicationPeMachine"]=="AA64"
    assert core["reusedCandidateArtifact"]==report["reusedCandidateArtifact"]
    cases={x["name"]:x for x in core["scenarios"]}
    assert set(cases)=={"fresh-managed","native-same-version","managed-x64-same-version-cancel",
                        "managed-x64-same-version-replacement","older-managed-x64",
                        "newer-managed-x64-no-downgrade"}
    assert cases["fresh-managed"]["machine"]=="ARM64"
    assert cases["native-same-version"]["alreadyLatest"] and cases["native-same-version"]["unchanged"]
    cancelled=cases["managed-x64-same-version-cancel"]
    assert cancelled["explicitArchitecturePrompt"] and cancelled["cancelled"] and cancelled["unchanged"]
    replaced=cases["managed-x64-same-version-replacement"]
    assert replaced["replacementMachine"]=="ARM64" and replaced["userConfirmed"]
    assert "yt-dlp update complete" in replaced["observedUi"]
    assert cases["older-managed-x64"]["replacementMachine"]=="ARM64"
    assert "yt-dlp update complete" in cases["older-managed-x64"]["observedUi"]
    assert cases["newer-managed-x64-no-downgrade"]["unchanged"]
    report["priorCoreReport"]={"runId":51911974780,"artifactId":17898515761,
        "zipSha256":"3395dcfa63ab7bac5d226237749a20500d680819b42ceefef57aef04de1a0205"}
    report["scenarios"]=core["scenarios"]
    current=core["latestToolVersion"]
    older=core["olderToolVersion"]
    newer=core["newerToolVersion"]
    assert len({current,older,newer})==3
    latest=api("repos/yt-dlp/yt-dlp/releases/latest")
    assert latest["tag_name"]==current,"Stable changed since prior report"
    older_release=api("repos/yt-dlp/yt-dlp/releases/tags/"+older)
    newer_release=api("repos/yt-dlp/yt-dlp-nightly-builds/releases/tags/"+newer)
    report["latestToolVersion"]=current
    report["olderToolVersion"]=older
    report["newerToolVersion"]=newer
    checkpoint()

    profile=Path(os.environ["APPDATA"])/"com.imsyy.yt-dlp-gui"
    assert not profile.exists(),"This is not a clean disposable CI profile"
    managed=profile/"yt-dlp.exe"
    with tempfile.TemporaryDirectory(prefix="ydl-arm89-source-",dir=DIR,ignore_cleanup_errors=True) as temp:
        root=Path(temp)
        system=root/"system"
        system.mkdir()
        external=system/"yt-dlp.exe"
        custom=root/"custom.exe"
        previous=root/"managed-older.exe"
        hashes={"x64":asset(latest,"yt-dlp.exe",external),
                "olderX64":asset(older_release,"yt-dlp.exe",previous),
                "newerX64":asset(newer_release,"yt-dlp.exe",custom)}
        assert all(hashes[k]==core["fixtureSha256"][k] for k in hashes)
        assert all(machine(path)==PE_AMD64 for path in (external,previous,custom))
        assert (version(previous),version(external),version(custom))==(older,current,newer)
        report["sourceFixtureSha256"]=hashes
        install_dir=root/"program"
        subprocess.run([str(nsis),"/S","/D="+str(install_dir)],check=True,timeout=240)
        app=install_dir/"yt-dlp-gui.exe"
        wait(app.is_file,"NSIS ARM64 app installation")
        assert machine(app)==PE_ARM64
        report["applicationPeMachine"]="AA64"
        profile.mkdir(parents=True,exist_ok=True)
        assert not managed.exists(),"Fresh CI managed location unexpectedly exists"
        shutil.copy2(previous,managed)
        env=os.environ.copy()
        env.update(WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={PORT}",
                   NO_PROXY="127.0.0.1,localhost,::1",PATH=str(system)+os.pathsep+env["PATH"])
        found=subprocess.check_output(["where.exe","yt-dlp"],env=env,cwd=app.parent,text=True,timeout=15)
        first=Path(found.splitlines()[0])
        assert first.resolve()==external.resolve(),f"Wrong first executable in app's exact PATH: {first!s}"
        print("Verified first where.exe result from app environment:",first.name,flush=True)
        def unchanged():
            assert sha256(managed)==hashes["olderX64"]
            assert sha256(external)==hashes["x64"]
            assert sha256(custom)==hashes["newerX64"]
        unchanged()
        with session(app,env) as s:
            s.status(older,"managed")
            if not s.cdp:
                wait(lambda:s.source_control("Built-in"),"actual managed first-row source")
            s.choose_source("Built-in","System PATH")
            state=s.status(current,"system")
            if state is not None:
                assert Path(state["path"]).resolve()==external.resolve()
            check_latest(s,external,hashes["x64"])
            unchanged()
            record("system-same-version",alreadyLatest=True,externalUnchanged=True,
                   managedUnchanged=True,distinctManagedVersion=older,systemVersion=current,
                   firstWherePathVerified=True,displayedSourceVerified=True,displayedVersionVerified=True,
                   directAppPathVerified=state is not None)
            s.choose_source("System PATH","Built-in")
            s.status(older,"managed")
            unchanged()
        with session(app,env,("--yt-dlp-path",str(custom))) as s:
            state=s.status(newer,"custom")
            if state is not None:
                assert not state["canUpdate"] and Path(state["path"]).resolve()==custom.resolve()
            else:
                wait(lambda:s.source_control("CLI path"),"actual first-row CLI source indicator",45)
            if s.cdp:
                assert not s.cdp.js("""
                  return [...document.querySelector('.tool-row-content').querySelectorAll('button')].some(b=>b.innerText.trim()==='Check for updates'&&!b.disabled);
                """)
            else:
                assert not s.ytdlp_buttons("Check for updates")
            unchanged()
            record("custom-cli",managedUpdateDisabled=True,customUnchanged=True,managedUnchanged=True,
                   externalUnchanged=True,distinctCustomVersion=newer,displayedSourceVerified=True,
                   displayedVersionVerified=True,directAppPathVerified=state is not None)
    assert api("repos/yt-dlp/yt-dlp/releases/latest")["tag_name"]==current,"Upstream latest changed during test"
    report["complete"]=True
    checkpoint()


if __name__=="__main__":
    main()
