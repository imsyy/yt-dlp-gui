"""Publish only the exact v1.3.0 draft after all required reports pass. No ref/asset writes."""
import hashlib
import json
import os
import pathlib
import re
import subprocess
import tempfile
import time
import zipfile

REPO = "imsyy/yt-dlp-gui"
TAG = "v1.3.0"
SHA = "212d14c2a4c057edbb0d7df829a2dfff4e61c584"
DRAFT_ID = 500533099
RELEASE_RUN = 52251951569
VERIFY_RUN = 52289695149
VERIFY_SHA = "277820295662d3af8a257bf650ede29cbd3ba41e"
BODY_SHA = "3dc34befb92ebedfaaac548f125b734ec75340150eb46bd6cec05329a19c6e6e"
MANIFEST_SHA = "9111437a74bf5cedd3b8a1f47c249646249ccd3179dcc82b05b870fb27f164b1"
REPORTS = {
    "v130-draft-verification": (VERIFY_RUN, VERIFY_SHA, 18047448517, "5f741d383afd860e2fbad74e77a00535288d20f2392f547f7bcb0dd5a17abd1d", "report.json"),
    "v130-linux-appimage-upgrade-smoke": (VERIFY_RUN, VERIFY_SHA, 18048885502, "ea57688e6d883c7d878b6bd89b9e6007d29c64be9c45d7f7fc2c28cf93fde220", "linux-appimage-upgrade.json"),
    "v130-linux-deb-arm64-smoke": (VERIFY_RUN, VERIFY_SHA, 18048830343, "10a8e9f69bb155c4a28af0d8318d6a92fa4e9aca5f9dd60b7b411fe4fc5d6b7d", "linux-deb-arm64.json"),
    "v130-linux-deb-amd64-smoke": (VERIFY_RUN, VERIFY_SHA, 18047337655, "532e6979c03cd827c7da4d793aaf8f1f8cae3dcd2b5e0defba41e127176bb976", "linux-deb-amd64.json"),
    "v130-windows-x64-nsis-upgrade-smoke": (VERIFY_RUN, VERIFY_SHA, 18046733344, "23b1836c65136565702e7478b60ae8bc4e377200cb33ae5c68063ef5f7e6c9fe", "windows-x64-nsis-upgrade.json"),
}

def sha256(data):
    return hashlib.sha256(data).hexdigest()

def gh(path, *, output=None, asset=False, publish=False):
    assert path.startswith(f"repos/{REPO}/")
    if publish:
        assert path == f"repos/{REPO}/releases/{DRAFT_ID}" and output is None and not asset
    args = ["gh", "api", "--method", "PATCH" if publish else "GET", "--hostname", "github.com",
            "-H", "Accept: application/octet-stream" if asset else "Accept: application/vnd.github+json",
            "-H", "X-GitHub-Api-Version: 2022-11-28", path]
    if publish:
        args += ["-f", f"tag_name={TAG}", "-f", f"target_commitish={SHA}", "-F", "draft=false", "-F", "prerelease=false", "-f", "make_latest=true"]
    if output is not None:
        with pathlib.Path(output).open("wb") as f:
            subprocess.run(args, check=True, stdout=f)
        return
    return json.loads(subprocess.check_output(args))

def check_run(run_id, expected_sha, branch, expected_jobs, *, conclusion="success"):
    run = gh(f"repos/{REPO}/actions/runs/{run_id}")
    assert run["head_sha"] == expected_sha and run["head_branch"] == branch
    assert run["status"] == "completed" and run["conclusion"] == conclusion
    jobs = gh(f"repos/{REPO}/actions/runs/{run_id}/jobs?per_page=100")["jobs"]
    assert len(jobs) == len(expected_jobs)
    by_name = {j["name"]: j for j in jobs}
    assert set(by_name) == set(expected_jobs)
    for name, (expected_id, result) in expected_jobs.items():
        j = by_name[name]
        assert j["status"] == "completed" and j["conclusion"] == result and j["id"] == expected_id, name

def verify_tag():
    tag = gh(f"repos/{REPO}/git/ref/tags/{TAG}")["object"]
    assert tag["type"] == "commit" and tag["sha"] == SHA
    assert gh(f"repos/{REPO}/git/ref/heads/master")["object"]["sha"] == SHA

def load_reports(tmp):
    result = {}
    for name, (run_id, expected_sha, artifact_id, digest, filename) in REPORTS.items():
        assert re.fullmatch(r"[0-9a-f]{64}", digest)
        info = gh(f"repos/{REPO}/actions/artifacts/{artifact_id}")
        assert info["name"] == name and info["id"] == artifact_id and not info["expired"]
        assert info["digest"] == "sha256:" + digest
        assert info["workflow_run"]["id"] == run_id and info["workflow_run"]["head_sha"] == expected_sha
        archive = tmp / (name + ".zip")
        gh(f"repos/{REPO}/actions/artifacts/{artifact_id}/zip", output=archive)
        assert sha256(archive.read_bytes()) == digest
        with zipfile.ZipFile(archive) as z:
            assert z.testzip() is None and z.namelist() == [filename], name
            result[name] = json.loads(z.read(filename))
    return result

def check_report_identity(r, *, static=False):
    assert r["tag"] == TAG and r["tag_sha"] == SHA
    assert r["release_id"] == DRAFT_ID and r["manifest_sha256"] == MANIFEST_SHA
    assert (r["release_run"]["run_id"] if static else r["release_run_id"]) == RELEASE_RUN

def check_report_values(r, keys):
    for k in keys:
        assert r[k] is True, k

def check_reports(rr):
    report = rr["v130-draft-verification"]
    check_report_identity(report, static=True)
    assert report["repo"] == REPO and report["draft"] is True
    assert report["body_sha256"] == BODY_SHA
    assert report["signature_count"] == 10 and len(report["updater_selectors"]) == 16
    assert len(report["assets"]) == 23 and len(report["ci_package_matches"]) == 9 and len(report["ci_signature_matches"]) == 1
    assert report["assets"]["latest.json"]["sha256"] == MANIFEST_SHA
    for label, selector, digest, stock in [
        ("linux-appimage-upgrade-smoke","linux-x86_64-appimage","657971d992a0ae2f45a868b81e0d4a1e5e785968e80f12ac3e0dc29f32901a41","ec2a5d41e35b9f3332b520a3d199db1ffb3a241edd69dc231c5ba6fa3bd9df9c"),
        ("linux-deb-amd64-smoke","linux-x86_64-deb","4a6f5c0a860cb6b776680a45875810b7f874322f369147eebbebae519e126af4","93b4f24e4bd1a1b3f59579d31b341e8c353416a029174013ff5c77414e554256"),
        ("linux-deb-arm64-smoke","linux-aarch64-deb","b17c6d077cf7a2a3fa659f98e53561ccc8176978d689c2bceeac5cc1660f582e","2764da526ad16472b6ddd887e8bd7bc45c1f3065eb27e8deab7b580c67bc81a4"),
        ("windows-x64-nsis-upgrade-smoke","windows-x86_64-nsis","1ffeca8cc0c2fbff429c8edb43a24322474613e4113c5d61063a57e89658631a","508c6a235b4df3dcd9f2eea336c0d6014a0b9a31d180391b497f960771a9acfb"),
    ]:
        r = rr["v130-"+label]
        check_report_identity(r)
        name = report["updater_selectors"][selector]
        assert r["candidate_sha256"] == digest == report["assets"][name]["sha256"] == report["ci_package_matches"][name]["sha256"]
        assert r["actual_version"] == "1.3.0"
        check_report_values(r, ["candidate_relaunch","prior_setting_history_task_file_preserved","manual_mark_relaunch_persisted"])
        assert r["stock_sha256"] == stock
        assert r["schema7_archive_preserved"] is True
        if label.startswith("linux-appimage"):
            check_report_values(r, ["same_path_and_filename","stock_abi_python_probe_healthy"])
            assert r["executable_mode"] == "0o755" and set(r["dual_stream_mux_and_toolbox_sha256"]) == {"local","managed"}
        if label.startswith("linux-deb"):
            assert r["architecture"] == ("arm64" if "arm64" in label else "amd64")
            assert r["actual_managed_setting"] is True and re.fullmatch(r"[0-9a-f]{64}",r["merged_media_sha256"])
            assert set(r["tools"]) == {"yt-dlp-stable","yt-dlp-nightly","yt-dlp-master","deno","ffmpeg","ffprobe"}
        if label.startswith("windows"):
            assert r["same_install_path"] is True
            assert r["verification_modes"] == ["stock-UIA","candidate-UIA","relaunch-UIA"]
    return report

def main():
    assert os.environ["GITHUB_REPOSITORY"] == REPO
    assert os.environ["GITHUB_REF"] == "refs/heads/ci/publish-v1.3.0"
    verify_tag()
    check_run(RELEASE_RUN, SHA, TAG, {
        "verify-tag": (161677842823,"success"),
        "release (windows-latest, x86_64-pc-windows-msvc)": (161677843351,"success"),
        "release (windows-latest, aarch64-pc-windows-msvc)": (161677901026,"success"),
        "release (macos-latest, aarch64-apple-darwin)": (161677842390,"success"),
        "release (macos-latest, x86_64-apple-darwin)": (161677843783,"success"),
        "release (ubuntu-22.04, x86_64-unknown-linux-gnu)": (161677914653,"success"),
        "release (ubuntu-22.04-arm, aarch64-unknown-linux-gnu)": (161677897903,"success")})
    # All five immutable validation jobs must be successful.
    check_run(VERIFY_RUN, VERIFY_SHA, "test/v130-draft-verification", {
        "verify":(161709902259,"success"),
        "linux-appimage-upgrade":(161710447052,"success"),
        "linux-deb-smoke (ubuntu-22.04-arm, arm64, aarch64-unknown-linux-gnu)":(161710446881,"success"),
        "linux-deb-smoke (ubuntu-22.04, amd64, x86_64-unknown-linux-gnu)":(161710446884,"success"),
        "windows-x64-upgrade":(161710446902,"success")})
    assert gh(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.2.0"
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        report = check_reports(load_reports(tmp))
        release = gh(f"repos/{REPO}/releases/{DRAFT_ID}")
        assert release["id"] == DRAFT_ID and release["tag_name"] == TAG and release["draft"] and not release["prerelease"]
        assert release["published_at"] is None
        assert release["target_commitish"] in (SHA, "master", "refs/heads/master")
        assert sha256(release["body"].encode("utf-8")) == BODY_SHA
        current = {a["name"]: a for a in release["assets"]}
        expected = report["assets"]
        assert len(current) == 23 and set(current) == set(expected)
        path = tmp / "asset"
        manifest = None
        for name, a in current.items():
            e = expected[name]
            assert a["id"] == e["id"] and a["size"] == e["size"] > 0
            assert a.get("digest") == e.get("api_digest") and a["state"] == "uploaded"
            gh(f"repos/{REPO}/releases/assets/{a['id']}", output=path, asset=True)
            data = path.read_bytes()
            assert len(data) == e["size"] and sha256(data) == e["sha256"]
            if name == "latest.json":
                manifest = json.loads(data)
            print("Unchanged verified asset:", name, flush=True)
        assert manifest is not None and manifest["version"].lstrip("v") == "1.3.0"
        assert len(manifest["platforms"]) == 16 and manifest.get("notes"), "Updater notes missing"
        for notes in (release["body"], manifest["notes"]):
            for pr in (148,149,150,157,162,165):
                assert f"/pull/{pr}" in notes or f"#{pr}" in notes, "Expected generated change missing: " + str(pr)
        after = gh(f"repos/{REPO}/releases/{DRAFT_ID}")
        assert after["draft"] and after["tag_name"] == TAG and after["body"] == release["body"]
        assert {(a["name"], a["id"], a["size"], a.get("digest")) for a in after["assets"]} == {
            (a["name"], a["id"], a["size"], a.get("digest")) for a in current.values()}
        verify_tag()
        assert gh(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.2.0"
        published = gh(f"repos/{REPO}/releases/{DRAFT_ID}", publish=True)
        assert published["id"] == DRAFT_ID and published["tag_name"] == TAG and not published["draft"]
        assert sha256(published["body"].encode("utf-8")) == BODY_SHA
        print("Published exact release:", DRAFT_ID, flush=True)
        for _ in range(12):
            latest = gh(f"repos/{REPO}/releases/latest")
            if latest["tag_name"] == TAG:
                break
            time.sleep(2)
        else:
            raise RuntimeError("Published but GitHub Latest has not yet refreshed")
        assert latest["id"] == DRAFT_ID and len(latest["assets"]) == 23
        verify_tag()
        url = f"https://github.com/{REPO}/releases/latest/download/latest.json"
        body = subprocess.check_output(["curl", "-fLsS", "--retry", "3", url])
        assert sha256(body) == MANIFEST_SHA
        urls = {p["url"] for p in manifest["platforms"].values()}
        assert len(urls) == 10
        for url in sorted(urls):
            subprocess.run(["curl", "-fLsSI", "--retry", "2", "--max-time", "30", "-o", "/dev/null", url], check=True)
            print("Public updater URL verified:", url, flush=True)
        print("Latest v1.3.0, exact manifest and all ten public resources verified", flush=True)

if __name__ == "__main__":
    main()
