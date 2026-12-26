#!/usr/bin/env python3
"""download_log.py -- who downloads the books and paintings: readers or robots, from where.

Every download button on arasteh.art goes through the guestbook Worker's /dl/ route,
which records one event (time, file, country, network owner, kind of client, the
site the click came from; never an IP address) and then hands the file over from the
GitHub release, which still counts it as before (download_counts.py, `show downloads`).

    python download_log.py --setup         # once: make the private key, store it in the Worker
    python download_log.py                 # the last 7 days, summarised
    python download_log.py --days 30
    python download_log.py --day 2026-11-17 --raw    # every event of one day (TSV)
    python download_log.py --file Japanese --days 30 # one edition: where it was fetched from
    python download_log.py --people --days 8         # only the likely real people, new or seen before

The key lives in ~/.sedaha_stats_key (outside the repo) and as the Worker secret
STATS_KEY; only someone holding it can read the events. Output is ASCII only (the
console is cp1252), so non-Latin text in a user agent shows as '?'.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WORKER = "https://arasteh-guestbook.amir-arasteh.workers.dev/"
KEY_FILE = Path.home() / ".sedaha_stats_key"
WORKER_DIR = Path(__file__).resolve().parent / "guestbook-worker"
KINDS = ("browser", "hosted", "bot", "other", "none")
BURST_MINUTES, BURST_MIN = 30, 25   # this many downloads inside this window = a burst
# A "browser" whose network owner looks like a hosting/cloud/VPN/proxy provider is counted
# as "hosted": a real reader rarely downloads from a datacenter. Matched case-insensitively
# against the network-owner name; extend the list when a new one shows up.
HOSTING_HINTS = (
    "hosting", "host ", "cloud", "server", "data center", "datacenter", "colo", "vps", "vpn",
    "proxy", "amazon", "aws", "google", "microsoft", "azure", "oracle", "alibaba", "tencent",
    "digitalocean", "linode", "akamai", "ovh", "hetzner", "vultr", "choopa", "m247",
    "leaseweb", "contabo", "scaleway", "datacamp", "cdn77", "zenlayer", "g-core", "psychz",
    "quadranet", "colocrossing", "hostinger", "ionos", "cloudflare", "fastly",
    "collyer quay", "aceville", "income at raffles",   # Tencent Cloud's Singapore entities
)
# Cloud networks by AS number; the owner name alone can be a street address.
HOSTING_ASNS = {
    "132203": "Tencent Cloud", "45090": "Tencent Cloud", "45102": "Alibaba Cloud",
    "16509": "Amazon", "14618": "Amazon", "15169": "Google", "396982": "Google Cloud",
    "8075": "Microsoft", "14061": "DigitalOcean", "24940": "Hetzner", "16276": "OVH",
    "63949": "Akamai/Linode", "20473": "Vultr", "31898": "Oracle Cloud", "9009": "M247",
}


# --people: networks (AS numbers, one per line) whose Android phone is our own and is left out.
# Kept outside the repo, like the key, because this repo is public.
OWN_FILE = Path.home() / ".sedaha_own_networks"
OWN_ASNS = set(OWN_FILE.read_text(encoding="utf-8").split()) if OWN_FILE.is_file() else set()
LOG_START = dt.date(2026, 11, 16)
OLD_CHROME = 6      # a Chrome/Edge this many versions behind the newest one seen = proxy crawler
MASS_FILES = 10     # more files than this from one network and device in one day = mass downloader


def kind(e: dict) -> str:
    """The client kind, with browser-looking clients on hosting/VPN networks split off."""
    k = e.get("k", "none")
    owner = (e.get("o") or "").lower()
    if k == "browser" and (str(e.get("n", "")) in HOSTING_ASNS
                           or any(h in owner for h in HOSTING_HINTS)):
        return "hosted"
    return k


def provider(e: dict) -> str:
    return HOSTING_ASNS.get(str(e.get("n", "")), e.get("o", ""))


def a(text: object) -> str:
    return str(text).encode("ascii", "replace").decode("ascii")


def setup(new: bool) -> int:
    if KEY_FILE.is_file() and not new:
        key = KEY_FILE.read_text(encoding="utf-8").strip()
        print(f"using the existing key in {KEY_FILE}")
    else:
        key = secrets.token_urlsafe(32)
        KEY_FILE.write_text(key, encoding="utf-8")
        print(f"new key written to {KEY_FILE}")
    npx = "npx.cmd" if os.name == "nt" else "npx"
    print("storing it in the Worker as STATS_KEY (wrangler secret put) ...")
    done = subprocess.run([npx, "wrangler", "secret", "put", "STATS_KEY"], input=key,
                          text=True, cwd=WORKER_DIR)
    if done.returncode:
        print("wrangler failed; nothing else changed. Is wrangler logged in to the guestbook account?")
        return 1
    print("done. Deploy the Worker (npm run deploy) if you have not yet.")
    return 0


def tls() -> ssl.SSLContext:
    """System roots plus certifi's, when present: some Pythons (Inkscape's, first on PATH
    here) ship an OpenSSL that cannot see the Windows store and fail to verify the Worker."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


def fetch_day(day: str, key: str) -> list[dict]:
    req = urllib.request.Request(f"{WORKER}dl-stats?day={day}", headers={
        "Authorization": f"Bearer {key}", "User-Agent": "arasteh-download-log"})
    try:
        with urllib.request.urlopen(req, timeout=30, context=tls()) as r:
            return json.loads(r.read().decode("utf-8")).get("events", [])
    except urllib.error.HTTPError as exc:
        msg = {401: "the key was refused (run --setup again?)",
               503: "the Worker has no store or key yet (see --setup and the README)"}
        raise SystemExit(f"{day}: HTTP {exc.code}: {msg.get(exc.code, exc.reason)}")


def bursts(events: list[dict]) -> list[list[dict]]:
    """Runs of >= BURST_MIN downloads where each falls within BURST_MINUTES of the run's start."""
    out, i = [], 0
    ev = sorted(events, key=lambda e: e["t"])
    times = [dt.datetime.fromisoformat(e["t"].replace("Z", "+00:00")) for e in ev]
    while i < len(ev):
        j = i
        while j + 1 < len(ev) and times[j + 1] - times[i] <= dt.timedelta(minutes=BURST_MINUTES):
            j += 1
        if j - i + 1 >= BURST_MIN:
            out.append(ev[i:j + 1])
            i = j + 1
        else:
            i += 1
    return out


def top(counter: collections.Counter, n: int = 6) -> str:
    return ", ".join(f"{a(k) or '(none)'} {v}" for k, v in counter.most_common(n)) or "-"


def summarise(day: str, events: list[dict]) -> None:
    kinds = collections.Counter(kind(e) for e in events)
    print(f"\n{day}  total {len(events)}  " + "  ".join(f"{k} {kinds.get(k, 0)}" for k in KINDS))
    if not events:
        return
    readers = [e for e in events if kind(e) == "browser"]
    if len(readers) != len(events):
        print(f"  readers   : {len(readers)} (browsers on home/mobile networks)"
              + (f" from {top(collections.Counter(e.get('c', '') for e in readers))}" if readers else ""))
    hosted = [e for e in events if kind(e) == "hosted"]
    if hosted:
        print(f"  hosted    : {top(collections.Counter(provider(e) for e in hosted), 4)}")
    print(f"  countries : {top(collections.Counter(e.get('c', '') for e in events))}")
    print(f"  networks  : {top(collections.Counter(e.get('o', '') for e in events))}")
    print(f"  came from : {top(collections.Counter(e.get('f', '') for e in events))}")
    print(f"  files     : {top(collections.Counter(e.get('r', '') for e in events))}")
    bots = collections.Counter(e.get("u", "")[:70] for e in events if e.get("k") != "browser")
    if bots:
        print(f"  non-browser agents: {top(bots, 4)}")
    for run in bursts(events):
        net = collections.Counter(e.get("o", "") for e in run).most_common(1)[0]
        agent = collections.Counter(e.get("u", "")[:70] for e in run).most_common(1)[0][0]
        land = collections.Counter(e.get("c", "") for e in run).most_common(1)[0][0]
        print(f"  BURST {run[0]['t'][11:16]}-{run[-1]['t'][11:16]} UTC: {len(run)} files, "
              f"{len({e.get('a') for e in run})} distinct; network {a(net[0]) or '?'} ({net[1]}), "
              f"country {land or '?'}, agent {a(agent) or '(none)'}")


def device(ua: str) -> str:
    system = next((name for mark, name in (
        ("Android", "Android phone"), ("iPhone", "iPhone"), ("iPad", "iPad"),
        ("Macintosh", "Mac"), ("Windows", "Windows PC"), ("Linux", "Linux PC")) if mark in ua), "?")
    for mark, name in (("SamsungBrowser", "Samsung browser"), ("FxiOS", "Firefox"),
                       ("Firefox", "Firefox"), ("Edg", "Edge"), ("OPR", "Opera"),
                       ("CriOS", "Chrome"), ("Chrome", "Chrome"), ("Safari", "Safari")):
        if mark in ua:
            return f"{system}, {name}"
    return f"{system}, ?"


def chrome_version(e: dict) -> int:
    """Chrome/Edge version, or 0 when it says nothing (Samsung's engine lags on purpose)."""
    ua = e.get("u", "")
    found = re.search(r"(?:Chrome|CriOS)/(\d+)", ua)
    return int(found.group(1)) if found and "SamsungBrowser" not in ua else 0


def people(events: list[dict], since: str) -> None:
    """The downloads since `since` that look like real people; older events only tell who is new."""
    def who(e: dict) -> tuple:
        return (e.get("c", ""), str(e.get("n", "")), device(e.get("u", "")))

    newest = max((chrome_version(e) for e in events if kind(e) == "browser"), default=0)
    per_day = collections.Counter((e["t"][:10], who(e)) for e in events)
    likely, maybe = collections.defaultdict(list), collections.defaultdict(list)
    dropped, recent = collections.Counter(), 0
    for e in sorted(events, key=lambda e: e["t"]):
        now, ua, version = e["t"][:10] >= since, e.get("u", ""), chrome_version(e)
        recent += now
        mobile = any(m in ua for m in ("Android", "iPhone", "iPad"))
        if kind(e) != "browser":
            why = "robots and cloud networks"
        elif str(e.get("n", "")) in OWN_ASNS and "Android" in ua and "SamsungBrowser" not in ua:
            why = "our own phone"
        elif per_day[(e["t"][:10], who(e))] > MASS_FILES:
            why = "mass downloads"
        elif version and version < newest - OLD_CHROME:
            why = "old Chrome (proxy crawler)"
        elif not e.get("f") and not mobile:
            why = "computer, no page it came from (proxy crawler)"
        else:
            (likely if e.get("f") else maybe)[who(e)].append(e)
            continue
        dropped[why] += now
    print(f"since {since}: {recent} downloads; newest Chrome seen {newest}")
    for title, groups in (("LIKELY REAL PEOPLE", likely), ("MAYBE (phone, no page it came from)", maybe)):
        shown = {k: v for k, v in groups.items() if v[-1]["t"][:10] >= since}
        print(f"\n{title}: {len(shown)}")
        for (land, _, dev), ev in shown.items():
            first = ev[0]["t"][:10]
            print(f"  {'NEW' if first >= since else 'seen before, first ' + first}: {a(land)}, "
                  f"{a(ev[0].get('o', ''))}, {dev}")
            for e in ev:
                if e["t"][:10] >= since:
                    print(f"      {e['t'][:16]} UTC  {a(e.get('r', ''))}  {a(e.get('a', ''))}")
    print("\nleft out: " + (", ".join(f"{k} {v}" for k, v in dropped.most_common() if v) or "nothing"))


def main() -> int:
    ap = argparse.ArgumentParser(description="Summarise who downloads the books and paintings.")
    ap.add_argument("--setup", action="store_true", help="make/store the private key (once)")
    ap.add_argument("--new-key", action="store_true", help="with --setup: replace the key")
    ap.add_argument("--days", type=int, default=7, help="how many days back (default 7)")
    ap.add_argument("--day", help="one day, YYYY-MM-DD (UTC)")
    ap.add_argument("--raw", action="store_true", help="print every event as TSV")
    ap.add_argument("--file", help="only files whose name contains this, e.g. Japanese or .epub")
    ap.add_argument("--people", action="store_true",
                    help="only the likely real people of the last --days days, new or seen before")
    args = ap.parse_args()
    if args.setup:
        return setup(args.new_key)
    if not KEY_FILE.is_file():
        print(f"no key in {KEY_FILE}: run  python download_log.py --setup  first")
        return 1
    key = KEY_FILE.read_text(encoding="utf-8").strip()
    today = dt.datetime.now(dt.timezone.utc).date()
    if args.people:
        since = str(today - dt.timedelta(days=args.days - 1))
        start = max(LOG_START, today - dt.timedelta(days=390))      # the log keeps 400 days
        days = [str(start + dt.timedelta(days=n)) for n in range((today - start).days + 1)]
        with ThreadPoolExecutor(6) as pool:
            fetched = list(pool.map(lambda day: fetch_day(day, key), days))
        people([e for day in fetched for e in day], since)
        return 0
    days = [args.day] if args.day else [str(today - dt.timedelta(days=n))
                                          for n in range(args.days - 1, -1, -1)]
    shown = 0
    for day in days:
        events = fetch_day(day, key)
        if args.file:
            events = [e for e in events if args.file.lower() in e.get("a", "").lower()]
        if not events and not args.day:
            continue                      # quiet days say nothing
        shown += 1
        if args.raw:
            for e in sorted(events, key=lambda e: e["t"]):
                print("\t".join(a(kind(e) if k == "k" else e.get(k, ""))
                                for k in ("t", "r", "a", "m", "k", "c", "o", "n", "f", "u")))
        else:
            summarise(day, events)
    if not shown:
        print(f"no downloads recorded in the last {len(days)} day(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
