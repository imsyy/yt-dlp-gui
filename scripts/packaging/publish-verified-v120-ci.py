"""Publish only the exact v1.2.0 draft after all required reports pass. No ref/asset writes."""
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
TAG = "v1.2.0"
SHA = "781c0a50d35accfc279673c43e50b2d9c16be371"
DRAFT_ID = 497072028
RELEASE_RUN = 51748087572
VERIFY_RUN = 51763742574
VERIFY_SHA = "9f8a6b61a61f7940f9adbef03742fc9b9a6c7533"
BODY_SHA = "92c744c8967a0727981c355c552375fac79e4c2225e3be2635c5be59e5e0bd9b"
MANIFEST_SHA = "048a17738d831228b09584afdc201f5062af6bfd368f37feb7f3583c651a9d02"
WIN_RUN = int("51768066899")
WIN_SHA = "94892469d72e3e4ae1141dcd89ea7c50d31041b4"
WIN_BRANCH = "test/v120-windows-uia-retry"
WIN_JOB = "windows-x64-upgrade"
WIN_JOB_ID = int("160038638643")
assert re.fullmatch(r"[0-9a-f]{40}", WIN_SHA) and WIN_RUN > 0 and WIN_JOB_ID > 0

REPORTS = {
    "v120-draft-verification": (VERIFY_RUN, VERIFY_SHA, 17840520779, "95e2218eaff356f94bbab6e1306e8d24a90a8adee2210cff5d5825c3727c0b4a", "report.json"),
    "v120-linux-appimage-upgrade-smoke": (VERIFY_RUN, VERIFY_SHA, 17840815561, "bf4d7891104d532a6f91cadaf558c6d272d3d5347cba33f93891a5e126b99048", "linux-appimage-upgrade.json"),
    "v120-linux-deb-arm64-smoke": (VERIFY_RUN, VERIFY_SHA, 17839628141, "a4b0e143224f081d2c4a2e84aaf1e5b191ba4e9d043bc8b6d9aa32b38cbbdaf7", "linux-deb-arm64.json"),
    "v120-linux-deb-amd64-smoke": (VERIFY_RUN, VERIFY_SHA, 17839474389, "0a40fe9af0236c1e5e1d7a6e10583f1f05b2229c87bf2b86048ffc0d2345df99", "linux-deb-amd64.json"),
    "v120-windows-x64-nsis-upgrade-smoke": (WIN_RUN, WIN_SHA, int("17841602013"), "9a0fba1c8339f0440fe502b0f3e32fb5d8642cbdde183a677dbc15d81f22eccf", "windows-x64-nsis-upgrade.json"),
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
    report = rr["v120-draft-verification"]
    check_report_identity(report, static=True)
    assert report["repo"] == REPO and report["draft"] is True
    assert report["body_sha256"] == BODY_SHA
    assert report["signature_count"] == 10 and len(report["updater_selectors"]) == 16
    assert len(report["assets"]) == 23 and len(report["ci_package_matches"]) == 9 and len(report["ci_signature_matches"]) == 1
    assert report["assets"]["latest.json"]["sha256"] == MANIFEST_SHA
    for label, selector, digest, stock in [
        ("linux-appimage-upgrade-smoke","linux-x86_64-appimage","ec2a5d41e35b9f3332b520a3d199db1ffb3a241edd69dc231c5ba6fa3bd9df9c","806f7c1e105c71290e96f15d5c55fd6d7a6db94a7ae15dfb16b4e8a0d08a35bb"),
        ("linux-deb-amd64-smoke","linux-x86_64-deb","93b4f24e4bd1a1b3f59579d31b341e8c353416a029174013ff5c77414e554256","ded556f66315c72666681191888084d56eae7cf43861f4cc68286401effe95e4"),
        ("linux-deb-arm64-smoke","linux-aarch64-deb","2764da526ad16472b6ddd887e8bd7bc45c1f3065eb27e8deab7b580c67bc81a4",None),
        ("windows-x64-nsis-upgrade-smoke","windows-x86_64-nsis","508c6a235b4df3dcd9f2eea336c0d6014a0b9a31d180391b497f960771a9acfb","db42471f5f20537f4e7861a1e310c2df2cdc800cbb4a8cee1691bb1f0a570037"),
    ]:
        r = rr["v120-"+label]
        check_report_identity(r)
        name = report["updater_selectors"][selector]
        assert r["candidate_sha256"] == digest == report["assets"][name]["sha256"] == report["ci_package_matches"][name]["sha256"]
        assert r["actual_version"] == "1.2.0"
        check_report_values(r, ["candidate_relaunch","prior_setting_history_task_file_preserved","manual_mark_relaunch_persisted"])
        if stock is not None:
            assert r["stock_sha256"] == stock
            assert r["schema6_to7_archive_preserved"] is True
        else:
            assert r["fresh_schema7"] is True and r["schema6_to7_archive_preserved"] is False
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
    assert os.environ["GITHUB_REF"] == "refs/heads/ci/publish-v1.2.0"
    verify_tag()
    check_run(RELEASE_RUN, SHA, TAG, {
        "verify-tag": (159999357946,"success"),
        "release (windows-latest, x86_64-pc-windows-msvc)": (159999366580,"success"),
        "release (windows-latest, aarch64-pc-windows-msvc)": (159999305418,"success"),
        "release (macos-latest, aarch64-apple-darwin)": (159999304088,"success"),
        "release (macos-latest, x86_64-apple-darwin)": (159999304836,"success"),
        "release (ubuntu-22.04, x86_64-unknown-linux-gnu)": (159999305394,"success"),
        "release (ubuntu-22.04-arm, aarch64-unknown-linux-gnu)": (159999348673,"success")})
    # Only the pre-candidate Windows harness failed in the original run.
    # The four successful jobs are immutable and the independent exact-package
    # Windows retry must be successful before any publish operation.
    check_run(VERIFY_RUN, VERIFY_SHA, "test/v120-draft-verification", {
        "verify":(160026473888,"success"),
        "linux-appimage-upgrade":(160026806995,"success"),
        "linux-deb-smoke (ubuntu-22.04-arm, arm64, aarch64-unknown-linux-gnu)":(160026807022,"success"),
        "linux-deb-smoke (ubuntu-22.04, amd64, x86_64-unknown-linux-gnu)":(160026807057,"success"),
        "windows-x64-upgrade":(160026807096,"failure")}, conclusion="failure")
    check_run(WIN_RUN,WIN_SHA,WIN_BRANCH,{WIN_JOB:(WIN_JOB_ID,"success")})
    assert gh(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.1.2"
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
        assert manifest is not None and manifest["version"].lstrip("v") == "1.2.0"
        assert len(manifest["platforms"]) == 16 and manifest.get("notes"), "Updater notes missing"
        for notes in (release["body"], manifest["notes"]):
            for pr in (121, 141, 142, 145):
                assert f"/pull/{pr}" in notes or f"#{pr}" in notes, "Expected generated change missing: " + str(pr)
        after = gh(f"repos/{REPO}/releases/{DRAFT_ID}")
        assert after["draft"] and after["tag_name"] == TAG and after["body"] == release["body"]
        assert {(a["name"], a["id"], a["size"], a.get("digest")) for a in after["assets"]} == {
            (a["name"], a["id"], a["size"], a.get("digest")) for a in current.values()}
        verify_tag()
        assert gh(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.1.2"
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
        print("Latest v1.2.0, exact manifest and all ten public resources verified", flush=True)

if __name__ == "__main__":
    main()
