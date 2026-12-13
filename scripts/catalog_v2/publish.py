"""Publish one complete desktop release to the existing OSS bucket.

Run with the systemd service or use --build-only for an offline/local build.
State and authentication stay outside the public release.
"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from catalog import BASE, IMAGE_HOSTS, build

AGENT = "Mozilla/5.0 (compatible; MBVGen-Catalog/2.0; +https://github.com/Nick-bit233/mai-gen-videob50)"
SOURCES = {
    "dx": "https://miruku.dxrating.net/api/v1/dxdata",
    "dx_versions": "https://raw.githubusercontent.com/gekichumai/dxrating/main/packages/maimai-domain/src/region-versions.ts",
    "otm": "https://otoge-db.net/maimai/data/music-ex.json",
    "otc": "https://otoge-db.net/chunithm/data/music-ex.json",
    "chu_jp": "https://chunithm.sega.jp/storage/json/music.json",
    "support": "https://static.chunisupport.net/compat/reiwa/1/chunirec_all.json",
    "chu_versions": "https://static.chunisupport.net/compat/reiwa/1/chunithm_versions.json",
    "chumar": "https://chunimaru.fuwamofu.net/api/songdb/intl",
    "fishm": "https://www.diving-fish.com/api/maimaidxprober/music_data",
    "fishc_versions": "https://www.diving-fish.com/api/chunithmprober/latest_version",
    "fishc": "https://www.diving-fish.com/api/chunithmprober/music_data",
    "lxm": "https://maimai.lxns.net/api/v0/maimai/song/list",
    "lxc": "https://maimai.lxns.net/api/v0/chunithm/song/list",
}
GAMES = ("maimai", "chunithm")
DEFAULT_REMOTE = "catalog-metadata:nickbit-maigen-images/metadata_json/v2"


def get(url, limit, timeout=30, headers=None):
    request_headers = {"User-Agent": AGENT, "Accept": "*/*"}
    if urlsplit(url).hostname == "new.chunithm-net.com":
        request_headers["Referer"] = "https://chunithm.sega.jp/"
    req = Request(url, headers=request_headers)
    with urlopen(req, timeout=timeout) as r:
        if headers is not None:
            headers.update(r.headers)
        data = r.read(limit + 1)
        if len(data) > limit:
            raise ValueError("upstream object too large")
        return data


def fetch_upstream(name, url, attempt, headers):
    if name == "dx_versions":
        path = "packages/maimai-domain/src/region-versions.ts"
        if attempt == 1:
            body = get(
                "https://api.github.com/repos/gekichumai/dxrating/contents/" + path + "?ref=main", 65536
            )
            return base64.b64decode(json.loads(body)["content"])
        if attempt == 2:
            url = "https://cdn.jsdelivr.net/gh/gekichumai/dxrating@main/" + path
    if name in ("otm", "otc") and attempt == 1:
        game = "maimai" if name == "otm" else "chunithm"
        url = f"https://raw.githubusercontent.com/zvuc/otoge-db/main/{game}/data/music-ex.json"
    return get(url, 40 * 1024 * 1024, headers=headers)


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(payload, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        f.write("\n")
    os.replace(f.name, path)


def fetch_inputs():
    def source(item):
        name, url = item
        for attempt in range(3):
            try:
                headers = {}
                raw = fetch_upstream(name, url, attempt, headers)
                payload = raw.decode("utf-8-sig") if name == "dx_versions" else json.loads(raw)
                return name, payload, {k.lower(): v for k, v in headers.items()}
            except Exception as exc:
                if attempt == 2:
                    raise RuntimeError(f"Upstream {name} unavailable: {exc}") from exc
                time.sleep(2**attempt)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(source, SOURCES.items()))
    inputs = {name: payload for name, payload, _ in results}
    jp_headers = next(headers for name, _, headers in results if name == "support")
    modified = parsedate_to_datetime(jp_headers["last-modified"])
    # A new JP release can reach the official list before the prober snapshot.
    # Do not label old constants with the new version during this interval.
    from zoneinfo import ZoneInfo

    inputs["support_as_of"] = modified.astimezone(ZoneInfo("Asia/Tokyo")).date().isoformat()
    # This archive supplies an image fallback for removed songs. A failure here
    # must not prevent updating the six canonical regional chart datasets.
    try:
        inputs["chuni_art"] = json.loads(
            get("https://dp4p6x0xfi5o9.cloudfront.net/chunithm/data.json", 32 * 1024 * 1024)
        )
    except (OSError, ValueError) as exc:
        print(f"Historical jacket index unavailable: {exc}", flush=True)
    return inputs


def object_name(game, s):
    if not s["jackets"]:
        return None
    path = urlsplit(s["jackets"][0]).path
    basename = Path(path).stem
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", basename):
        raise ValueError("invalid upstream image filename")
    return f"jackets/{game}/{basename}.png"


def convert_image(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in IMAGE_HOSTS
        or parsed.username
        or parsed.password
    ):
        raise ValueError("unexpected image origin")
    raw = get(url, 8 * 1024 * 1024, timeout=12)
    if not (
        raw.startswith(b"\x89PNG\r\n\x1a\n")
        or raw.startswith(b"\xff\xd8\xff")
        or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
    ):
        raise ValueError("invalid image signature")
    ff = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-max_pixels",
            "16777216",
            "-threads",
            "1",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-vf",
            "scale=w='min(512,iw)':h='min(512,ih)':force_original_aspect_ratio=decrease",
            "-threads",
            "1",
            "-vcodec",
            "png",
            "-f",
            "image2pipe",
            "pipe:1",
        ],
        input=raw,
        capture_output=True,
        timeout=20,
    )
    if ff.returncode or not ff.stdout.startswith(b"\x89PNG"):
        raise ValueError("image could not be decoded")
    return ff.stdout


class Store:
    def __init__(self, remote, config):
        self.remote = remote
        self.flags = [
            "--config",
            str(config),
            "--s3-no-check-bucket",
            "--s3-disable-checksum",
            "--s3-acl",
            "public-read",
            "--retries",
            "2",
            "--low-level-retries",
            "2",
            "--contimeout",
            "12s",
            "--timeout",
            "1m",
        ]

    def file(self, path, key):
        subprocess.run(
            ["rclone", "copyto", str(path), self.remote + "/" + key, "--no-check-dest", *self.flags],
            check=True,
            timeout=180,
        )

    def folder(self, path):
        subprocess.run(
            [
                "rclone",
                "copy",
                str(path),
                self.remote,
                "--no-check-dest",
                "--transfers",
                "8",
                *self.flags,
            ],
            check=True,
            timeout=1800,
        )


def mirror(catalogs, state, store, workers):
    previous = state / "mirrored.json"
    mirrored = set(json.loads(previous.read_bytes())) if previous.is_file() else set()
    groups = {}
    for cat in catalogs:
        for s in cat["songs"]:
            key = object_name(cat["game"], s)
            if key:
                groups.setdefault(key, []).append(s)
    pending = [k for k in groups if k not in mirrored]
    print(f"Art: {len(groups)} unique covers; {len(pending)} pending", flush=True)
    # Batches are committed independently. A failed PUT is retried next time,
    # and no URL is published for a failed download.
    misses = 0
    for offset in range(0, len(pending), 120):
        batch = pending[offset : offset + 120]
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            folder = Path(tmp)

            def download(key):
                urls = dict.fromkeys(u for s in groups[key] for u in s["jackets"])
                for url in urls:
                    try:
                        png = convert_image(url)
                    except (OSError, ValueError, subprocess.SubprocessError):
                        continue
                    target = folder / key
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(png)
                    return key
                return None

            with ThreadPoolExecutor(max_workers=workers) as executor:
                ready = [k for k in executor.map(download, batch) if k]
            if ready:
                store.folder(folder)
                probe = get(BASE + "/" + ready[0], 2 * 1024 * 1024)
                if not probe.startswith(b"\x89PNG"):
                    raise ValueError("uploaded cover not anonymously readable")
                mirrored.update(ready)
                write_json(previous, sorted(mirrored))
            misses += len(batch) - len(ready)
            print(
                f"Art {min(offset+len(batch),len(pending))}/{len(pending)}; {misses} unavailable",
                flush=True,
            )
    if not groups or len(set(groups) & mirrored) < len(groups) * 0.9:
        raise ValueError("mirror coverage below 90%; keeping previous active release")
    for key, songs in groups.items():
        if key in mirrored:
            for s in songs:
                s["jackets"].insert(0, BASE + "/" + key)
    return {"available": len(set(groups) & mirrored), "total": len(groups), "unavailable": misses}


def release(state, store=None, workers=8):
    revision = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    directory = state / "releases" / revision
    inputs = fetch_inputs()
    catalogs = [build(game, inputs, revision) for game in GAMES]
    previous = state / "active.json"
    if previous.is_file():
        rev = json.loads(previous.read_bytes())["revision"]
        for cat in catalogs:
            prior = json.loads((state / "releases" / rev / (cat["game"] + ".json")).read_bytes())

            def counts(c):
                return {
                    area: sum(1 for s in c["songs"] for ch in s["charts"] if area in ch["regions"])
                    for area in ("jp", "cn", "intl")
                }

            old, new = counts(prior), counts(cat)
            if any(new[a] < old[a] * 0.85 for a in old):
                raise ValueError(f"{cat['game']}: abrupt region coverage reduction: {old} -> {new}")
    art = mirror(catalogs, state, store, workers) if store else {}
    for cat in catalogs:
        name = cat["game"] + ".json"
        write_json(directory / name, cat)
        if store:
            key = f"releases/{revision}/{name}"
            store.file(directory / name, key)
            public = json.loads(get(BASE + "/" + key, 40 * 1024 * 1024))
            if public != cat:
                raise ValueError(f"Public release differs: {name}")
    pointer = {"schema_version": 2, "revision": revision}
    write_json(directory / "active.json", pointer)
    if store:
        store.file(directory / "active.json", "active.json")
        if json.loads(get(BASE + "/active.json?revision=" + revision, 16384)) != pointer:
            raise ValueError("active pointer readback failed")
        write_json(previous, pointer)
    print(
        json.dumps(
            {
                "revision": revision,
                "art": art,
                "games": {
                    c["game"]: {"songs": len(c["songs"]), "versions": c["versions"]} for c in catalogs
                },
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return directory


def main():
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path("/etc/mbvgen/secrets/catalog/metadata.conf"))
    parser.add_argument("--remote", default=DEFAULT_REMOTE, choices=[DEFAULT_REMOTE])
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--workers", type=int, choices=range(1, 17), default=8)
    args = parser.parse_args()
    args.state.mkdir(parents=True, exist_ok=True)
    with (args.state / "update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        release(args.state, None if args.build_only else Store(args.remote, args.config), args.workers)


if __name__ == "__main__":
    main()
