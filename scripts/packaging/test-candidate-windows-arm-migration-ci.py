"""Native Windows ARM64 candidate check: exact independently built installer and official tools.
Does not download video/audio, sign/publish anything, or use an existing profile.
"""
import contextlib
import importlib.util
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
CANDIDATE_SOURCE_SHA = "69db8fd666ab360038c28dc62247edf8ee093f4b"
CANDIDATE_SOURCE_TREE = "4f63aa437766752e077327318d3b8661a01bf20e"
PE_ARM64, PE_AMD64 = 0xAA64, 0x8664
DIR = Path(os.environ["RUNNER_TEMP"])
PORT = 47657
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
DESKTOP = Desktop(backend="uia")
REPORT_PATH = Path("verification/windows-arm64-managed-migration-candidate.json")
report = {"appVersion": APP_VERSION, "baselineTagSha": APP_TAG_SHA,
          "candidateSourceSha": CANDIDATE_SOURCE_SHA, "candidateSourceTree": CANDIDATE_SOURCE_TREE,
          "scenarios": [], "complete": False}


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
            label = {"managed": "Built-in", "system": "System PATH", "custom": "CLI path"}[source]
            wait(lambda:self.cdp.js("""
                const [label,version]=arguments;
                const row=document.querySelector('.tool-row-content');
                return !!row && row.innerText.includes(label) &&
                  [...row.querySelectorAll('.tool-meta-row')].some(x=>x.innerText.includes(version));
            """, [label, expected]),"actual yt-dlp source and version displayed",45)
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


def seed_system_profile(root, app_user_data):
    # Microsoft documents WEBVIEW2_USER_DATA_FOLDER as an override for the UDF.
    # Confirm the app actually created storage there before touching that directory.
    helper_path = Path(__file__).with_name("seed-browser-storage.py")
    spec = importlib.util.spec_from_file_location("seed_storage", helper_path)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    destination = seed.find_leveldb(app_user_data)
    assert destination.resolve().is_relative_to(root.resolve())
    edge_candidates = [Path(os.environ[k]) / "Microsoft/Edge/Application/msedge.exe"
                       for k in ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432")
                       if os.environ.get(k)]
    browser = next((path for path in edge_candidates if path.is_file()), None)
    assert browser is not None, "Microsoft Edge executable unavailable on this CI runner"
    source = seed.seed_system_storage(browser, root / "edge-seed")
    # Wait for the actual WebView2 process to drop any old storage handles.
    old_storage = root / "webview-preseed-leveldb"
    assert not old_storage.exists()
    def move_disposable_storage():
        destination.rename(old_storage)
        return old_storage.is_dir() and not destination.exists()
    wait(move_disposable_storage, "disposable WebView2 storage released", 20)
    exclusions = {"LOCK", "LOG", "LOG.old"}
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns(*exclusions))
    copied = {p.relative_to(destination): sha256(p) for p in destination.rglob("*") if p.is_file()}
    expected = {p.relative_to(source): sha256(p) for p in source.rglob("*")
                if p.is_file() and p.name not in exclusions}
    assert copied == expected and Path("CURRENT") in copied
    report["persistedSystemSourceSeed"] = {"origin": seed.ORIGIN, "store": "setting",
        "source": "system", "secondBrowserReadVerified": True,
        "appUserDataFolderVerified": True, "copiedStorageFiles": len(copied)}
    checkpoint()
    print("Seeded only localStorage in the exact app's disposable WebView2 profile", flush=True)


def main():
    assert os.environ["GITHUB_REPOSITORY"] == REPO
    assert os.environ["RUNNER_OS"] == "Windows" and os.environ["RUNNER_ARCH"] == "ARM64"
    assert machine(Path(__import__("sys").executable)) == PE_ARM64, "Python not native ARM64"
    assert os.environ["EXPECTED_CANDIDATE_SHA"] == CANDIDATE_SOURCE_SHA
    def git(*args):
        return subprocess.check_output(["git",*args],text=True,timeout=15).strip()
    assert git("rev-parse","HEAD")==os.environ["GITHUB_SHA"]
    assert git("rev-parse","HEAD^")==CANDIDATE_SOURCE_SHA
    assert set(git("diff","--name-only","HEAD^","HEAD").splitlines()) == {
        ".github/workflows/verify-candidate-windows-arm-migration.yml",
        "scripts/packaging/seed-browser-storage.py",
        "scripts/packaging/test-candidate-windows-arm-migration-ci.py"}
    assert re.fullmatch(r"\d+",os.environ["EXPECTED_ARTIFACT_ID"])
    assert re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}",os.environ["EXPECTED_ARTIFACT_DIGEST"])
    assert re.fullmatch(r"[a-f0-9]{64}",os.environ["EXPECTED_INSTALLER_SHA256"])
    report["harnessSha"]=os.environ["GITHUB_SHA"]
    package = Path("candidate-package")
    integrity = json.loads((package / "candidate-integrity.json").read_text(encoding="utf-8-sig"))
    assert integrity["sourceSha"] == CANDIDATE_SOURCE_SHA
    assert integrity["sourceTree"] == CANDIDATE_SOURCE_TREE == os.environ["EXPECTED_CANDIDATE_TREE"]
    assert integrity["buildRunId"] == os.environ["GITHUB_RUN_ID"]
    assert integrity["buildRunAttempt"] == os.environ["GITHUB_RUN_ATTEMPT"]
    nsis = package / integrity["installer"]
    assert nsis.parent == package and nsis.name.endswith("arm64-setup.exe")
    assert sha256(nsis) == integrity["sha256"] == os.environ["EXPECTED_INSTALLER_SHA256"]
    report["candidateArtifact"] = {"runId": integrity["buildRunId"],
        "runAttempt": integrity["buildRunAttempt"], "artifactId": os.environ["EXPECTED_ARTIFACT_ID"],
        "artifactDigest": os.environ["EXPECTED_ARTIFACT_DIGEST"]}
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
        shutil.copy2(newer, custom)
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
            # Leave an older managed fixture while testing a same-version System
            # binary and a distinct newer CLI fixture in separate real profiles.
            shutil.copy2(previous, managed)
            s.refresh()
            s.status(older["tag_name"], "managed")
        older_version = older["tag_name"]
        newer_version = nightly["tag_name"]
        found=subprocess.check_output(["where.exe","yt-dlp"],env=env,cwd=app.parent,text=True,timeout=15)
        first=Path(found.splitlines()[0])
        assert first.resolve()==external.resolve(),f"Wrong first executable in app's exact PATH: {first!s}"
        print("Verified first where.exe result from app environment:",first.name,flush=True)
        def unchanged():
            assert sha256(managed)==hashes["olderX64"] and machine(managed)==PE_AMD64
            assert sha256(external)==hashes["x64"] and machine(external)==PE_AMD64
            assert sha256(custom)==hashes["newerX64"] and machine(custom)==PE_AMD64
        unchanged()
        system_webview = root / "system-webview"
        assert not system_webview.exists()
        system_env = dict(env, WEBVIEW2_USER_DATA_FOLDER=str(system_webview))
        with session(app,system_env) as s:
            s.status(older_version,"managed")
            if not s.cdp:
                wait(lambda:s.source_control("Built-in"),"actual managed first-row source")
            unchanged()
        seed_system_profile(root, system_webview)
        with session(app,system_env) as s:
            state=s.status(current,"system")
            stale_guard_verified=False
            if state is None:
                wait(lambda:s.source_control("System PATH"),"actual system first-row source",45)
            else:
                assert Path(state["path"]).resolve()==external.resolve()
                check=s.cdp.invoke("check_tool_update", {"tool":"yt-dlp"})
                assert (check["currentVersion"]==check["latestVersion"]==current
                        and not check["updateAvailable"] and not check["nativeArchitectureUpgrade"]),check
                # Direct boundary check, if debugging is available: a stale
                # managed confirmation must reject, not launch the system updater.
                rejected=s.cdp.js("""
                  return (async()=>{
                    try {
                      const value=await window.__TAURI_INTERNALS__.invoke("update_ytdlp",
                        {expectedSource:"managed",expectedChannel:"stable"});
                      return {rejected:false,value};
                    } catch (error) { return {rejected:true,error:String(error)}; }
                  })();
                """)
                assert rejected["rejected"] and "err_tool_update_not_supported:yt-dlp" in rejected["error"],rejected
                stale_guard_verified=True
            check_latest(s,external,hashes["x64"])
            unchanged()
            record("system-same-version",alreadyLatest=True,externalUnchanged=True,
                   managedUnchanged=True,distinctManagedVersion=older_version,systemVersion=current,
                   firstWherePathVerified=True,displayedSourceVerified=True,displayedVersionVerified=True,
                   persistedSourceSeedVerified=True,directAppPathVerified=state is not None,
                   directStaleGuardVerified=stale_guard_verified)
        custom_env = dict(env, WEBVIEW2_USER_DATA_FOLDER=str(root/"custom-webview"))
        with session(app,custom_env,("--yt-dlp-path",str(custom))) as s:
            state=s.status(newer_version,"custom")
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
                   externalUnchanged=True,distinctCustomVersion=newer_version,displayedSourceVerified=True,
                   displayedVersionVerified=True,directAppPathVerified=state is not None)
    assert api("repos/yt-dlp/yt-dlp/releases/latest")["tag_name"]==current,"Upstream latest changed during test"
    assert {x["name"] for x in report["scenarios"]} == {
        "fresh-managed","native-same-version","managed-x64-same-version-cancel",
        "managed-x64-same-version-replacement","older-managed-x64",
        "newer-managed-x64-no-downgrade","system-same-version","custom-cli"}
    assert len(report["scenarios"]) == 8
    report["complete"]=True
    checkpoint()


if __name__=="__main__":
    main()
