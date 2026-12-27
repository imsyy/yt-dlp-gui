"""Generate and verify Chromium localStorage through a fresh test-only browser.

The actual Tauri app is never altered. The browser profile and destination are
both disposable; only its Local Storage LevelDB is copied.
"""
import base64
import contextlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request
from urllib.parse import urlparse

import websocket

ORIGIN = "http://tauri.localhost"
URL = ORIGIN + "/"
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def until(fn, label, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = fn()
            if result:
                return result
        except (OSError, ValueError, IndexError):
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Timed out: {label}")


def find_leveldb(profile):
    candidates = [p for p in profile.rglob("leveldb")
                  if p.is_dir() and p.parent.name == "Local Storage"
                  and (p / "CURRENT").is_file()]
    assert len(candidates) == 1, ("Unexpected storage directories", candidates)
    assert candidates[0].resolve().is_relative_to(profile.resolve())
    return candidates[0]


class Page:
    def __init__(self, ws):
        self.ws = ws
        self.seq = 0
        self.pending = set()

    def send(self, method, params=None):
        self.seq += 1
        self.ws.send(json.dumps({"id": self.seq, "method": method, "params": params or {}}))
        return self.seq

    def call(self, method, params=None):
        target = self.send(method, params)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            message = json.loads(self.ws.recv())
            if message.get("method") == "Fetch.requestPaused":
                event = message["params"]
                assert event["request"]["url"].startswith(URL), event["request"]["url"]
                reply = self.send("Fetch.fulfillRequest", {
                    "requestId": event["requestId"], "responseCode": 200,
                    "responseHeaders": [{"name": "Content-Type", "value": "text/html"}],
                    "body": base64.b64encode(b"<!doctype html><title>Isolated settings seed</title>").decode(),
                })
                self.pending.add(reply)
            elif message.get("id") in self.pending:
                self.pending.remove(message["id"])
                assert "error" not in message, message
            elif message.get("id") == target:
                assert "error" not in message, message
                return message["result"]
        raise RuntimeError(f"Timed out waiting for {method}")


def debug_page(profile):
    port_file = profile / "DevToolsActivePort"
    if not port_file.is_file():
        return None
    port = int(port_file.read_text().splitlines()[0])
    with DIRECT.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
        return next((p["webSocketDebuggerUrl"] for p in json.load(response)
                     if p.get("type") == "page" and p.get("webSocketDebuggerUrl")), None)


def browser_read_write(browser, profile, value=None, extra_flags=()):
    # A second process must discover its own debugging port, not a stale one.
    (profile / "DevToolsActivePort").unlink(missing_ok=True)
    command = [str(browser), "--headless=new", "--no-first-run", "--no-default-browser-check",
               "--disable-background-networking", "--disable-component-update",
               "--no-proxy-server", "--remote-debugging-port=0",
               f"--user-data-dir={profile}", *extra_flags, "about:blank"]
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        def endpoint_if_running():
            assert process.poll() in (None, 0), f"Disposable browser exited early: {process.returncode}"
            return debug_page(profile)
        endpoint = until(endpoint_if_running, "disposable browser page")
        endpoint_url = urlparse(endpoint)
        assert endpoint_url.scheme == "ws" and endpoint_url.hostname in ("127.0.0.1", "localhost")
        with contextlib.closing(websocket.create_connection(endpoint, timeout=20,
                suppress_origin=True, http_no_proxy=["127.0.0.1", "localhost"])) as ws:
            page = Page(ws)
            page.call("Fetch.enable", {"patterns": [{"urlPattern": URL + "*"}]})
            navigation = page.call("Page.navigate", {"url": URL})
            assert not navigation.get("errorText"), navigation

            def evaluate(expression):
                result = page.call("Runtime.evaluate", {
                    "expression": expression, "returnByValue": True,
                })
                assert "exceptionDetails" not in result, result
                return result["result"].get("value")

            until(lambda: evaluate(f"location.origin === {json.dumps(ORIGIN)} && document.readyState !== 'loading'"),
                  "exact isolated Tauri origin")
            if value is not None:
                # Pinia's persist plugin stores the setting object under the store ID.
                evaluate(f"localStorage.setItem('setting', {json.dumps(value)})")
            actual = evaluate("localStorage.getItem('setting')")
            # Browser.close can disconnect before delivering its response.
            with contextlib.suppress(websocket.WebSocketConnectionClosedException, ValueError):
                page.call("Browser.close")
        process.wait(timeout=25)
        assert process.returncode == 0, process.returncode

        # Edge can hand work to an actual browser process behind its launcher.
        # A successful next read must reopen disk state, not reuse that process.
        def debugger_closed():
            try:
                with DIRECT.open(f"http://127.0.0.1:{endpoint_url.port}/json/list", timeout=2):
                    return False
            except OSError:
                return True
        until(debugger_closed, "disposable browser debugger closed", 20)
        return actual
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def seed_system_storage(browser, profile, extra_flags=()):
    assert not profile.exists(), "Only a fresh disposable profile may be seeded"
    value = json.dumps({"locale": "en-US", "ytdlpSource": "system", "autoCheckUpdate": False})
    assert browser_read_write(browser, profile, value, extra_flags) == value
    assert browser_read_write(browser, profile, None, extra_flags) == value
    print("Chromium persisted source verified by a second process at", ORIGIN, flush=True)
    # Edge may also create extension storage; only the verified page origin uses
    # the main Default profile's Local Storage database.
    storage = profile / "Default" / "Local Storage" / "leveldb"
    assert (storage / "CURRENT").is_file(), "Missing main profile storage"
    assert storage.resolve().is_relative_to(profile.resolve())
    return storage
