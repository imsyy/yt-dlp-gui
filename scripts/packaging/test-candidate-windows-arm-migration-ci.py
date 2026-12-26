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
import win32clipboard
import win32con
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


def clipboard_text():
    win32clipboard.OpenClipboard()
    try:
        return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()


def sentinel_clipboard():
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText("ydl-arm-source-probe", win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
    return True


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

    def matching_text(self, fragment):
        if self.cdp:
            return self.cdp.js("return document.body.innerText.split('\\n').filter(x=>x.includes(arguments[0]));", [fragment])
        return [c.element_info.name for c in self.win.descendants()
                if fragment in (c.element_info.name or "") and self.visible(c)]

    def tool_ready(self):
        if self.cdp:
            return self.cdp.js("""
              const row=document.querySelector('.tool-row-content');
              return [...(row?.querySelectorAll('button')??[])].some(
                b=>b.innerText.trim()==='Check for updates' && !b.disabled && b.getAttribute('aria-disabled')!=='true');
            """)
        return bool(self.ytdlp_buttons("Check for updates"))

    def confirm(self, action="Update"):
        # Make sure the same actual confirmation is still visible before retrying UIA.
        title = "Update available for yt-dlp"
        wait(lambda: self.text(title), "actual update confirmation", 45)
        self.click(action, physical=not self.cdp)
        try:
            wait(lambda: not self.text(title), "confirmation dismissed after click", 5)
        except RuntimeError:
            assert self.text(title), "unexpected confirmation state"
            self.click(action, physical=False)
            wait(lambda: not self.text(title), "confirmation dismissed on safe retry", 10)
        print(f"Actual update {action} confirmation dismissed", flush=True)

    def wait_replacement(self, managed, expected_hash, scenario):
        deadline = time.monotonic() + 180
        observed = set()
        while time.monotonic() < deadline:
            try:
                if managed.is_file() and sha256(managed) == expected_hash:
                    break
            except OSError:
                pass
            with contextlib.suppress(Exception):
                for phrase in ("Downloading files", "Installing and validating", "Running tool updater",
                               "yt-dlp update complete", "yt-dlp operation failed"):
                    for message in self.matching_text(phrase):
                        if message not in observed:
                            observed.add(message)
                            print(f"{scenario}: UI {message}", flush=True)
                if any("yt-dlp operation failed" in message for message in observed):
                    break
            time.sleep(0.5)
        if managed.is_file() and sha256(managed) == expected_hash:
            wait(self.tool_ready, "managed tool update operation settled", 45)
            return sorted(observed)
        # Test-profile files only. No credentials, media or existing user data.
        files = {}
        for path in (managed, managed.with_name("yt-dlp.download.exe"),
                     managed.with_name("yt-dlp.backup.exe")):
            if path.is_file():
                item = {"size": path.stat().st_size}
                with contextlib.suppress(OSError):
                    item["sha256"] = sha256(path)
                with contextlib.suppress(Exception):
                    item["machine"] = hex(machine(path))
                files[path.name] = item
        report["failedReplacement"] = {"scenario": scenario, "observedUi": sorted(observed), "files": files}
        checkpoint()
        raise RuntimeError(f"{scenario}: actual replacement not verified; see observed UI and test file report")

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

    def verify_tool_path(self, expected):
        if self.cdp:
            actual=self.cdp.invoke("get_ytdlp_status")["path"]
        else:
            # The UI's n-ellipsis may expose only a truncated path in UIA. Use the
            # adjacent actual Copy button, which copies statuses[tool.key].path.
            labels=[x for x in self.win.descendants()
                    if (x.element_info.name or "").strip()=="Path" and self.visible(x)]
            assert labels,"No visible Path label in tool manager"
            path_label=min(labels,key=lambda x:x.rectangle().top)
            y=path_label.rectangle().mid_point().y
            def path_copy():
                return next((x for x in self.win.descendants(control_type="Button")
                             if (x.element_info.name or "").strip()=="Copy" and x.is_enabled()
                             and self.visible(x) and abs(x.rectangle().mid_point().y-y)<16),None)
            control=wait(path_copy,"yt-dlp actual Path Copy button",20)
            wait(sentinel_clipboard,"clipboard sentinel",10)
            control.click_input()
            actual=wait(lambda:(value:=clipboard_text()) and value!="ydl-arm-source-probe" and value,
                        "actual copied yt-dlp path",15)
        assert Path(actual).resolve()==expected.resolve(),f"Unexpected actual tool path: {actual!r}"
        print("Actual yt-dlp path verified:",expected.name,flush=True)
        return actual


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
    wait(surface.tool_ready, "managed installation settled", 45)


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
        x64, arm, previous, newer = (root / s for s in ("same-x64.exe", "same-arm.exe", "older-x64.exe", "newer-x64.exe"))
        nightly = api("repos/yt-dlp/yt-dlp-nightly-builds/releases/latest")
        assert re.fullmatch(r"\d+(?:\.\d+)+", nightly["tag_name"])
        assert [int(x) for x in nightly["tag_name"].split(".")] > [int(x) for x in current.split(".")], "Need a known newer x64 fixture to prove no downgrade"
        hashes = {
            "x64": asset(latest, "yt-dlp.exe", x64),
            "arm64": asset(latest, "yt-dlp_arm64.exe", arm),
            "olderX64": asset(older, "yt-dlp.exe", previous),
            "newerX64": asset(nightly, "yt-dlp.exe", newer)
        }
        assert machine(x64)==PE_AMD64 and machine(arm)==PE_ARM64 and machine(previous)==PE_AMD64
        assert version(x64)==version(arm)==current and version(previous)==older["tag_name"]
        assert machine(newer)==PE_AMD64 and version(newer)==nightly["tag_name"]
        report["newerToolVersion"] = nightly["tag_name"]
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
                assert same["currentVersion"]==same["latestVersion"]==current and same["updateAvailable"] and same["nativeArchitectureUpgrade"], same
            s.click("Check for updates", tool=True)
            wait(lambda: s.text("Update available for yt-dlp"), "actual same-version architecture confirmation", 45)
            wait(lambda: s.matching_text(f"{current} (x64)") and s.matching_text(f"{current} (ARM64)"),
                 "dialog explicitly distinguishes current x64 and latest ARM64", 15)
            assert machine(managed)==PE_AMD64 and sha256(managed)==hashes["x64"]
            s.confirm("Cancel")
            assert machine(managed)==PE_AMD64 and sha256(managed)==hashes["x64"]
            record("managed-x64-same-version-cancel", explicitArchitecturePrompt=True,
                   cancelled=True, unchanged=True, directIpc=s.cdp is not None)
            s.click("Check for updates", tool=True)
            wait(lambda: s.matching_text(f"{current} (x64)") and s.matching_text(f"{current} (ARM64)"),
                 "same-version explicit architecture dialog reopens", 45)
            s.confirm()
            observed=s.wait_replacement(managed, hashes["arm64"], "same-version-architecture-upgrade")
            assert machine(managed)==PE_ARM64 and version(managed)==current
            record("managed-x64-same-version-replacement", replacementMachine="ARM64", version=current,
                   userConfirmed=True, observedUi=observed)
            shutil.copy2(previous, managed)
            s.refresh()
            s.status(older["tag_name"], "managed")
            s.click("Check for updates", tool=True)
            wait(lambda: s.text("Update available for yt-dlp"), "actual older update confirmation", 45)
            wait(lambda: s.matching_text(older["tag_name"]) and s.matching_text(current),
                 "ordinary newer update confirmation includes both versions", 15)
            s.confirm()
            observed=s.wait_replacement(managed, hashes["arm64"], "older-managed-x64")
            assert machine(managed)==PE_ARM64 and version(managed)==current
            record("older-managed-x64", updateAvailable=True, replacementMachine="ARM64", version=current,
                   observedUi=observed)
            shutil.copy2(newer, managed)
            s.refresh()
            s.status(nightly["tag_name"], "managed")
            check_latest(s, managed, hashes["newerX64"])
            assert machine(managed)==PE_AMD64 and version(managed)==nightly["tag_name"]
            record("newer-managed-x64-no-downgrade", unchanged=True, version=nightly["tag_name"])
            # Distinct versions are vital: otherwise selecting the wrong source
            # could appear successful. Keep managed older, external current x64.
            shutil.copy2(previous, managed)
            s.refresh()
            s.status(older["tag_name"], "managed")
            s.verify_tool_path(managed)
            s.choose_source("Built-in", "System PATH")
            s.status(current, "system")
            s.verify_tool_path(external)
            check_latest(s, external, hashes["x64"])
            assert sha256(managed)==hashes["olderX64"] and machine(external)==PE_AMD64
            record("system-same-version", alreadyLatest=True, externalUnchanged=True,
                   managedUnchanged=True, actualPathVerified=True,
                   distinctManagedVersion=older["tag_name"])
            s.choose_source("System PATH", "Built-in")
            s.status(older["tag_name"],"managed")
            s.verify_tool_path(managed)
        with session(app, env, ("--yt-dlp-path", str(custom))) as s:
            state=s.status(current, "custom")
            if state is not None:
                assert not state["canUpdate"]
            s.verify_tool_path(custom)
            wait(lambda:s.text("CLI path"), "custom source has no managed update button")
            if s.cdp:
                assert not s.cdp.js("""
                  return [...document.querySelector('.tool-row-content').querySelectorAll('button')].some(b=>b.innerText.trim()==='Check for updates' && !b.disabled);
                """)
            else:
                assert not s.ytdlp_buttons("Check for updates")
            assert sha256(custom)==hashes["x64"] and sha256(managed)==hashes["olderX64"]
            record("custom-cli", managedUpdateDisabled=True, customUnchanged=True,
                   managedUnchanged=True, actualPathVerified=True)
    assert api("repos/yt-dlp/yt-dlp/releases/latest")["tag_name"] == current, "Upstream latest changed during test"
    report["complete"] = True
    checkpoint()


if __name__=="__main__":
    main()
