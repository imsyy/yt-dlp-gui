"""Read-only validation of this exact signed draft before publication."""
import base64
import hashlib
import json
import os
import pathlib
import plistlib
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import zipfile
from urllib.parse import unquote, urlparse

REPO = "imsyy/yt-dlp-gui"
VERSION = "1.2.0"
TAG = "v" + VERSION
SHA = os.environ["EXPECTED_TAG_SHA"]
RELEASE_RUN = int(os.environ["EXPECTED_RELEASE_RUN_ID"])
RELEASE_ID = int(os.environ["EXPECTED_RELEASE_ID"])
assert re.fullmatch(r"[0-9a-f]{40}", SHA) and RELEASE_RUN > 0 and RELEASE_ID > 0
EXPECTED_JOBS = {
    "verify-tag",
    "release (windows-latest, x86_64-pc-windows-msvc)",
    "release (windows-latest, aarch64-pc-windows-msvc)",
    "release (macos-latest, x86_64-apple-darwin)",
    "release (macos-latest, aarch64-apple-darwin)",
    "release (ubuntu-22.04, x86_64-unknown-linux-gnu)",
    "release (ubuntu-22.04-arm, aarch64-unknown-linux-gnu)",
}
TARGET_FILES = {
    "release-x86_64-pc-windows-msvc": {f"YDL.GUI_{VERSION}_x64-setup.exe", f"YDL.GUI_{VERSION}_x64_en-US.msi"},
    "release-aarch64-pc-windows-msvc": {f"YDL.GUI_{VERSION}_arm64-setup.exe", f"YDL.GUI_{VERSION}_arm64_en-US.msi"},
    "release-x86_64-apple-darwin": {f"YDL.GUI_{VERSION}_x64.dmg"},
    "release-aarch64-apple-darwin": {f"YDL.GUI_{VERSION}_aarch64.dmg"},
    "release-x86_64-unknown-linux-gnu": {f"YDL.GUI_{VERSION}_amd64.deb", f"YDL.GUI_{VERSION}_amd64.AppImage"},
    "release-aarch64-unknown-linux-gnu": {f"YDL.GUI_{VERSION}_arm64.deb", f"YDL.GUI_{VERSION}_arm64.deb.sig"},
}
UPDATES = {
    "linux-x86_64-appimage": f"YDL.GUI_{VERSION}_amd64.AppImage",
    "linux-x86_64-deb": f"YDL.GUI_{VERSION}_amd64.deb",
    "linux-aarch64-deb": f"YDL.GUI_{VERSION}_arm64.deb",
    "linux-x86_64-rpm": f"YDL.GUI-{VERSION}-1.x86_64.rpm",
    "darwin-aarch64-app": "YDL.GUI_aarch64.app.tar.gz",
    "darwin-x86_64-app": "YDL.GUI_x64.app.tar.gz",
    "windows-aarch64-msi": f"YDL.GUI_{VERSION}_arm64_en-US.msi",
    "windows-aarch64-nsis": f"YDL.GUI_{VERSION}_arm64-setup.exe",
    "windows-x86_64-msi": f"YDL.GUI_{VERSION}_x64_en-US.msi",
    "windows-x86_64-nsis": f"YDL.GUI_{VERSION}_x64-setup.exe",
}
ALIASES = {
    "linux-x86_64": UPDATES["linux-x86_64-appimage"],
    "linux-aarch64": UPDATES["linux-aarch64-deb"],
    "darwin-aarch64": UPDATES["darwin-aarch64-app"],
    "darwin-x86_64": UPDATES["darwin-x86_64-app"],
    "windows-aarch64": UPDATES["windows-aarch64-msi"],
    "windows-x86_64": UPDATES["windows-x86_64-msi"],
}
ALL_ASSETS = set(UPDATES.values()) | {v + ".sig" for v in UPDATES.values()} | {
    f"YDL.GUI_{VERSION}_aarch64.dmg", f"YDL.GUI_{VERSION}_x64.dmg", "latest.json"
}

def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)

def sha256(path):
    with pathlib.Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def api(path, *, binary=None):
    # Every repository API request is explicitly GET. Never expose or use signing secrets.
    assert path.startswith(f"repos/{REPO}/"), path
    cmd = ["gh", "api", "--method", "GET", "--hostname", "github.com",
           "-H", "Accept: application/octet-stream" if binary is not None and "/releases/assets/" in path else "Accept: application/vnd.github+json",
           "-H", "X-GitHub-Api-Version: 2022-11-28", path]
    if binary is not None:
        with pathlib.Path(binary).open("wb") as out:
            run(*cmd, stdout=out)
        return None
    return json.loads(run(*cmd, stdout=subprocess.PIPE).stdout)

def check_tag():
    obj = api(f"repos/{REPO}/git/ref/tags/{TAG}")["object"]
    for _ in range(5):
        if obj["type"] == "commit":
            assert obj["sha"] == SHA, obj
            return
        assert obj["type"] == "tag", obj
        obj = api(f"repos/{REPO}/git/tags/{obj['sha']}")["object"]
    raise AssertionError("could not resolve exact tag")

def run_checks():
    r = api(f"repos/{REPO}/actions/runs/{RELEASE_RUN}")
    assert r["head_sha"] == SHA and r["head_branch"] == TAG, (r["head_sha"], r["head_branch"])
    assert r["path"].split("@", 1)[0] == ".github/workflows/release.yml"
    assert r["event"] in {"workflow_dispatch", "push"}
    assert r["status"] == "completed" and r["conclusion"] == "success", (r["status"], r["conclusion"])
    jobs = api(f"repos/{REPO}/actions/runs/{RELEASE_RUN}/jobs?per_page=100")["jobs"]
    assert {j["name"] for j in jobs} == EXPECTED_JOBS and len(jobs) == len(EXPECTED_JOBS)
    for j in jobs:
        assert j["status"] == "completed" and j["conclusion"] == "success", j["name"]
        if j["name"] == "verify-tag":
            required = {"Verify release tag and version"}
        else:
            required = {"Build and release"}
            if "macos" in j["name"]:
                required |= {"Verify macOS bundle resource seal", "Upload artifacts (macOS)"}
            elif "aarch64-unknown-linux-gnu" in j["name"]:
                required |= {"Verify ARM64 Debian package", "Upload artifacts (Linux ARM64 Debian)"}
            elif "ubuntu" in j["name"]:
                required |= {"Verify AppImage uses host Wayland libraries", "Upload artifacts (Linux)"}
            else:
                required |= {"Upload artifacts (Windows)"}
        steps = {s["name"]: s["conclusion"] for s in j["steps"]}
        assert all(steps.get(s) == "success" for s in required), (j["name"], steps)
    return {"run_id": RELEASE_RUN, "attempt": r["run_attempt"], "jobs": {j["name"]: j["id"] for j in jobs}}

def check_asset_contents(asset_dir, metadata, pubkey, minisign, version=VERSION, updates=UPDATES, aliases=ALIASES):
    names = set(metadata)
    signed = set(updates.values())
    expected = signed | {n + ".sig" for n in signed} | {
        f"YDL.GUI_{version}_aarch64.dmg", f"YDL.GUI_{version}_x64.dmg", "latest.json"
    }
    assert len(names) == 23 and names == expected, (sorted(names), sorted(expected))
    assert {p.name for p in asset_dir.iterdir() if p.is_file()} == names
    result = {}
    for name, a in sorted(metadata.items()):
        p = asset_dir / name
        assert p.stat().st_size == a["size"] > 0, name
        h = sha256(p)
        if a.get("digest"):
            assert a["digest"] == "sha256:" + h, name
        assert a.get("state", "uploaded") == "uploaded", name
        result[name] = {"id": a["id"], "size": a["size"], "api_digest": a.get("digest"), "sha256": h}
        print("asset", name, a["id"], a["size"], h, flush=True)
    m = json.loads((asset_dir / "latest.json").read_text())
    assert m["version"].lstrip("v") == version, m["version"]
    platforms = m["platforms"]
    assert set(platforms) == set(updates) | set(aliases), sorted(platforms)
    resolved = {}
    for k, value in platforms.items():
        u = urlparse(value["url"])
        prefix = f"/{REPO}/releases/download/v{version}/"
        assert u.scheme == "https" and u.netloc == "github.com" and u.path.startswith(prefix) and not u.query and not u.fragment, k
        name = unquote(u.path.removeprefix(prefix))
        assert name in signed, (k, name)
        assert value["signature"].strip() == (asset_dir / (name + ".sig")).read_text().strip(), k
        if k in updates:
            assert name == updates[k], (k, name)
        else:
            assert name == aliases[k], (k, name)
        resolved[k] = name
    with tempfile.TemporaryDirectory() as td:
        key = pathlib.Path(td) / "updater.pub"
        sig = pathlib.Path(td) / "signature"
        key.write_bytes(base64.b64decode(pubkey, validate=True))
        for name in sorted(signed):
            sig.write_bytes(base64.b64decode((asset_dir / (name + ".sig")).read_text().strip(), validate=True))
            run(minisign, "-Vm", asset_dir / name, "-p", key, "-x", sig, stdout=subprocess.DEVNULL)
            print("verified updater signature", name, flush=True)
    assert len(signed) == 10 and len(resolved) == 16
    return result, resolved

def check_ci_hashes(download, assets):
    a = api(f"repos/{REPO}/actions/runs/{RELEASE_RUN}/artifacts?per_page=100")["artifacts"]
    artifacts = {x["name"]: x for x in a}
    assert len(a) == 6 and set(artifacts) == set(TARGET_FILES), sorted(artifacts)
    matched = {}
    signatures = {}
    for name, expected in TARGET_FILES.items():
        info = artifacts[name]
        assert not info["expired"]
        if info.get("workflow_run"):
            assert info["workflow_run"]["id"] == RELEASE_RUN and info["workflow_run"]["head_sha"] == SHA
        p = download / (name + ".zip")
        api(f"repos/{REPO}/actions/artifacts/{info['id']}/zip", binary=p)
        if info.get("digest"):
            assert info["digest"] == "sha256:" + sha256(p), name
        with zipfile.ZipFile(p) as archive:
            assert archive.testzip() is None, name
            files = [m for m in archive.infolist() if not m.is_dir()]
            actual = {pathlib.PurePosixPath(m.filename).name.replace(" ", "."): m for m in files}
            assert len(files) == len(actual) and set(actual) == expected, (name, sorted(actual), sorted(expected))
            for filename, member in actual.items():
                with archive.open(member) as payload:
                    digest = hashlib.file_digest(payload, "sha256").hexdigest()
                assert member.file_size == assets[filename]["size"] and digest == assets[filename]["sha256"], filename
                entry = {"artifact_id": info["id"], "artifact_name": name,
                         "archive_digest": info.get("digest"), "sha256": digest}
                (signatures if filename.endswith(".sig") else matched)[filename] = entry
                print("CI asset identical", filename, digest, flush=True)
    assert len(matched) == 9 and set(signatures) == {UPDATES["linux-aarch64-deb"] + ".sig"}
    return matched, signatures

def check_macho(f, machine):
    magic, cpu = struct.unpack("<II", f.read(8))
    assert magic == 0xFEEDFACF and cpu == machine, (hex(magic), hex(cpu))

def check_pe(path, architecture):
    with pathlib.Path(path).open("rb") as f:
        assert f.read(2) == b"MZ", path
        f.seek(0x3c)
        offset = struct.unpack("<I", f.read(4))[0]
        f.seek(offset)
        assert f.read(4) == b"PE\0\0", path
        machine = struct.unpack("<H", f.read(2))[0]
    assert machine == architecture, (str(path),hex(machine),hex(architecture))

def check_rpm_payload(package, version):
    """Validate RPM native digests plus every regular file using independent libarchive."""
    print("RPM package", package.name, sha256(package), flush=True)
    meta = run("rpm", "-qp", "--qf", "%{VERSION} %{ARCH}", package, text=True,
               stdout=subprocess.PIPE).stdout.strip()
    assert meta == version + " x86_64", meta
    # RPM updater signature has already been validated separately. This checks
    # RPM's own package/header/payload hashes, not a distribution GPG key.
    native = subprocess.run(["rpm", "-Kv", "--nosignature", str(package)],
                            text=True, capture_output=True)
    print("rpm -Kv --nosignature", native.returncode, native.stdout, native.stderr, flush=True)
    # Diagnose rpm2cpio independently for both stable and candidate; do not
    # accept its status alone as evidence for or against package integrity.
    with tempfile.TemporaryFile() as payload:
        cpio = subprocess.run(["rpm2cpio", str(package)], stdout=payload, stderr=subprocess.PIPE)
        print("rpm2cpio", cpio.returncode, "bytes", payload.tell(), "stderr",
              cpio.stderr.decode(errors="replace"), flush=True)
    # Native digest verification is mandatory.
    assert native.returncode == 0 and "digest: OK" in native.stdout, (package, native.stdout, native.stderr)
    algo = run("rpm", "-qp", "--qf", "%{FILEDIGESTALGO}", package, text=True,
               stdout=subprocess.PIPE).stdout.strip()
    hashes = {"1":"md5","2":"sha1","8":"sha256","9":"sha384","10":"sha512"}
    assert algo in hashes, (package, algo)
    listing = run("rpm", "-qp", "--qf",
                  "[%{FILENAMES}\\t%{FILESIZES}\\t%{FILEMODES:octal}\\t%{FILEDIGESTS}\\t%{FILELINKTOS}\\n]",
                  package, text=True, stdout=subprocess.PIPE).stdout
    def normalized(name):
        p = pathlib.PurePosixPath(name)
        assert ".." not in p.parts, name
        return str(p).lstrip("/")
    records = {}
    for line in listing.splitlines():
        name,size,mode,digest,link = line.split("\t", 4)
        norm = normalized(name)
        assert norm not in records, name
        records[norm] = (int(size),int(mode,8),digest,link)
    import stat
    listing = run("bsdtar", "-tf", package, text=True, stdout=subprocess.PIPE).stdout
    actual = {normalized(n) for n in listing.splitlines()} - {"."}
    expected = {n for n,(_,m,_,_) in records.items() if not stat.S_ISDIR(m)}
    # Directory entries may be implicit, but every non-directory RPM header
    # member must exist in the independent archive, with no extra regular files.
    assert expected.issubset(actual), (package, expected-actual)
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        run("bsdtar", "-xf", package, "-C", root)
        regular = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and not p.is_symlink()}
        links = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_symlink()}
        assert regular | links == expected, (package, regular | links, expected)
        for name,(size,mode,digest,link) in records.items():
            path = root/name
            if stat.S_ISREG(mode):
                assert path.is_file() and not path.is_symlink(), path
                assert path.stat().st_size == size and digest not in {"","(none)"}, name
                with path.open("rb") as f:
                    checked = hashlib.file_digest(f,hashes[algo]).hexdigest()
                assert checked.lower() == digest.lower(), (package,name,checked,digest)
            elif stat.S_ISLNK(mode):
                assert path.is_symlink() and os.readlink(path) == link, name
            else:
                assert stat.S_ISDIR(mode), (name, mode)
        exe = root/"usr/bin/yt-dlp-gui"
        assert exe.is_file() and exe.stat().st_mode & 0o111, exe
        with exe.open("rb") as f:
            hdr=f.read(20)
        assert hdr[:6] == b"\x7fELF\x02\x01" and struct.unpack_from("<H",hdr,18)[0] == 62
        print("RPM independent full-file checks passed:", package.name, len(regular),
              "regular files,", len(links),"links, digest",hashes[algo],
              "executable", sha256(exe), flush=True)

def check_deb(package, architecture, machine):
    # Native Debian header/control/data validation and actual executable ELF.
    entries = run("ar", "t", package, text=True, stdout=subprocess.PIPE).stdout.splitlines()
    assert len(entries)==3 and entries[0]=="debian-binary" and entries[1].startswith("control.tar") and entries[2].startswith("data.tar"), entries
    assert run("ar","p",package,"debian-binary",stdout=subprocess.PIPE).stdout==b"2.0\n"
    for field, expected in (("Package","ydl-gui"),("Version",VERSION),("Architecture",architecture)):
        assert run("dpkg-deb","-f",package,field,text=True,stdout=subprocess.PIPE).stdout.strip()==expected
    run("dpkg-deb","-c",package,stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory() as td:
        root=pathlib.Path(td)/"data"
        control=pathlib.Path(td)/"control"
        run("dpkg-deb","-x",package,root)
        run("dpkg-deb","-e",package,control)
        exe=root/"usr/bin/yt-dlp-gui"
        assert exe.is_file() and exe.stat().st_mode & 0o111
        with exe.open("rb") as f:
            hdr=f.read(20)
        assert hdr[:6]==b"\x7fELF\x02\x01" and struct.unpack_from("<H",hdr,18)[0]==machine, package
        if (control/"md5sums").is_file():
            for line in (control/"md5sums").read_text().splitlines():
                digest,name=line.split(maxsplit=1)
                path=pathlib.PurePosixPath(name)
                assert not path.is_absolute() and ".." not in path.parts, name
                with (root/path).open("rb") as f:
                    actual=hashlib.file_digest(f,"md5").hexdigest()
                assert actual==digest, name
        print("Debian control/data extraction and ELF:", architecture, sha256(exe), flush=True)

def check_installers(asset_dir):
    # Package integrity/architecture, not native Windows/macOS runtime execution.
    seven = shutil.which("7z") or shutil.which("7zz")
    assert seven
    checks = []
    for arch, machine in (("x64", 0x01000007), ("aarch64", 0x0100000c)):
        archive = asset_dir / f"YDL.GUI_{arch}.app.tar.gz"
        with tarfile.open(archive, "r:gz") as tar:
            def member(suffix):
                hits = [m for m in tar.getmembers() if m.isfile() and m.name.endswith(suffix)]
                assert len(hits) == 1, (archive, suffix)
                return tar.extractfile(hits[0])
            with member(".app/Contents/MacOS/yt-dlp-gui") as f:
                check_macho(f, machine)
            with member(".app/Contents/Info.plist") as f:
                meta = plistlib.load(f)
                assert meta["CFBundleIdentifier"] == "com.imsyy.yt-dlp-gui"
                assert meta["CFBundleShortVersionString"] == VERSION and meta["CFBundleVersion"] == VERSION
            with member(".app/Contents/_CodeSignature/CodeResources") as f:
                assert f.read(1), archive
        # Force validation of the entire compressed stream, not just selected tar entries.
        run("gzip", "-t", archive)
        dmg = asset_dir / f"YDL.GUI_{VERSION}_{arch}.dmg"
        run(seven, "t", dmg, stdout=subprocess.DEVNULL)
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            # DMG install link points to /Applications. Test the full image above,
            # and exclude only the standard external install-link from extraction.
            run(seven, "x", "-y", "-x!YDL GUI/Applications", f"-o{root}", dmg, stdout=subprocess.DEVNULL)
            executables = list(root.rglob("yt-dlp-gui"))
            if not executables:
                # Some 7-Zip versions extract out an HFS image first.
                for image in list(root.rglob("*.hfs")):
                    run(seven, "x", "-y", f"-o{root/'hfs'}", image, stdout=subprocess.DEVNULL)
                executables = list(root.rglob("yt-dlp-gui"))
            assert len(executables) == 1, (dmg, executables)
            with executables[0].open("rb") as f:
                check_macho(f, machine)
            app = executables[0].parent.parent
            assert (app / "_CodeSignature/CodeResources").is_file()
        checks.append(f"macOS {arch}: tar.gz and DMG extracted Mach-O, resources and integrity")
    for arch, machine in (("x64", 0x8664), ("arm64", 0xaa64)):
        for ext, name in (("nsis", f"YDL.GUI_{VERSION}_{arch}-setup.exe"),
                          ("msi", f"YDL.GUI_{VERSION}_{arch}_en-US.msi")):
            installer = asset_dir / name
            run(seven, "t", installer, stdout=subprocess.DEVNULL)
            with tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                run(seven, "x", "-y", f"-o{root}", installer, stdout=subprocess.DEVNULL)
                executables = list(root.rglob("yt-dlp-gui.exe" if ext == "nsis" else "Path"))
                if not executables and ext == "msi":
                    for cab in list(root.rglob("*.cab")):
                        run(seven, "x", "-y", f"-o{root/'cab'}", cab, stdout=subprocess.DEVNULL)
                    executables = list(root.rglob("Path"))
                assert len(executables) == 1, (name, executables)
                check_pe(executables[0], machine)
            checks.append(f"Windows {arch} {ext}: installer integrity and payload PE machine")
    check_deb(asset_dir / UPDATES["linux-x86_64-deb"], "amd64", 62)
    check_deb(asset_dir / UPDATES["linux-aarch64-deb"], "arm64", 183)
    checks.append("Linux ARM64: Debian ar/control/entire data extraction and AArch64 ELF")
    rpm = asset_dir / UPDATES["linux-x86_64-rpm"]
    with tempfile.TemporaryDirectory() as td:
        stock = pathlib.Path(td) / "YDL.GUI-1.1.1-1.x86_64.rpm"
        run("curl","--fail","--location","--silent","--show-error","--retry","2",
            "https://github.com/imsyy/yt-dlp-gui/releases/download/v1.1.1/"+stock.name,"-o",stock)
        assert sha256(stock)=="8338628984492e5ed71056982d54dcdad06eacc7d6a4febd13bb3e83c38b6af6"
        # Stable reference is diagnostic only, candidate must pass every check.
        try:
            check_rpm_payload(stock,"1.1.1")
        except Exception as e:
            print("Stable RPM validation diagnostic", type(e).__name__, str(e), flush=True)
    check_rpm_payload(rpm,VERSION)
    image = asset_dir / UPDATES["linux-x86_64-appimage"]
    with image.open("rb") as f:
        hdr = f.read(20)
    assert hdr[:6] == b"\x7fELF\x02\x01" and struct.unpack_from("<H", hdr, 18)[0] == 62
    checks.append("Linux x64: .deb metadata and contents, RPM native digests and independent full-file hash/ELF checks, AppImage ELF machine")
    for check in checks:
        print(check, flush=True)
    return checks

def main():
    # Only run on the dedicated branch. Do not edit any tag, release, asset or issue.
    assert os.environ["GITHUB_REPOSITORY"] == REPO
    assert os.environ["GITHUB_REF"] == "refs/heads/test/v120-draft-verification"
    check_tag()
    run_info = run_checks()
    assert api(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.1.2"
    releases = []
    for page in range(1, 1001):
        batch = api(f"repos/{REPO}/releases?per_page=100&page={page}")
        releases.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise AssertionError("release pagination did not terminate")
    matching = [r for r in releases if r["tag_name"] == TAG]
    assert len(matching) == 1 and matching[0]["id"] == RELEASE_ID, ("Draft not visible or duplicate tag", len(releases), [r["id"] for r in matching])
    draft = api(f"repos/{REPO}/releases/{RELEASE_ID}")
    assert draft["tag_name"] == TAG
    assert draft["draft"] and not draft["prerelease"] and draft["published_at"] is None
    assert draft["target_commitish"] in {SHA, "master", "refs/heads/master"}
    release_id = draft["id"]
    assert release_id == RELEASE_ID, (release_id, RELEASE_ID)
    body_sha256 = hashlib.sha256((draft["body"] or "").encode("utf-8")).hexdigest()
    assert body_sha256 == "92c744c8967a0727981c355c552375fac79e4c2225e3be2635c5be59e5e0bd9b", "Draft notes changed after finalization"
    rows = api(f"repos/{REPO}/releases/{release_id}/assets?per_page=100")
    metadata = {a["name"]: a for a in rows}
    assert len(rows) == len(metadata) == 23 and set(metadata) == ALL_ASSETS, sorted(metadata)
    assert set(a["id"] for a in rows) == set(a["id"] for a in draft["assets"])
    # This config comes from the exact tagged commit, not the verifier branch.
    cfg = api(f"repos/{REPO}/contents/src-tauri/tauri.conf.json?ref={SHA}")
    config = json.loads(base64.b64decode(cfg["content"]))
    assert config["version"] == VERSION
    pubkey = config["plugins"]["updater"]["pubkey"]
    with tempfile.TemporaryDirectory() as td:
        download = pathlib.Path(td)
        asset_dir = download / "assets"
        asset_dir.mkdir()
        for name, a in metadata.items():
            api(f"repos/{REPO}/releases/assets/{a['id']}", binary=asset_dir / name)
        assets, selections = check_asset_contents(asset_dir, metadata, pubkey, os.environ["MINISIGN"])
        ci, ci_sigs = check_ci_hashes(download, assets)
        static = check_installers(asset_dir)
    # Recheck tag/draft identities after potentially long file verification.
    check_tag()
    after = api(f"repos/{REPO}/releases/{release_id}")
    assert after["draft"] and after["tag_name"] == TAG
    assert hashlib.sha256((after["body"] or "").encode("utf-8")).hexdigest() == body_sha256
    assert {a["name"]:(a["id"], a["size"], a.get("digest")) for a in after["assets"]} == {
        name:(a["id"], a["size"], a.get("digest")) for name,a in metadata.items()
    }
    assert api(f"repos/{REPO}/releases/latest")["tag_name"] == "v1.1.2"
    report = {
        "repo": REPO, "tag": TAG, "tag_sha": SHA, "release_id": release_id,
        "release_target_commitish": draft["target_commitish"], "body_sha256": body_sha256,
        "draft": True, "release_run": run_info, "assets": assets, "manifest_sha256": assets["latest.json"]["sha256"],
        "updater_selectors": selections, "signature_count": 10, "ci_package_matches": ci,
        "ci_signature_matches": ci_sigs,
        "static_installers": static, "publication": "not performed"
    }
    pathlib.Path("verification").mkdir(exist_ok=True)
    pathlib.Path("verification/report.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    print("Verified exact draft:", release_id, "23 assets, 10 signatures, 16 selectors, 9 CI packages and 1 CI signature", flush=True)

if __name__ == "__main__":
    main()
