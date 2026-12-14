"""Official EuroVelo GPX tracks (EuroVelo.com, ODbL): watch them for changes and build bundles from them.

    python tools/gpx_routes.py --check [ev9 ...]   weekly: download the official GPX of every routes.yml entry
                                                   with source: gpx, compare it with the line in the app and with
                                                   last week's download; writes closures/gpx-status.json and
                                                   closures/gpx-check.md (nothing in the app changes)
    python tools/build_routes.py                   builds every source: gpx entry set to status: build from its
                                                   official GPX (build_gpx below); the weekly review sets that
                                                   after reading gpx-check.md

The GPX download link is on the route page (https://en.eurovelo.com/evN → /route/get-gpx/<id>); the id is stored
in routes.yml as gpx_id once found.
"""
import hashlib
import json
import math
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import requests
import yaml
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).parent))
from routes_geo import decode, hav  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
UA = {"User-Agent": "EuroVeloNav-by-NEXIS-Rail/1.0 (weekly GPX check; d.petr@nexisrail.cz)"}
SITE = "https://en.eurovelo.com"
OFF_M = 200          # a stretch counts as different when it is this far from the other line
STEP_M = 250         # sampling step for the comparison
GPX_GAP_M = 300000   # official tracks are joined across ferries up to this far (Dublin–Holyhead, Harwich–Hoek)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def gpx_id(entry):
    if entry.get("gpx_id"):
        return entry["gpx_id"]
    html = requests.get(f"{SITE}/ev{entry['num']}", headers=UA, timeout=60).text
    m = re.search(r'/route/get-gpx/(\d+)"', html)
    if not m:
        raise RuntimeError(f"no GPX link on {SITE}/ev{entry['num']}")
    entry["gpx_id"] = int(m.group(1))
    return entry["gpx_id"]


def download(entry):
    url = f"{SITE}/route/get-gpx/{gpx_id(entry)}"
    for attempt in range(4):
        try:
            r = requests.get(url, headers=UA, timeout=180)
            if r.status_code == 200 and b"<gpx" in r.content[:2000]:
                return url, r.content
            log(f"  {url}: HTTP {r.status_code}")
        except Exception as e:  # noqa: BLE001
            log(f"  {url}: {type(e).__name__}")
        time.sleep(20 * (attempt + 1))
    raise RuntimeError(f"download failed: {url}")


def parse(raw):
    """[(name, desc, [(lon, lat)…])] per track segment."""
    ns = {"g": "http://www.topografix.com/GPX/1/1"}
    root = ET.fromstring(raw)
    out = []
    for trk in root.findall("g:trk", ns):
        name = (trk.findtext("g:name", "", ns) or "").strip()
        desc = (trk.findtext("g:desc", "", ns) or "").strip()
        for seg in trk.findall("g:trkseg", ns):
            pts = [(float(p.get("lon")), float(p.get("lat"))) for p in seg.findall("g:trkpt", ns)]
            if len(pts) >= 2:
                out.append((name, desc, pts))
    return out


def fingerprint(tracks):
    h = hashlib.sha256()
    for name, desc, pts in tracks:
        h.update(f"{name}|{desc}|".encode())
        h.update(",".join(f"{x:.5f} {y:.5f}" for x, y in pts).encode())
    return h.hexdigest()[:16]


def xyz(pts):
    a = np.radians(np.asarray(pts, dtype=float))
    lon, lat = a[:, 0], a[:, 1]
    return np.c_[np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)] * 6371008.8


def densify(pts, step=STEP_M):
    out = [pts[0]]
    for p, q in zip(pts, pts[1:]):
        d = hav(p, q)
        n = int(d // step)
        for k in range(1, n + 1):
            t = k * step / d
            out.append((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))
        out.append(q)
    return out


def off_stretches(a_pts, b_tree, skip_straight_m=None):
    """Parts of line a farther than OFF_M from line b: [(km, start [lon, lat], end [lon, lat])].
    With skip_straight_m, straight pieces longer than that (ferries, known gaps drawn as a straight line) don't count."""
    s, skip = [a_pts[0]], [False]
    for p, q in zip(a_pts, a_pts[1:]):
        seg = densify([p, q])[1:]
        long_ = skip_straight_m is not None and hav(p, q) > skip_straight_m
        s += seg; skip += [long_] * len(seg)
    d, _ = b_tree.query(xyz(s))
    far = (d > OFF_M) & ~np.array(skip)
    runs, i = [], 0
    while i < len(s):
        if far[i]:
            j = i
            while j + 1 < len(s) and far[j + 1]:
                j += 1
            km = sum(hav(s[k], s[k + 1]) for k in range(i, j)) / 1000
            if km >= 0.3:
                runs.append((round(km, 1), [round(s[i][0], 5), round(s[i][1], 5)], [round(s[j][0], 5), round(s[j][1], 5)]))
            i = j + 1
        else:
            i += 1
    return runs


def track_key(name, desc, pts):
    return hashlib.sha256((f"{name}|{desc}|" + ",".join(f"{x:.5f} {y:.5f}" for x, y in pts)).encode()).hexdigest()[:12]


def track_km(pts):
    return sum(hav(p, q) for p, q in zip(pts, pts[1:])) / 1000


def compare(entry, tracks):
    """All official tracks (variants included) against the app line, both ways; ferries and other straight gaps
    in the app line don't count."""
    bundle = json.loads((ROOT / "data" / f"{entry['id']}.json").read_text())
    app = decode(bundle["line"])
    app_tree = cKDTree(xyz(densify(app, 50)))
    off_new, gpx_all = [], []
    for _, _, pts in tracks:
        off_new += off_stretches(pts, app_tree)
        gpx_all += densify(pts, 50)
    off_old = off_stretches(app, cKDTree(xyz(gpx_all)), skip_straight_m=5000)
    return {"app_km": round(bundle["length_m"] / 1000), "gpx_km": round(sum(track_km(p) for _, _, p in tracks)),
            "app_generated": bundle.get("generated"),
            "official_not_in_app_km": round(sum(r[0] for r in off_new), 1), "app_not_official_km": round(sum(r[0] for r in off_old), 1),
            "official_not_in_app": sorted(off_new, reverse=True)[:12], "app_not_official": sorted(off_old, reverse=True)[:12]}


def track_changes(prev, tracks):
    """Tracks added, removed or redrawn since the last check (by name; a redrawn track keeps its name)."""
    now = {}
    for name, desc, pts in tracks:
        now.setdefault(name, []).append({"key": track_key(name, desc, pts), "km": round(track_km(pts), 1), "desc": desc,
                                         "a": [round(pts[0][0], 5), round(pts[0][1], 5)], "b": [round(pts[-1][0], 5), round(pts[-1][1], 5)]})
    out = []
    if prev is None:
        return now, out
    for name, segs in now.items():
        old = prev.get(name)
        if old is None:
            out.append({"what": "added", "name": name, "km": sum(x["km"] for x in segs), "a": segs[0]["a"]})
        elif sorted(x["key"] for x in old) != sorted(x["key"] for x in segs):
            out.append({"what": "changed", "name": name, "km": sum(x["km"] for x in segs), "was_km": sum(x["km"] for x in old),
                        "status": segs[0]["desc"], "was_status": old[0].get("desc"), "a": segs[0]["a"]})
    for name, segs in prev.items():
        if name not in now:
            out.append({"what": "removed", "name": name, "km": sum(x["km"] for x in segs), "a": segs[0]["a"]})
    return now, out


def check(only=()):
    cfg_path = ROOT / "routes.yml"
    doc = yaml.safe_load(cfg_path.read_text())
    st_path = ROOT / "closures" / "gpx-status.json"
    status = json.loads(st_path.read_text()) if st_path.exists() else {}
    today = time.strftime("%Y-%m-%d")
    lines = [f"# Official EuroVelo GPX vs the app — {today}", "",
             f"Each week the official GPX of every source: gpx route is downloaded and its tracks compared with the previous week. "
             "A rebuild is suggested when tracks were added, removed or redrawn (pending until the route is rebuilt). "
             f"The comparison with the app line (more than {OFF_M} m apart, sampled every {STEP_M} m; ferries don't count) is for information.", ""]
    for e in doc["routes"]:
        if e.get("source") != "gpx" or (only and e["id"] not in only):
            continue
        log(f"{e['id']}: downloading the official GPX")
        try:
            url, raw = download(e)
            tracks = parse(raw)
            fp = fingerprint(tracks)
            cmp_ = compare(e, tracks)
        except Exception as ex:  # noqa: BLE001
            log(f"  failed: {ex}")
            lines += [f"## {e['id']}: check failed", f"{ex}", ""]
            continue
        prev = status.get(e["id"], {})
        tracks_now, changes = track_changes(prev.get("track_index"), tracks)
        changed = bool(prev.get("sha")) and prev["sha"] != fp
        pending = prev.get("pending_changes", []) if prev.get("sha") == fp else prev.get("pending_changes", []) + changes
        suggest = bool(pending) and sum(c["km"] if c["what"] != "changed" else abs(c["km"] - c["was_km"]) + 1 for c in pending) >= 1
        status[e["id"]] = {"url": url, "sha": fp, "checked": today,
                           "sha_since": prev.get("sha_since") if prev.get("sha") == fp else today,
                           "baseline": prev.get("baseline") or today,
                           "changed_since_last_check": changed, "pending_changes": pending, "rebuild_suggested": suggest,
                           "tracks": len(tracks), **cmp_, "track_index": tracks_now}
        log(f"  {len(tracks)} tracks, {cmp_['gpx_km']} km official / {cmp_['app_km']} km app, "
            f"{cmp_['official_not_in_app_km']} km new, {cmp_['app_not_official_km']} km gone, file changed: {changed}")
        lines.append(f"## {e['id']}: {'OFFICIAL GPX CHANGED – review, rebuild suggested' if suggest else 'no change in the official GPX'}")
        lines.append(f"- official {cmp_['gpx_km']} km in {len(tracks)} tracks (variants included), app {cmp_['app_km']} km (built {cmp_['app_generated']}); "
                     f"file {'CHANGED since the last check' if changed else 'unchanged since ' + str(status[e['id']]['sha_since'])} (watched since {status[e['id']]['baseline']})")
        for c in pending:
            extra = f", was {c['was_km']} km" if c["what"] == "changed" else ""
            st = f", {c.get('was_status')} → {c.get('status')}" if c.get("status") and c.get("status") != c.get("was_status") else ""
            lines.append(f"  - track {c['what']}: {c['name']} ({c['km']} km{extra}{st}) near {c['a'][1]},{c['a'][0]}")
        lines.append(f"- for information (variants make the first number big): official track not in the app {cmp_['official_not_in_app_km']} km; "
                     f"app line away from every official track {cmp_['app_not_official_km']} km")
        for title, key in (("official, not in the app", "official_not_in_app"), ("app line, not official", "app_not_official")):
            for km, a, b in cmp_[key][:6]:
                lines.append(f"  - {title}: {km} km from {a[1]},{a[0]} to {b[1]},{b[0]}")
        lines.append("")
        time.sleep(3)
    st_path.write_text(json.dumps(status, ensure_ascii=False, indent=1) + "\n")
    (ROOT / "closures" / "gpx-check.md").write_text("\n".join(lines) + "\n")
    cfg_path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=200))  # keeps found gpx_id


def build_gpx(entry):
    """A bundle from the official GPX, oriented like the current bundle (same start), stages = GPX tracks."""
    from build_routes import build_from
    url, raw = download(entry)
    tracks = parse(raw)
    log(f"  {len(tracks)} GPX tracks")
    rels, ways = {}, {}
    for i, (name, desc, pts) in enumerate(tracks):
        rels[i] = {"name": re.sub(r"^\d+\s*:\s*", "", name) or entry["name"], "state": desc}
        ways[i] = {"geom": pts, "rels": {i}}
    start = end = None
    old = ROOT / "data" / f"{entry['id']}.json"
    if old.exists():
        line = decode(json.loads(old.read_text())["line"])
        start, end = tuple(line[0]), tuple(line[-1])
    day = time.strftime("%Y-%m-%d")
    b = build_from(entry, rels, ways, start, end,
                   f"Contains information from EuroVelo GPX tracks downloaded from www.eurovelo.com on {day}, "
                   f"which is made available here under the Open Database License (ODbL).",
                   {"source": "gpx", "gpx": url}, gap_m=GPX_GAP_M,
                   # gpx_order: true (routes.yml) = follow the GPX tracks in file order (loop routes such as EV10)
                   ordered=[(i, ways[i]["geom"]) for i in range(len(tracks))] if entry.get("gpx_order") else None)
    st = json.loads((ROOT / "closures" / "gpx-status.json").read_text()) if (ROOT / "closures" / "gpx-status.json").exists() else {}
    if entry["id"] in st:
        st[entry["id"]].update({"sha": fingerprint(tracks), "rebuilt": day, "rebuild_suggested": False, "changed_since_last_check": False,
                                "pending_changes": []})
        (ROOT / "closures" / "gpx-status.json").write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n")
    return b


if __name__ == "__main__":
    if "--check" in sys.argv:
        check([a for a in sys.argv[1:] if not a.startswith("--")])
    else:
        print(__doc__)
