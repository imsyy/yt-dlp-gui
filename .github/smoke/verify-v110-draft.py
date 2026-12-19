import base64, hashlib, json, os, re, subprocess
from pathlib import Path
from urllib.parse import quote

REPO = "repos/imsyy/yt-dlp-gui"
SHA = "6bde558cce5c995729eb2ce5316a0fc1af7f838b"
OLD_SHA = "9c072814a19375f99e765f552f189474293df0c0"
TAG = "v1.1.0"
OLD_TAG = "v1.0.1"
EXPECTED_RUN = 50485853327
WORK = Path(os.environ["RUNNER_TEMP"]) / "ydl-upgrade-smoke"

def gh(path):
    return json.loads(subprocess.check_output(["gh", "api", f"{REPO}/{path}"], timeout=45))
def sha256(file):
    h=hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
def download(asset):
    dst = WORK / "assets" / asset["name"]
    with dst.open("wb") as output:
        subprocess.run(["gh", "api", "-H", "Accept: application/octet-stream",
                        f"{REPO}/releases/assets/{asset['id']}"],
                        stdout=output, check=True, timeout=180)
    assert dst.stat().st_size == asset["size"], asset["name"]
    expected = asset["digest"].removeprefix("sha256:")
    assert re.fullmatch(r"[a-f0-9]{64}", expected), asset["name"]
    assert sha256(dst) == expected, asset["name"]
    return dst
def sigbytes(data):
    data = data.strip()
    if data.startswith(b"untrusted comment:"):
        return data
    return base64.b64decode(data, validate=True)

assert gh(f"git/ref/tags/{TAG}")["object"] == {"type":"commit", "sha": SHA, "url": f"https://api.github.com/{REPO}/git/commits/{SHA}"}
assert gh("releases/latest")["tag_name"] == OLD_TAG
run = gh(f"actions/runs/{EXPECTED_RUN}")
assert run["head_sha"] == SHA and run["head_branch"] == TAG and run["conclusion"] == "success"
jobs = gh(f"actions/runs/{EXPECTED_RUN}/jobs?per_page=20")["jobs"]
targets = {"x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc", "x86_64-unknown-linux-gnu", "x86_64-apple-darwin", "aarch64-apple-darwin"}
assert {j["name"].split(", ")[-1].removesuffix(")") for j in jobs if j["name"].startswith("release (") and j["conclusion"] == "success"} == targets
assert any(j["name"] == "verify-tag" and j["conclusion"] == "success" for j in jobs)
releases = [x for x in gh("releases?per_page=30") if x["tag_name"] == TAG]
assert len(releases) == 1 and releases[0]["draft"] and not releases[0]["prerelease"]
release = gh(f"releases/{releases[0]['id']}")
print("EXACT_DRAFT_ID="+str(release["id"]), flush=True)
(WORK / "assets").mkdir(parents=True, exist_ok=True)
(WORK / "site").mkdir(parents=True, exist_ok=True)
def updater_pubkey(ref):
    conf = gh(f"contents/src-tauri/tauri.conf.json?ref={ref}")
    return json.loads(base64.b64decode(conf["content"]))["plugins"]["updater"]["pubkey"]
pubkey = updater_pubkey(OLD_SHA)
assert pubkey == updater_pubkey(SHA)
pub = WORK / "updater.pub"
pub.write_bytes(base64.b64decode(pubkey, validate=True))
mapping = {}
for arch, suffix in (("x86_64", "x64"), ("aarch64", "arm64")):
    base = f"YDL.GUI_1.1.0_{suffix}"
    mapping[f"windows-{arch}"] = mapping[f"windows-{arch}-msi"] = base + "_en-US.msi"
    mapping[f"windows-{arch}-nsis"] = base + "-setup.exe"
for arch, suffix in (("x86_64", "x64"), ("aarch64", "aarch64")):
    mapping[f"darwin-{arch}"] = mapping[f"darwin-{arch}-app"] = f"YDL.GUI_{suffix}.app.tar.gz"
mapping["linux-x86_64"] = mapping["linux-x86_64-appimage"] = "YDL.GUI_1.1.0_amd64.AppImage"
mapping["linux-x86_64-deb"] = "YDL.GUI_1.1.0_amd64.deb"
mapping["linux-x86_64-rpm"] = "YDL.GUI-1.1.0-1.x86_64.rpm"
signed = set(mapping.values())
dmgs = {"YDL.GUI_1.1.0_x64.dmg", "YDL.GUI_1.1.0_aarch64.dmg"}
expected = signed | {s+".sig" for s in signed} | dmgs | {"latest.json"}
assets = {a["name"]:a for a in release["assets"]}
assert len(expected) == 21 and len(mapping) == 14 and len(signed) == 9
assert len(assets) == len(release["assets"]) and set(assets) == expected, (set(assets)-expected, expected-set(assets))
manifest_path = download(assets["latest.json"])
manifest = json.loads(manifest_path.read_bytes())
assert manifest["version"].removeprefix("v") == TAG[1:]
assert set(manifest["platforms"]) == set(mapping), set(manifest["platforms"])
pkg_signatures = {}
for key, name in mapping.items():
    item = manifest["platforms"][key]
    quoted = quote(name, safe="._-")
    assert item["url"] == f"https://github.com/imsyy/yt-dlp-gui/releases/download/{TAG}/{quoted}", (key,item["url"])
    sig = sigbytes(item["signature"].encode())
    assert pkg_signatures.setdefault(name,sig) == sig, key
for name in sorted(signed):
    package = download(assets[name])
    sig_asset = download(assets[name+".sig"])
    signature = WORK / "test.minisig"
    assert sigbytes(sig_asset.read_bytes()) == pkg_signatures[name], name
    signature.write_bytes(pkg_signatures[name]+b"\n")
    subprocess.run(["minisign","-V","-q","-p",str(pub),"-x",str(signature),"-m",str(package)],check=True,timeout=60)
    print("VERIFIED_ASSET", name, assets[name]["id"], sha256(package), flush=True)
for name in sorted(dmgs):
    package = download(assets[name])
    print("VERIFIED_DIRECT_DOWNLOAD_DIGEST", name, assets[name]["id"], sha256(package), flush=True)
from shutil import copyfile
copyfile(WORK/"assets"/mapping["linux-x86_64"], WORK/"site"/"candidate.AppImage")
manifest["platforms"] = {key: dict(manifest["platforms"][key], url="https://127.0.0.1:18443/candidate.AppImage") for key in ("linux-x86_64","linux-x86_64-appimage")}
(WORK/"site"/"latest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
print("EXACT_MANIFEST_ASSET_ID="+str(assets["latest.json"]["id"]))
print("EXACT_MANIFEST_SHA256="+sha256(manifest_path))
print("Verified 14 updater selectors, 9 updater signatures and all 21 draft assets", flush=True)
