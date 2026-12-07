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
        options = {}
        for attribute, key in (("http-user-agent", "user-agent"), ("http-referrer", "referrer")):
            match = re.search(rf'\b{attribute}="([^"]+)"', line)
            if match:
                options[key] = match[1]
        match = re.search(r'\bhttp-header="Referer=([^"]+)"', line, re.IGNORECASE)
        if match:
            options["referrer"] = match[1]
        while following < len(lines) and (not lines[following].strip() or lines[following].startswith("#")):
            option = re.fullmatch(r"#EXTVLCOPT:http-(user-agent|referrer)=(.+)", lines[following])
            if option:
                options[option[1]] = option[2]
            if lines[following].startswith("#EXTINF:"):
                break
            following += 1
        if following < len(lines) and not lines[following].startswith("#"):
            yield line, lines[following].strip(), tuple(sorted(options.items()))


def probe(item):
    name, url, options = item
    safe_url = urllib.parse.quote(url, safe=":/?&=%+@,;~-._")
    start = time.monotonic()
    settings = dict(options)
    request = ["-user_agent", settings.get("user-agent", "Mozilla/5.0")]
    if "referrer" in settings:
        request.extend(["-referer", settings["referrer"]])
    try:
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-progress", "pipe:1",
             "-protocol_whitelist", "http,https,tcp,tls,crypto",
             *request, "-rw_timeout", "8000000",
             "-i", safe_url, "-map", "0:v:0", "-frames:v", "30", "-f", "null", "-"],
            capture_output=True, timeout=25,
        )
        frames = re.findall(rb"^frame=\s*(\d+)\s*$", result.stdout, re.MULTILINE)
        valid = result.returncode == 0 and any(int(count) >= 30 for count in frames)
    except subprocess.TimeoutExpired:
        valid = False
    return item, valid, round(time.monotonic() - start, 2)


def main():
    current = download(PUBLIC)
    if not current.startswith("#EXTM3U"):
        raise SystemExit("Could not read current playlist, refusing to overwrite")
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        feeds = list(pool.map(download, FEEDS))
    candidates = []
    seen = set()
    for feed in [current, *feeds]:
        for label, url, options in entries(feed):
            name = channel(label.rsplit(",", 1)[-1])
            candidate = (name, url, options)
            if name and url.startswith(("http://", "https://")) and candidate not in seen:
                seen.add(candidate)
                candidates.append(candidate)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(probe, candidates))
    chosen = {name: [] for name in NAMES}
    for (name, url, options), valid, seconds in sorted(results, key=lambda row: row[2]):
        if valid and len(chosen[name]) < 2 and all(url != existing for existing, _ in chosen[name]):
            chosen[name].append((url, options))
    print("Candidates and working streams:", {n: {"tested": sum(x[0][0] == n for x in results), "passed": sum(x[0][0] == n and x[1] for x in results), "published": len(chosen[n])} for n in NAMES})
    if not any(chosen.values()):
        raise SystemExit("No working streams; preserved current playlist")
    output = ["#EXTM3U"]
    for name, urls in chosen.items():
        for url, options in urls:
            output.append(f'#EXTINF:-1 tvg-name="{NAMES[name]}" group-title="體育",{NAMES[name]}')
            output.extend(f"#EXTVLCOPT:http-{key}={value}" for key, value in options)
            output.append(urllib.parse.quote(url, safe=":/?&=%+@,;~-._"))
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
    print("Published only tested CCTV5, Guangdong Sports and Five Star Sports streams")


if __name__ == "__main__":
    main()
