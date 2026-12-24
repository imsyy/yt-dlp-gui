"""Publish only the exact, fully verified v1.1.2 draft. No asset/ref writes."""
import hashlib
import json
import os
import pathlib
import subprocess
import tempfile
import time
import zipfile

REPO = "imsyy/yt-dlp-gui"
TAG = "v1.1.2"
SHA = "2eb296ed97dd391f09e74d7679117a643d11edfc"
DRAFT_ID = 496396687
RELEASE_RUN = 51629590768
VERIFY_RUN = 51657876176
VERIFY_SHA = "87fdc15ed5a8ef914cef4d3544ce3e8e6aee14f3"
MANIFEST_SHA = "99e18c3596373475bcee228e86faed33334c204a4306a9339cd5b2c001f3faac"
APPIMAGE_SHA = "806f7c1e105c71290e96f15d5c55fd6d7a6db94a7ae15dfb16b4e8a0d08a35bb"
REPORTS = {
    "v112-draft-verification": (17797657962, "bcd5222b2058ed09f5c93bed157722a6a63a36d842d5e7e168ea43d4751456f8", "report.json"),
    "v112-linux-upgrade-smoke": (17798190660, "6b6d5747b08fd0239e1c6f744f0132f39f4c1a875865268f5f11754bbe297d3d", "linux-upgrade.json"),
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
        args += ["-F", "draft=false", "-f", "make_latest=true"]
    if output is not None:
        with pathlib.Path(output).open("wb") as f:
            subprocess.run(args, check=True, stdout=f)
        return
    return json.loads(subprocess.check_output(args))


def check_run(run_id, expected_sha, branch, expected_jobs):
    run = gh(f"repos/{REPO}/actions/runs/{run_id}")
    assert run["head_sha"] == expected_sha and run["head_branch"] == branch
    assert run["status"] == "completed" and run["conclusion"] == "success"
    jobs = gh(f"repos/{REPO}/actions/runs/{run_id}/jobs?per_page=100")["jobs"]
    assert {j["name"] for j in jobs} == set(expected_jobs) and len(jobs) == len(expected_jobs)
    for j in jobs:
        assert j["status"] == "completed" and j["conclusion"] == "success"


def verify_tag():
    tag = gh(f"repos/{REPO}/git/ref/tags/{TAG}")["object"]
    assert tag["type"] == "commit" and tag["sha"] == SHA
    master = gh(f"repos/{REPO}/git/ref/heads/master")["object"]
    assert master["sha"] == SHA


def load_reports(tmp):
    artifacts = gh(f"repos/{REPO}/actions/runs/{VERIFY_RUN}/artifacts?per_page=100")["artifacts"]
    by_name = {a["name"]: a for a in artifacts}
    assert set(by_name) == set(REPORTS)
    result = {}
    for name, (artifact_id, digest, filename) in REPORTS.items():
        info = by_name[name]
        assert info["id"] == artifact_id and not info["expired"]
        assert info["digest"] == "sha256:" + digest
        assert info["workflow_run"]["id"] == VERIFY_RUN
        assert info["workflow_run"]["head_sha"] == VERIFY_SHA
        archive = tmp / (name + ".zip")
        gh(f"repos/{REPO}/actions/artifacts/{artifact_id}/zip", output=archive)
        assert sha256(archive.read_bytes()) == digest
        with zipfile.ZipFile(archive) as z:
            assert z.testzip() is None and z.namelist() == [filename]
            result[name] = json.loads(z.read(filename))
    return result["v112-draft-verification"], result["v112-linux-upgrade-smoke"]


def main():
    assert os.environ["GITHUB_REPOSITORY"] == REPO
    assert os.environ["GITHUB_REF"] == "refs/heads/ci/publish-v1.1.2"
    verify_tag()
    check_run(RELEASE_RUN, SHA, TAG, {"verify-tag",
        "release (windows-latest, x86_64-pc-windows-msvc)",
        "release (windows-latest, aarch64-pc-windows-msvc)",
        "release (macos-latest, aarch64-apple-darwin)",
        "release (macos-latest, x86_64-apple-darwin)",
        "release (ubuntu-22.04, x86_64-unknown-linux-gnu)"})
    check_run(VERIFY_RUN, VERIFY_SHA, "test/v112-draft-verification", {"verify", "linux-upgrade"})
    assert gh(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.1.1"
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        report, upgrade = load_reports(tmp)
        assert report["repo"] == REPO and report["draft"] is True
        for r in (report, upgrade):
            assert r["tag"] == TAG and r["tag_sha"] == SHA
            assert r["release_id"] == DRAFT_ID and r["manifest_sha256"] == MANIFEST_SHA
        assert report["release_run"]["run_id"] == RELEASE_RUN
        assert report["signature_count"] == 9 and len(report["updater_selectors"]) == 14
        assert len(report["assets"]) == 21 and len(report["ci_package_matches"]) == 8
        assert report["assets"]["latest.json"]["sha256"] == MANIFEST_SHA
        image = report["updater_selectors"]["linux-x86_64-appimage"]
        assert report["assets"][image]["sha256"] == APPIMAGE_SHA == upgrade["candidate_sha256"]
        assert upgrade["actual_version"] == "1.1.2"
        for k in ("same_path_and_filename", "prior_setting_history_task_file_preserved",
                  "candidate_relaunch", "stock_probe_failure_reproduced"):
            assert upgrade[k] is True
        assert upgrade["executable_mode"] == "0o755"
        assert len(upgrade["dual_stream_mux_and_toolbox_sha256"]) == 2

        release = gh(f"repos/{REPO}/releases/{DRAFT_ID}")
        assert release["tag_name"] == TAG and release["draft"] and not release["prerelease"]
        assert release["published_at"] is None
        assert release["target_commitish"] in (SHA, "master", "refs/heads/master")
        assert release.get("body"), "Release notes missing"
        current = {a["name"]: a for a in release["assets"]}
        expected = report["assets"]
        assert len(current) == 21 and set(current) == set(expected)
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
        assert manifest is not None and manifest["version"].lstrip("v") == "1.1.2"
        assert len(manifest["platforms"]) == 14 and manifest.get("notes"), "Updater notes missing"
        for notes in (release["body"], manifest["notes"]):
            for pr in (128, 132):
                assert f"/pull/{pr}" in notes or f"#{pr}" in notes, "Expected generated change missing: " + str(pr)
        # Do not alter the verified release notes or latest.json during publication.
        after = gh(f"repos/{REPO}/releases/{DRAFT_ID}")
        assert after["draft"] and after["tag_name"] == TAG and after["body"] == release["body"]
        assert {(a["name"], a["id"], a["size"], a.get("digest")) for a in after["assets"]} == {
            (a["name"], a["id"], a["size"], a.get("digest")) for a in current.values()}
        verify_tag()
        assert gh(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.1.1"
        published = gh(f"repos/{REPO}/releases/{DRAFT_ID}", publish=True)
        assert published["id"] == DRAFT_ID and published["tag_name"] == TAG and not published["draft"]
        print("Published exact release:", DRAFT_ID, flush=True)
        for _ in range(12):
            latest = gh(f"repos/{REPO}/releases/latest")
            if latest["tag_name"] == TAG:
                break
            time.sleep(2)
        else:
            raise RuntimeError("Published but GitHub Latest has not yet refreshed")
        assert latest["id"] == DRAFT_ID and len(latest["assets"]) == 21
        url = f"https://github.com/{REPO}/releases/latest/download/latest.json"
        body = subprocess.check_output(["curl", "-fLsS", "--retry", "3", url])
        assert sha256(body) == MANIFEST_SHA
        urls = {p["url"] for p in manifest["platforms"].values()}
        assert len(urls) == 9
        for url in sorted(urls):
            subprocess.run(["curl", "-fLsSI", "--retry", "2", "--max-time", "30", "-o", "/dev/null", url], check=True)
            print("Public updater URL verified:", url, flush=True)
        print("Latest v1.1.2, exact manifest and all nine public resources verified", flush=True)


if __name__ == "__main__":
    main()
