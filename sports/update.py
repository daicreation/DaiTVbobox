#!/usr/bin/env python3
"""Refresh three sports channels from maintained playlists."""
import concurrent.futures
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request

FEEDS = [
    "https://bit.ly/iptv-aptv",
    "https://iptv.yang-1989.xyz/playlist.m3u",
    "https://iptv.445569.xyz/live.m3u",
    "https://bit.ly/itvlist",
    "https://bit.ly/suxuang-v4",
    "https://raw.githubusercontent.com/vbskycn/iptv/master/tv/iptv4.m3u",
]
PUBLIC = "https://chilltv.chungchung.online/sports.m3u"
NAMES = {"CCTV5": "CCTV5", "广东体育": "广东体育", "五星体育": "五星体育"}


def channel(name):
    name = name.upper().replace(" ", "").replace("-", "").replace("廣東體育", "广东体育").replace("五星體育", "五星体育")
    if re.match(r"^CCTV5(?![+＋0-9])", name):
        return "CCTV5"
    for candidate in ("广东体育", "五星体育"):
        if candidate in name:
            return candidate
    return None


def download(url):
    result = subprocess.run(["curl", "-fsSL", "--max-time", "25", "--max-filesize", "8000000", url], capture_output=True, timeout=30)
    return result.stdout.decode("utf-8-sig", "replace") if result.returncode == 0 else ""


def entries(text):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("#EXTINF:"):
            continue
        following = i + 1
        while following < len(lines) and (not lines[following].strip() or lines[following].startswith("#")):
            following += 1
        if following < len(lines):
            yield line, lines[following].strip()


def probe(item):
    name, url = item
    safe_url = urllib.parse.quote(url, safe=":/?&=%+@,;~-._")
    start = time.monotonic()
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-user_agent", "Mozilla/5.0", "-rw_timeout", "8000000", "-analyzeduration", "3000000", "-probesize", "1000000", "-select_streams", "v:0", "-show_entries", "stream=codec_type", "-of", "json", safe_url], capture_output=True, timeout=15)
        valid = result.returncode == 0 and bool(json.loads(result.stdout).get("streams"))
    except (subprocess.TimeoutExpired, ValueError):
        valid = False
    return name, url, valid, round(time.monotonic() - start, 2)


def main():
    current = download(PUBLIC)
    if not current.startswith("#EXTM3U"):
        raise SystemExit("Could not read current playlist, refusing to overwrite")
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        feeds = list(pool.map(download, FEEDS))
    candidates = []
    seen = set()
    for feed in feeds:
        for label, url in entries(feed):
            name = channel(label.rsplit(",", 1)[-1])
            if name and url.startswith(("http://", "https://")) and (name, url) not in seen:
                seen.add((name, url))
                candidates.append((name, url))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(probe, candidates))
    chosen = {name: [] for name in NAMES}
    for name, url, valid, seconds in sorted(results, key=lambda row: row[3]):
        if valid and len(chosen[name]) < 2:
            chosen[name].append(url)
    print("Candidates and working streams:", {n: {"tested": sum(x[0] == n for x in results), "working": len(chosen[n])} for n in NAMES})
    if not any(chosen.values()):
        raise SystemExit("No working streams; preserved current playlist")
    blocks = re.split(r"(?=^#EXTINF:)", current, flags=re.MULTILINE)
    output = [blocks[0].rstrip("\n")]
    for block in blocks[1:]:
        label = block.splitlines()[0]
        name = channel(label.rsplit(",", 1)[-1])
        if not name or not chosen[name]:
            output.append(block.rstrip("\n"))
    for name, urls in chosen.items():
        for url in urls:
            output.extend([f'#EXTINF:-1 tvg-name="{NAMES[name]}" group-title="體育",{NAMES[name]}', url])
    content = "\n".join(output) + "\n"
    if os.environ.get("SPORTS_DRY_RUN") == "1":
        print("Dry run complete, no changes published")
        return
    account = os.environ["CF_ACCOUNT_ID"]
    namespace = os.environ["CF_KV_NAMESPACE_ID"]
    token = os.environ["CF_API_TOKEN"]
    endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account}/storage/kv/namespaces/{namespace}/values/sports_m3u_current"
    request = urllib.request.Request(endpoint, data=content.encode(), headers={"Authorization": f"Bearer {token}", "Content-Type": "text/plain"}, method="PUT")
    with urllib.request.urlopen(request, timeout=30) as response:
        if not json.load(response).get("success"):
            raise SystemExit("Cloudflare rejected playlist update")
    print("Published playlist; unchanged channels preserved")


if __name__ == "__main__":
    main()
