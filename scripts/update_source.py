#!/usr/bin/env python3
"""Generate an AltStore/SideStore source.json from config.json.

For every enabled app in config.json this script:
  1. Lists the upstream repo's GitHub Releases and picks the newest ones
     that carry an .ipa asset matching the configured pattern.
  2. Downloads each IPA (cached in .cache/) and reads the real metadata
     from the package itself: bundle id, version, build number, minimum
     iOS version, privacy usage descriptions and entitlements.
  3. Extracts the app icon into icons/ when a usable PNG is present.
  4. Writes source.json. If an app fails, its previous entry is kept.

Run by .github/workflows/update.yml every day at 00:00 Beijing time.
"""
import base64
import json
import os
import plistlib
import re
import struct
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".cache")
MAX_VERSIONS = 5
SKIP_ENTITLEMENTS = {"application-identifier", "com.apple.developer.team-identifier"}


def http_get(url, binary=False):
    req = urllib.request.Request(url, headers={"User-Agent": "xingIpa-source-updater"})
    token = os.environ.get("GITHUB_TOKEN")
    if token and "api.github.com" in url:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    return data if binary else json.loads(data)


def download_ipa(asset):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{asset['id']}-{asset['name']}")
    if os.path.exists(path) and os.path.getsize(path) == asset["size"]:
        return path
    data = http_get(asset["browser_download_url"], binary=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def entitlements_from_macho(data):
    """Pull the entitlements plist out of a Mach-O code signature."""
    found = set()

    def parse_thin(buf, offset):
        if len(buf) < offset + 32:
            return
        magic = struct.unpack_from("<I", buf, offset)[0]
        if magic not in (0xFEEDFACF, 0xFEEDFACE):
            return
        is64 = magic == 0xFEEDFACF
        ncmds = struct.unpack_from("<I", buf, offset + 16)[0]
        pos = offset + (32 if is64 else 28)
        for _ in range(ncmds):
            if pos + 8 > len(buf):
                return
            cmd, cmdsize = struct.unpack_from("<II", buf, pos)
            if cmdsize < 8:
                return
            if cmd == 0x1D:  # LC_CODE_SIGNATURE
                dataoff, datasize = struct.unpack_from("<II", buf, pos + 8)
                parse_superblob(buf[offset + dataoff: offset + dataoff + datasize])
            pos += cmdsize

    def parse_superblob(blob):
        if len(blob) < 12 or struct.unpack_from(">I", blob, 0)[0] != 0xFADE0CC0:
            return
        count = struct.unpack_from(">I", blob, 8)[0]
        for i in range(count):
            if 12 + i * 8 + 8 > len(blob):
                return
            blob_type, blob_off = struct.unpack_from(">II", blob, 12 + i * 8)
            if blob_type != 5:  # CSSLOT_ENTITLEMENTS
                continue
            if blob_off + 8 > len(blob):
                return
            magic, length = struct.unpack_from(">II", blob, blob_off)
            if magic != 0xFADE7171:
                continue
            try:
                plist = plistlib.loads(blob[blob_off + 8: blob_off + length])
                found.update(plist.keys())
            except Exception:
                pass

    if len(data) >= 8 and struct.unpack_from(">I", data, 0)[0] == 0xCAFEBABE:
        narch = struct.unpack_from(">I", data, 4)[0]
        for i in range(narch):
            base = 8 + i * 20
            if base + 20 > len(data):
                break
            offset = struct.unpack_from(">I", data, base + 8)[0]
            parse_thin(data, offset)
    else:
        parse_thin(data, 0)
    return found


def entitlements_from_provision(data):
    start = data.find(b"<?xml")
    end = data.find(b"</plist>")
    if start < 0 or end < 0:
        return set()
    try:
        plist = plistlib.loads(data[start:end + len(b"</plist>")])
        return set(plist.get("Entitlements", {}).keys())
    except Exception:
        return set()


def read_ipa(path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        info_name = next(
            n for n in names
            if n.startswith("Payload/") and n.count("/") == 2
            and n.endswith(".app/Info.plist")
        )
        app_dir = info_name.rsplit("/", 1)[0] + "/"
        info = plistlib.loads(z.read(info_name))
        entitlements = set()
        exe = info.get("CFBundleExecutable")
        if exe and app_dir + exe in names:
            entitlements |= entitlements_from_macho(z.read(app_dir + exe))
        prov = app_dir + "embedded.mobileprovision"
        if prov in names:
            entitlements |= entitlements_from_provision(z.read(prov))
        icon = None
        icon_candidates = [
            n for n in names
            if n.startswith(app_dir) and n.count("/") == 2
            and n.lower().endswith(".png")
            and ("appicon" in n.lower() or "icon" in n.lower())
        ]
        icon_candidates.sort(key=lambda n: z.getinfo(n).file_size, reverse=True)
        for cand in icon_candidates:
            data = z.read(cand)
            if data[:8] == b"\x89PNG\r\n\x1a\n" and b"CgBI" not in data[:64]:
                icon = data
                break
    return info, sorted(entitlements - SKIP_ENTITLEMENTS), icon


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def build_app(cfg, repo_full):
    releases = http_get(
        f"https://api.github.com/repos/{cfg['repo']}/releases?per_page=30"
    )
    pattern = re.compile(cfg.get("assetPattern", r"\.ipa$"), re.IGNORECASE)
    versions = []
    seen = set()
    bundle_id = None
    privacy = {}
    entitlements = []
    icon_data = None
    for rel in releases:
        if rel.get("draft"):
            continue
        if rel.get("prerelease") and not cfg.get("includePrerelease"):
            continue
        asset = next(
            (a for a in rel.get("assets", []) if pattern.search(a["name"])), None
        )
        if not asset:
            continue
        info, ents, icon = read_ipa(download_ipa(asset))
        version = str(info.get("CFBundleShortVersionString", rel["tag_name"].lstrip("v")))
        build = str(info.get("CFBundleVersion", "1"))
        if (version, build) in seen:
            continue
        seen.add((version, build))
        if bundle_id is None:
            bundle_id = info["CFBundleIdentifier"]
            privacy = {
                k: str(v) for k, v in info.items() if k.endswith("UsageDescription")
            }
            entitlements = ents
            icon_data = icon
        body = (rel.get("body") or "").strip()
        versions.append({
            "version": version,
            "buildVersion": build,
            "date": (rel.get("published_at") or rel.get("created_at") or "")[:10],
            "localizedDescription": body[:600] or f"{cfg['name']} {version}",
            "downloadURL": asset["browser_download_url"],
            "size": asset["size"],
            "minOSVersion": str(info.get("MinimumOSVersion", "15.0")),
        })
        if len(versions) >= MAX_VERSIONS:
            break
    if not versions or not bundle_id:
        raise RuntimeError(f"no matching IPA release found for {cfg['repo']}")

    owner = cfg["repo"].split("/")[0]
    # A config iconURL (e.g. the project's official icon) wins over the
    # extracted IPA icon and the GitHub-owner-avatar fallback. The fallback
    # is a personal avatar for single-author repos, not the app icon.
    icon_url = cfg.get("iconURL") or f"https://github.com/{owner}.png?size=256"
    if icon_data and not cfg.get("iconURL"):
        slug = slugify(cfg["name"])
        os.makedirs(os.path.join(ROOT, "icons"), exist_ok=True)
        with open(os.path.join(ROOT, "icons", f"{slug}.png"), "wb") as f:
            f.write(icon_data)
        icon_url = (
            f"https://raw.githubusercontent.com/{repo_full}/main/icons/{slug}.png"
        )

    return {
        "name": cfg["name"],
        "bundleIdentifier": bundle_id,
        "developerName": cfg.get("developerName", owner),
        "subtitle": cfg.get("subtitle", ""),
        "localizedDescription": cfg.get("description", ""),
        "iconURL": icon_url,
        "tintColor": cfg.get("tintColor", "#3B82F6"),
        "category": cfg.get("category", "utilities"),
        "screenshots": [],
        "versions": versions,
        "appPermissions": {"entitlements": entitlements, "privacy": privacy},
    }


def main():
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        config = json.load(f)
    src_cfg = config["source"]
    repo_full = os.environ.get("GITHUB_REPOSITORY") or src_cfg["repository"]

    # The source icon ships as icon.b64 (text) and is decoded here so the
    # repository can be bootstrapped without a binary upload.
    b64_path = os.path.join(ROOT, "icon.b64")
    if os.path.exists(b64_path):
        with open(b64_path, encoding="utf-8") as f:
            icon_bytes = base64.b64decode(f.read().strip())
        with open(os.path.join(ROOT, "icon.png"), "wb") as f:
            f.write(icon_bytes)

    previous = {}
    source_path = os.path.join(ROOT, "source.json")
    if os.path.exists(source_path):
        try:
            with open(source_path, encoding="utf-8") as f:
                for app in json.load(f).get("apps", []):
                    previous[app["name"]] = app
        except Exception:
            pass

    apps = []
    failures = []
    for cfg in config["apps"]:
        if cfg.get("enabled") is False:
            print(f"skip {cfg['name']}: {cfg.get('disabledReason', 'disabled')}")
            continue
        try:
            app = build_app(cfg, repo_full)
            apps.append(app)
            latest = app["versions"][0]
            print(f"ok   {cfg['name']} {latest['version']} ({latest['buildVersion']})")
        except Exception as exc:
            failures.append(cfg["name"])
            print(f"FAIL {cfg['name']}: {exc}", file=sys.stderr)
            if cfg["name"] in previous:
                apps.append(previous[cfg["name"]])
                print(f"     kept previous entry for {cfg['name']}")

    seen_bundles = set()
    deduped = []
    for app in apps:
        if app["bundleIdentifier"] in seen_bundles:
            print(f"skip duplicate bundle id {app['bundleIdentifier']} ({app['name']})")
            continue
        seen_bundles.add(app["bundleIdentifier"])
        deduped.append(app)
    apps = deduped

    if not apps:
        print("no apps built; leaving source.json untouched", file=sys.stderr)
        return 1

    source = {
        "name": src_cfg["name"],
        "subtitle": src_cfg.get("subtitle", ""),
        "description": src_cfg.get("description", ""),
        "iconURL": f"https://raw.githubusercontent.com/{repo_full}/main/icon.png",
        "tintColor": src_cfg.get("tintColor", "#3B82F6"),
        "featuredApps": list(dict.fromkeys(a["bundleIdentifier"] for a in apps))[:5],
        "apps": apps,
        "news": [],
    }
    with open(source_path, "w", encoding="utf-8") as f:
        json.dump(source, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"source.json written with {len(apps)} apps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
