"""Publish only the exact v1.4.0 draft after all required reports pass. No ref/asset writes."""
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
TAG = "v1.4.0"
SHA = "4abde29ff1a48e01c1cb56a48d19a51eee2e4e5b"
DRAFT_ID = 507371467
RELEASE_RUN = 53267637354
VERIFY_RUN = 53275646537
VERIFY_SHA = "1d6130404bc5c4ca2c88fb2578156992d6b8c944"
BODY_SHA = "412bc6fd9fc4310afe143fb3c68b49daec6d5ae006bfdcfd5b08d524aa0d828c"
MANIFEST_SHA = "7ce0ecb30d7056127c83163fd7364b9f0fb94e025a12ba557c3c907d95a2a304"
REPORTS = {
    "v140-draft-verification": (VERIFY_RUN, VERIFY_SHA, 18457121353, "3f9c6a27128b2956d259ed836a240ffbf77c8ed96935607ff2ab910eb0796499", "report.json"),
    "v140-linux-appimage-upgrade-smoke": (VERIFY_RUN, VERIFY_SHA, 18456328386, "dfeaee03539a2ef29b309cecb555311cac6fa190f7ffa765b020ac97aeeff054", "linux-appimage-upgrade.json"),
    "v140-linux-deb-arm64-smoke": (VERIFY_RUN, VERIFY_SHA, 18455894324, "4e527f67209b314d79bc7928c61a8313c4600c2cc9efba4721438517766c3708", "linux-deb-arm64.json"),
    "v140-linux-deb-amd64-smoke": (VERIFY_RUN, VERIFY_SHA, 18457071203, "6a65b693ed70ef285546886e40c14614aad8a7331cccd998f3b1da84432d76e1", "linux-deb-amd64.json"),
    "v140-windows-x64-nsis-upgrade-smoke": (VERIFY_RUN, VERIFY_SHA, 18455554692, "daaff907c206c1c9f1dbce947a47588d11f89832a43a8b3db0d789341dbc3829", "windows-x64-nsis-upgrade.json"),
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
    report = rr["v140-draft-verification"]
    check_report_identity(report, static=True)
    assert report["repo"] == REPO and report["draft"] is True
    assert report["body_sha256"] == BODY_SHA
    assert report["signature_count"] == 10 and len(report["updater_selectors"]) == 16
    assert len(report["assets"]) == 23 and len(report["ci_package_matches"]) == 9 and len(report["ci_signature_matches"]) == 1
    assert report["assets"]["latest.json"]["sha256"] == MANIFEST_SHA
    for label, selector, digest, stock in [
        ("linux-appimage-upgrade-smoke","linux-x86_64-appimage","6cd0772e1e0170fddf12a72e069a5cde34edf2b7dcf5828b88b680618cdcba6f","657971d992a0ae2f45a868b81e0d4a1e5e785968e80f12ac3e0dc29f32901a41"),
        ("linux-deb-amd64-smoke","linux-x86_64-deb","7c756501b60eed834cb8f4ab53737328d3859e8eee31fbfb8fb153dcc65cfa3c","4a6f5c0a860cb6b776680a45875810b7f874322f369147eebbebae519e126af4"),
        ("linux-deb-arm64-smoke","linux-aarch64-deb","864009eb713f5404406c99101dc40477ea7650bdb8604dea023812fe33afd629","b17c6d077cf7a2a3fa659f98e53561ccc8176978d689c2bceeac5cc1660f582e"),
        ("windows-x64-nsis-upgrade-smoke","windows-x86_64-nsis","3a0ce586344c4f006b2abee1be04c27daadadc37d5943acb9e4496164621a4ce","1ffeca8cc0c2fbff429c8edb43a24322474613e4113c5d61063a57e89658631a"),
    ]:
        r = rr["v140-"+label]
        check_report_identity(r)
        name = report["updater_selectors"][selector]
        assert r["candidate_sha256"] == digest == report["assets"][name]["sha256"] == report["ci_package_matches"][name]["sha256"]
        assert r["actual_version"] == "1.4.0"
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
        if label=="linux-deb-amd64-smoke":
            assert r["named_preset_relaunch_persisted"] is True
            legacy = r["legacy_interrupted_retry"]
            check_report_values(legacy,["seeded_stock_rows","only_analyzed_retried","prefill_no_analysis"])
            assert re.fullmatch(r"[0-9a-f]{64}",legacy["output_sha256"])
            result=r["named_preset_batch"]
            assert isinstance(result["preset_id"],str) and result["preset_id"]
            assert len(result["outputs"])==2 and len({e["task_id"] for e in result["outputs"].values()})==2
            assert all(re.fullmatch(r"[0-9a-f]{64}",e["sha256"]) and e["url"].startswith("http://127.0.0.1:") for e in result["outputs"].values())
        if label.startswith("windows"):
            assert r["same_install_path"] is True
            assert r["verification_modes"] == ["stock-UIA","candidate-UIA","relaunch-UIA"]
    return report

def main():
    assert os.environ["GITHUB_REPOSITORY"] == REPO
    assert os.environ["GITHUB_REF"] == "refs/heads/ci/publish-v1.4.0"
    verify_tag()
    check_run(RELEASE_RUN, SHA, TAG, {
        "verify-tag": (164960668342,"success"),
        "release (windows-latest, x86_64-pc-windows-msvc)": (164960792660,"success"),
        "release (windows-latest, aarch64-pc-windows-msvc)": (164960792653,"success"),
        "release (macos-latest, aarch64-apple-darwin)": (164960792651,"success"),
        "release (macos-latest, x86_64-apple-darwin)": (164960792703,"success"),
        "release (ubuntu-22.04, x86_64-unknown-linux-gnu)": (164960792661,"success"),
        "release (ubuntu-22.04-arm, aarch64-unknown-linux-gnu)": (164960792635,"success")})
    # All five immutable validation jobs must be successful.
    check_run(VERIFY_RUN, VERIFY_SHA, "test/v140-draft-verification", {
        "verify":(164986318534,"success"),
        "linux-appimage-upgrade":(164986556179,"success"),
        "linux-deb-smoke (ubuntu-22.04-arm, arm64, aarch64-unknown-linux-gnu)":(164986556198,"success"),
        "linux-deb-smoke (ubuntu-22.04, amd64, x86_64-unknown-linux-gnu)":(164986556220,"success"),
        "windows-x64-upgrade":(164986556187,"success")})
    assert gh(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.3.0"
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
        assert manifest is not None and manifest["version"].lstrip("v") == "1.4.0"
        assert len(manifest["platforms"]) == 16 and manifest.get("notes"), "Updater notes missing"
        for notes in (release["body"], manifest["notes"]):
            for pr in (170,172,173,174,175,176,177,178,179):
                assert f"/pull/{pr}" in notes or f"#{pr}" in notes, "Expected generated change missing: " + str(pr)
        after = gh(f"repos/{REPO}/releases/{DRAFT_ID}")
        assert after["draft"] and after["tag_name"] == TAG and after["body"] == release["body"]
        assert {(a["name"], a["id"], a["size"], a.get("digest")) for a in after["assets"]} == {
            (a["name"], a["id"], a["size"], a.get("digest")) for a in current.values()}
        verify_tag()
        assert gh(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.3.0"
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
        print("Latest v1.4.0, exact manifest and all ten public resources verified", flush=True)

if __name__ == "__main__":
    main()
