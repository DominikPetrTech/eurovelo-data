"""Places to stay and towns along every route, fetched once on GitHub instead of by every phone.

The app used to ask the public Overpass servers for each night of a trip. Those servers are often busy
(429/504 without CORS headers, so the browser only sees "failed to fetch") or broken (a mirror answering
200 with an HTML error page), and the search failed. This tool asks Overpass from the GitHub runner, with
patience, and writes stays/<route>.json; the app reads that file and only falls back to Overpass for the
parts of a trip that are off the routes (approach and exit).

    python tools/build_stays.py [ev9 ...] [--max-min 60] [--refresh-days 30]

Each route is fetched in pieces of about 80 km of line with an "around" filter along the line itself
(STAY_M on both sides). Progress is kept in stays/state.json, so a run that hits the time budget
continues next time. Files are refreshed after --refresh-days.

stays/<route>.json:
  {"route": id, "built": date, "stay_m": 7000, "place_m": 5000,
   "places": [[name, name_cs, name_en, kind, lon, lat], ...],      kind: city|town|village
   "stays":  [[osm id, lon, lat, {tags}], ...]}                      only the tags the app uses
"""
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import requests
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).parent))
from routes_geo import decode, hav  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "stays"
UA = {"User-Agent": "EuroVeloNav-by-NEXIS-Rail/1.0 (stays along EuroVelo routes, weekly; d.petr@nexisrail.cz)"}
SERVERS = ["https://overpass.kumi.systems/api/interpreter", "https://overpass.openstreetmap.fr/api/interpreter",
           "https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
KINDS = "hotel|guest_house|hostel|camp_site|motel|apartment|alpine_hut|chalet|wilderness_hut"
STAY_M, PLACE_M = 7000, 5000
PIECE_M = 80000
KEEP = ("name", "name:cs", "name:en", "int_name", "tourism", "website", "contact:website", "phone", "contact:phone",
        "bicycle", "cyclists", "bicycle:parking", "opening_hours", "seasonal", "disused", "disused:tourism",
        "addr:city", "stars", "description")


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def overpass(q):
    last = None
    for attempt in range(12):
        url = SERVERS[attempt % len(SERVERS)]
        try:
            r = requests.post(url, data={"data": q}, headers=UA, timeout=240)
            if r.status_code == 200 and r.text.lstrip().startswith("{"):
                j = r.json()
                if "remark" in j and "error" in j["remark"].lower():
                    last = f"{url} remark {j['remark'][:80]}"
                else:
                    return j
            else:
                last = f"{url} {r.status_code} {r.text[:80]!r}"
        except Exception as e:  # noqa: BLE001
            last = f"{url} {type(e).__name__}"
        log(f"  overpass: {last}")
        time.sleep(min(120, 15 * (attempt + 1)))
    raise RuntimeError(f"overpass failed: {last}")


def pieces(line):
    """The line cut into ~PIECE_M pieces, each simplified to points ~1 km apart (enough for a 5–7 km buffer)."""
    out, cur, acc, last = [], [line[0]], 0.0, line[0]
    for p in line[1:]:
        d = hav(last, p)
        acc += d
        if hav(cur[-1], p) >= 1000:
            cur.append(p)
        last = p
        if acc >= PIECE_M:
            if cur[-1] != p:
                cur.append(p)
            out.append(cur)
            cur, acc = [p], 0.0
    if cur[-1] != line[-1]:
        cur.append(line[-1])
    if len(cur) > 1:
        out.append(cur)
    return out


def xyz(pts):
    a = np.radians(np.asarray(pts, dtype=float))
    return np.c_[np.cos(a[:, 1]) * np.cos(a[:, 0]), np.cos(a[:, 1]) * np.sin(a[:, 0]), np.sin(a[:, 1])] * 6371008.8


def densify(line, step=500):
    out = [line[0]]
    for p, q in zip(line, line[1:]):
        n = int(hav(p, q) // step)
        for k in range(1, n + 1):
            t = k / (n + 1)
            out.append((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))
        out.append(q)
    return out


def fetch_route(rid, deadline):
    bundle = json.loads((ROOT / "data" / f"{rid}.json").read_text())
    line = [tuple(p) for p in decode(bundle["line"])]
    ps = pieces(line)
    state_f = OUT / "state.json"
    state = json.loads(state_f.read_text()) if state_f.exists() else {}
    st = state.get(rid) or {}
    if st.get("line") != bundle.get("generated") or st.get("pieces") != len(ps):
        st = {"line": bundle.get("generated"), "pieces": len(ps), "done": 0, "places": {}, "stays": {}}
    log(f"{rid}: {len(ps)} pieces, starting at {st['done']}")
    for i in range(st["done"], len(ps)):
        if time.time() > deadline:
            log(f"{rid}: time budget used, continuing next run at piece {i}")
            state[rid] = st
            state_f.write_text(json.dumps(state, ensure_ascii=False))
            return False
        poly = ",".join(f"{lat:.5f},{lon:.5f}" for lon, lat in ps[i])
        q = (f'[out:json][timeout:200];(node(around:{PLACE_M},{poly})[place~"^(city|town|village)$"][name];'
             f'nwr(around:{STAY_M},{poly})[tourism~"^({KINDS})$"][name];);out center tags;')
        j = overpass(q)
        for e in j["elements"]:
            tg = e.get("tags", {})
            ll = [e["lon"], e["lat"]] if e["type"] == "node" else [e["center"]["lon"], e["center"]["lat"]]
            key = f"{e['type'][0]}{e['id']}"
            if tg.get("place"):
                st["places"][key] = [tg.get("name"), tg.get("name:cs"), tg.get("name:en") or tg.get("int_name"), tg["place"],
                                     round(ll[0], 5), round(ll[1], 5)]
            else:
                st["stays"][key] = [key, round(ll[0], 5), round(ll[1], 5), {k: tg[k] for k in KEEP if k in tg}]
        st["done"] = i + 1
        state[rid] = st
        state_f.write_text(json.dumps(state, ensure_ascii=False))
        log(f"  piece {i + 1}/{len(ps)}: {len(j['elements'])} elements")
        time.sleep(2)
    # keep only what is really near the line (around with a polyline of 1 km steps is a little generous)
    tree = cKDTree(xyz(densify(line)))
    near = lambda pts, m: (tree.query(xyz(pts))[0] <= m) if pts else []  # noqa: E731
    places = list(st["places"].values())
    stays = list(st["stays"].values())
    pk = near([(p[4], p[5]) for p in places], PLACE_M + 500)
    sk = near([(s[1], s[2]) for s in stays], STAY_M + 500)
    doc = {"route": rid, "built": time.strftime("%Y-%m-%d"), "line": bundle.get("generated"), "stay_m": STAY_M, "place_m": PLACE_M,
           "places": [p for p, k in zip(places, pk) if k], "stays": [s for s, k in zip(stays, sk) if k],
           "attribution": "© OpenStreetMap contributors, ODbL"}
    (OUT / f"{rid}.json").write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
    state.pop(rid, None)
    state_f.write_text(json.dumps(state, ensure_ascii=False))
    log(f"{rid}: {len(doc['places'])} places, {len(doc['stays'])} places to stay")
    return True


def main():
    args = sys.argv[1:]
    max_min = float(args[args.index("--max-min") + 1]) if "--max-min" in args else 60
    refresh = float(args[args.index("--refresh-days") + 1]) if "--refresh-days" in args else 30
    only = [a for a in args if not a.startswith("--") and not a.replace(".", "").isdigit()]
    deadline = time.time() + max_min * 60
    OUT.mkdir(exist_ok=True)
    routes = json.loads((ROOT / "data" / "routes.json").read_text())["routes"]
    state_f = OUT / "state.json"
    pending = set(json.loads(state_f.read_text())) if state_f.exists() else set()
    todo = []
    for r in routes:
        rid = r["id"]
        if only and rid not in only:
            continue
        f = OUT / f"{rid}.json"
        bundle_gen = json.loads((ROOT / "data" / r["file"]).read_text()).get("generated")
        if rid in pending:
            todo.insert(0, rid)                      # finish what a previous run started
        elif not f.exists():
            todo.append(rid)
        else:
            d = json.loads(f.read_text())
            age = (time.time() - time.mktime(time.strptime(d["built"], "%Y-%m-%d"))) / 86400
            if age > refresh or d.get("line") != bundle_gen or only:
                todo.append(rid)
    log(f"to do: {todo}")
    for rid in todo:
        if time.time() > deadline:
            break
        try:
            fetch_route(rid, deadline)
        except Exception as e:  # noqa: BLE001 - one route failing must not stop the others
            log(f"{rid}: failed: {e}")


if __name__ == "__main__":
    main()
