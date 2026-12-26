"""Native Windows ARM64 baseline check: real public installer and real official tools.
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
APP_RELEASE_ID = 497072028
APP_INSTALLER = "YDL.GUI_1.2.0_arm64-setup.exe"
APP_SHA256 = "d9e5b7ca1abe5afd0b46678c4a99fff3f78512a73e84cfe2ea5ac0c719bd4289"
PE_ARM64, PE_AMD64 = 0xAA64, 0x8664
DIR = Path(os.environ["RUNNER_TEMP"])
PORT = 47657
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
DESKTOP = Desktop(backend="uia")
REPORT_PATH = Path("verification/windows-arm64-managed-migration.json")
report = {"appVersion": APP_VERSION, "tagSha": APP_TAG_SHA, "releaseId": APP_RELEASE_ID,
          "installerSha256": APP_SHA256, "scenarios": [], "complete": False}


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
                     if c.element_info.name.strip() == label and (kind is None or c.element_info.control_type == kind)
                     and self.visible(c)), None)

    def text(self, label):
        if self.cdp:
            return self.cdp.js("return document.body.innerText.includes(arguments[0]);", [label])
        return self.find(label) is not None

    def button(self, label, *, tool=False):
        if self.cdp:
            scope = ".tool-row-content" if tool else "body"
            return self.cdp.js("""
                const [scope,label]=arguments;
                const node=document.querySelector(scope);
                const b=[...(node?.querySelectorAll('button')??[])].find(x=>x.innerText.trim()===label&&!x.disabled);
                if(!b)return false;b.click();return true;
            """, [scope, label])

        candidates = [x for x in self.win.descendants(control_type="Button")
                      if x.element_info.name.strip() == label and x.is_enabled() and self.visible(x)]
        if not candidates:
            return False
        # yt-dlp is always the first card in the source's ToolManager.
        c = min(candidates, key=lambda x: x.rectangle().top) if tool else candidates[0]
        with contextlib.suppress(Exception):
            c.iface_scroll_item.ScrollIntoView()
        try:
            c.iface_invoke.Invoke()
        except Exception:
            c.click_input()
        return True

    def click(self, label, *, tool=False):
        wait(lambda: self.button(label, tool=tool), f"real button {label}", 35)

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
        wait(lambda:self.text(expected), "UI tool version")
        return None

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
        else:
            control = wait(lambda:self.find(old), "source "+old)
            control.click_input()
            option = wait(lambda:self.find(new), "source option "+new)
            option.click_input()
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


def native_install(surface, managed, expected, expected_hash):
    surface.click("Download", tool=True)
    wait(lambda: managed.is_file() and sha256(managed)==expected_hash, "official managed install", 180)
    assert machine(managed)==PE_ARM64 and version(managed)==expected
    wait(lambda: surface.text(expected), "installed version visible", 35)


def check_latest(surface, path, expected_hash):
    wait(lambda: not surface.text("Already up to date"), "prior update message cleared", 10)
    surface.click("Check for updates", tool=True)
    wait(lambda: surface.text("Already up to date"), "actual Settings Already up to date response", 45)
    assert sha256(path)==expected_hash


def main():
    assert os.environ["GITHUB_REPOSITORY"] == REPO
    assert os.environ["RUNNER_OS"] == "Windows" and os.environ["RUNNER_ARCH"] == "ARM64"
    assert machine(Path(__import__("sys").executable)) == PE_ARM64, "Python not native ARM64"
    exact = api(f"repos/{REPO}/releases/tags/v{APP_VERSION}")
    assert exact["id"] == APP_RELEASE_ID and not exact["draft"] and not exact["prerelease"]
    tag = api(f"repos/{REPO}/git/ref/tags/v{APP_VERSION}")["object"]
    if tag["type"] == "tag":
        tag = api(f"repos/{REPO}/git/tags/{tag['sha']}")["object"]
    assert tag["sha"] == APP_TAG_SHA
    latest = api("repos/yt-dlp/yt-dlp/releases/latest")
    current = latest["tag_name"]
    releases = api("repos/yt-dlp/yt-dlp/releases?per_page=10")
    older = next(r for r in releases if not r["draft"] and not r["prerelease"] and
                 re.fullmatch(r"\d+(?:\.\d+)+", r["tag_name"]) and
                 [int(x) for x in r["tag_name"].split(".")] < [int(x) for x in current.split(".")])
    assert re.fullmatch(r"\d+(?:\.\d+)+", current)
    report["latestToolVersion"] = current
    report["olderToolVersion"] = older["tag_name"]
    checkpoint()
    profile = Path(os.environ["APPDATA"]) / "com.imsyy.yt-dlp-gui"
    assert not profile.exists(), "This is not a clean disposable CI profile"
    managed = profile / "yt-dlp.exe"
    with tempfile.TemporaryDirectory(prefix="ydl-arm89-", dir=DIR, ignore_cleanup_errors=True) as temp:
        root = Path(temp)
        nsis = root / APP_INSTALLER
        assert asset(exact, APP_INSTALLER, nsis) == APP_SHA256
        x64, arm, previous = (root / s for s in ("same-x64.exe", "same-arm.exe", "older-x64.exe"))
        hashes = {
            "x64": asset(latest, "yt-dlp.exe", x64),
            "arm64": asset(latest, "yt-dlp_arm64.exe", arm),
            "olderX64": asset(older, "yt-dlp.exe", previous)
        }
        assert machine(x64)==PE_AMD64 and machine(arm)==PE_ARM64 and machine(previous)==PE_AMD64
        assert version(x64)==version(arm)==current and version(previous)==older["tag_name"]
        report["fixtureSha256"] = hashes
        checkpoint()
        system = root / "system"
        system.mkdir()
        external = system / "yt-dlp.exe"
        shutil.copy2(x64, external)
        custom = root / "custom.exe"
        shutil.copy2(x64, custom)
        install_dir=root / "program"
        subprocess.run([str(nsis), "/S", "/D="+str(install_dir)], check=True, timeout=240)
        app=install_dir/"yt-dlp-gui.exe"
        wait(app.is_file, "NSIS ARM64 app installation")
        assert machine(app)==PE_ARM64
        report["applicationPeMachine"] = "AA64"
        env = os.environ.copy()
        # No sign-in, no media URLs, local-only debugger, prepended disposable PATH fixture.
        env.update(WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={PORT}",
                   NO_PROXY="127.0.0.1,localhost,::1", PATH=str(system)+os.pathsep+env["PATH"])
        with session(app, env) as s:
            assert not managed.exists()
            native_install(s, managed, current, hashes["arm64"])
            record("fresh-managed", machine="ARM64", version=current, ui="CDP" if s.cdp else "UIA")
            check_latest(s, managed, hashes["arm64"])
            record("native-same-version", alreadyLatest=True, unchanged=True)
            shutil.copy2(x64, managed)
            s.refresh()
            s.status(current, "managed")
            if s.cdp:
                same=s.cdp.invoke("check_tool_update", {"tool":"yt-dlp"})
                assert same["currentVersion"]==same["latestVersion"]==current and not same["updateAvailable"], same
            check_latest(s, managed, hashes["x64"])
            assert machine(managed)==PE_AMD64 and version(managed)==current
            record("managed-x64-same-version", alreadyLatest=True, machine="AMD64", unchanged=True,
                   directIpc=s.cdp is not None)
            shutil.copy2(previous, managed)
            s.refresh()
            s.status(older["tag_name"], "managed")
            s.click("Check for updates", tool=True)
            wait(lambda: s.text("Update available for yt-dlp"), "actual update confirmation", 45)
            s.click("Update")
            wait(lambda: sha256(managed)==hashes["arm64"], "actual older-to-native update", 180)
            assert machine(managed)==PE_ARM64 and version(managed)==current
            record("older-managed-x64", updateAvailable=True, replacementMachine="ARM64", version=current)
            s.choose_source("Built-in", "System PATH")
            state=s.status(current, "system")
            if state is not None:
                assert Path(state["path"])==external
            check_latest(s, external, hashes["x64"])
            assert sha256(managed)==hashes["arm64"]
            record("system-same-version", alreadyLatest=True, externalUnchanged=True,
                   managedUnchanged=True)
            s.choose_source("System PATH", "Built-in")
        with session(app, env, ("--yt-dlp-path", str(custom))) as s:
            state=s.status(current, "custom")
            if state is not None:
                assert not state["canUpdate"] and Path(state["path"])==custom
            wait(lambda:s.text("CLI path"), "custom source has no managed update button")
            assert sha256(custom)==hashes["x64"] and sha256(managed)==hashes["arm64"]
            record("custom-cli", managedUpdateDisabled=True, customUnchanged=True)
    assert api("repos/yt-dlp/yt-dlp/releases/latest")["tag_name"] == current, "Upstream latest changed during test"
    report["complete"] = True
    checkpoint()


if __name__=="__main__":
    main()
