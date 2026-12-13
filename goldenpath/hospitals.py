"""Hospitals for the vehicle page: OpenStreetMap's list (cached) plus facts people verified (data/hospitals_verified.json).

Every fact says where it came from. OSM tags are "unverified"; only entries a person checked are "verified"; anything
else is "unknown". Nothing here is live: there is no public source of free beds, so the system does not show any.

Record what you checked (writes data/hospitals_verified.json with today's date):
  python -m goldenpath.hospitals find manipal
  python -m goldenpath.hospitals verify way-123 trauma yes --source "phone call to the ER desk" --by asha
  python -m goldenpath.hospitals verify way-123 pmjay no --source "hospitals.pmjay.gov.in search" --by asha
  python -m goldenpath.hospitals entrance way-123 12.95812 77.64021 --source "site visit" --by asha
  python -m goldenpath.hospitals phone way-123 "+91 80 1234 5678" --source "called it" --by asha
"""
import argparse
import json
import logging
import math
import os
import re
from datetime import date

log = logging.getLogger("goldenpath.hospitals")

FACILITIES = {
    "emergency": "24x7 emergency department",
    "trauma": "Trauma unit",
    "cardiac": "Cath lab (heart attacks)",
    "stroke": "Stroke-ready (CT and clot-busting drugs)",
    "burns": "Burns unit",
    "paediatric": "Children's emergency",
    "maternity": "Maternity emergency",
}
SCHEMES = {"pmjay": "Accepts PM-JAY (Ayushman Bharat)"}
OSM_CACHE = "data/hospitals_osm.json"
VERIFIED = "data/hospitals_verified.json"
# OSM specialities that mean exactly the facility. Looser ones (cardiology is not a cath lab) are listed, not mapped.
OSM_SPECIALITY = {"trauma": "trauma", "burns": "burns"}
DUPLICATE_M = 150  # same name this close: one hospital mapped twice (a node and a building)


def _hav(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(a))


def _str(v):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else str(v).strip() or None


def _record(oid, tags, lat, lon):
    t = {k: _str(v) for k, v in tags.items()}
    addr = t.get("addr:full") or ", ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street"), t.get("addr:suburb"),
                                                         t.get("addr:city"), t.get("addr:postcode")) if x) or None
    specs = sorted({s.strip().lower().replace("_", " ") for s in (t.get("healthcare:speciality") or "").split(";") if s.strip()})
    return {"id": oid, "name": t.get("name"), "lat": round(lat, 7), "lon": round(lon, 7), "address": addr,
            "phone": t.get("phone") or t.get("contact:phone"), "website": t.get("website") or t.get("contact:website"),
            "operator_type": t.get("operator:type"), "beds": t.get("beds"), "emergency": t.get("emergency"),
            "specialities": specs, "entrance": None}


def fetch_osm(bbox):
    """Named hospitals and emergency entrances inside bbox = (west, south, east, north), from OpenStreetMap."""
    import osmnx as ox
    f = ox.features_from_bbox(bbox, {"amenity": "hospital", "healthcare": "hospital", "emergency": "emergency_ward_entrance"})
    out, entrances = [], []
    for (element, osmid), row in f.iterrows():
        tags = {k: v for k, v in row.items() if k != "geometry"}
        p = row.geometry.representative_point()  # inside the building, unlike a centroid
        if _str(tags.get("emergency")) == "emergency_ward_entrance":
            entrances.append((p.y, p.x))
        elif _str(tags.get("name")) and "hospital" in (_str(tags.get("amenity")), _str(tags.get("healthcare"))):
            out.append(_record(f"{element}-{osmid}", tags, p.y, p.x))
    kept = []
    for h in sorted(out, key=lambda h: h["id"].startswith("node")):  # prefer the building over a bare node
        if not any(k["name"].lower() == h["name"].lower() and _hav(k["lat"], k["lon"], h["lat"], h["lon"]) < DUPLICATE_M for k in kept):
            kept.append(h)
    for lat, lon in entrances:  # OSM maps very few; attach each to the nearest hospital it plausibly belongs to
        h = min(kept, key=lambda h: _hav(lat, lon, h["lat"], h["lon"]), default=None)
        if h and _hav(lat, lon, h["lat"], h["lon"]) < 300:
            h["entrance"] = [round(lat, 7), round(lon, 7)]
    return kept


def load_osm(bbox, cache_path=OSM_CACHE, offline=False):
    """OSM hospitals, cached; [] when offline without a cache or when OSM is unreachable (retried next start)."""
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf8") as f:
            return json.load(f)
    if offline:
        return []
    try:
        hs = fetch_osm(bbox)
    except Exception as e:
        log.warning("no hospitals from OSM (%s: %s)", type(e).__name__, e)
        return []
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    with open(cache_path, "w", encoding="utf8") as f:
        json.dump(hs, f, ensure_ascii=False)
    return hs


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _check(entry, needs):
    """A verification entry is usable only with a source and a date: who checked, how, when."""
    return isinstance(entry, dict) and all(k in entry for k in needs) and isinstance(entry.get("source"), str) \
        and entry["source"].strip() and isinstance(entry.get("checked_on"), str) and _DATE.match(entry["checked_on"])


def load_verified(path=VERIFIED):
    """{hospital_id: {...}} from the people-maintained file, skipping (and logging) malformed entries."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf8") as f:
            raw = json.load(f).get("hospitals", {})
    except (OSError, ValueError, AttributeError) as e:
        log.error("ignoring %s: %s", path, e)
        return {}
    out = {}
    for hid, v in raw.items():
        if not isinstance(v, dict):
            continue
        clean = {}
        for k, fact in (v.get("facilities") or {}).items():
            if k in FACILITIES and _check(fact, ["available"]) and isinstance(fact["available"], bool):
                clean.setdefault("facilities", {})[k] = fact
            else:
                log.warning("%s: skipping facility %r (unknown name, or no available/source/checked_on)", hid, k)
        for k in SCHEMES:
            if k in v:
                if _check(v[k], ["available"]) and isinstance(v[k]["available"], bool):
                    clean[k] = v[k]
                else:
                    log.warning("%s: skipping %s (needs available, source, checked_on)", hid, k)
        e = v.get("entrance")
        if e is not None:
            if _check(e, ["lat", "lon"]) and all(isinstance(e[c], (int, float)) for c in ("lat", "lon")):
                clean["entrance"] = e
            else:
                log.warning("%s: skipping entrance (needs lat, lon, source, checked_on)", hid)
        p = v.get("phone")
        if p is not None:
            if _check(p, ["number"]) and isinstance(p["number"], str):
                clean["phone"] = p
            else:
                log.warning("%s: skipping phone (needs number, source, checked_on)", hid)
        out[hid] = clean
    return out


def _fact(value, status, source=None, checked_on=None, checked_by=None):
    return {"available": value, "status": status, "source": source, "checked_on": checked_on, "checked_by": checked_by}


def _verified(f, value_key="available"):
    return _fact(f[value_key], "verified", f["source"], f["checked_on"], f.get("checked_by"))


def merge(h, v):
    """One hospital as the API serves it: every fact with its status and source."""
    v = v or {}
    facilities = {}
    for k in FACILITIES:
        if k in v.get("facilities", {}):
            facilities[k] = _verified(v["facilities"][k])
        elif k == "emergency" and h["emergency"] in ("yes", "no"):
            facilities[k] = _fact(h["emergency"] == "yes", "unverified", f"OpenStreetMap tag emergency={h['emergency']}")
        elif k in OSM_SPECIALITY.values() and k in h["specialities"]:
            facilities[k] = _fact(True, "unverified", f"OpenStreetMap speciality: {k}")
        else:
            facilities[k] = _fact(None, "unknown")
    schemes = {k: _verified(v[k]) if k in v else _fact(None, "unknown") for k in SCHEMES}
    if "entrance" in v:
        e = v["entrance"]
        entrance = {"lat": e["lat"], "lon": e["lon"], "status": "verified", "source": e["source"],
                    "checked_on": e["checked_on"], "checked_by": e.get("checked_by")}
    elif h["entrance"]:
        entrance = {"lat": h["entrance"][0], "lon": h["entrance"][1], "status": "unverified",
                    "source": "OpenStreetMap emergency entrance", "checked_on": None, "checked_by": None}
    else:
        entrance = None
    if "phone" in v:
        p = v["phone"]
        phone = {"number": p["number"], "status": "verified", "source": p["source"], "checked_on": p["checked_on"]}
    elif h["phone"] and h["phone"].strip(' "\''):
        phone = {"number": h["phone"].strip(' "\''), "status": "unverified", "source": "OpenStreetMap", "checked_on": None}
    else:
        phone = None
    return {"id": h["id"], "name": h["name"], "lat": h["lat"], "lon": h["lon"], "address": h["address"],
            "website": h["website"], "operator_type": h["operator_type"], "beds_total": h["beds"],
            "osm_specialities": h["specialities"], "facilities": facilities, "schemes": schemes,
            "entrance": entrance, "phone": phone,
            "verified_count": sum(f["status"] == "verified" for f in [*facilities.values(), *schemes.values()])}


# --- CLI: record what a person checked -----------------------------------------------------------------------

def _write(hid, key, entry, path):
    data = {"_readme": "Facts people checked about hospitals. Edit with python -m goldenpath.hospitals (see its docstring). "
                       "Every entry needs a source and checked_on (YYYY-MM-DD).", "hospitals": {}}
    if os.path.exists(path):
        with open(path, encoding="utf8") as f:
            data = json.load(f)
    h = data.setdefault("hospitals", {}).setdefault(hid, {})
    if key in FACILITIES:
        h.setdefault("facilities", {})[key] = entry
    else:
        h[key] = entry
    with open(path, "w", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m goldenpath.hospitals", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find", help="search the OSM list by name")
    f.add_argument("text")
    for name, extra in (("verify", ["what", "answer"]), ("entrance", ["lat", "lon"]), ("phone", ["number"])):
        s = sub.add_parser(name)
        s.add_argument("hospital_id")
        for a in extra:
            s.add_argument(a)
        s.add_argument("--source", required=True, help="how it was checked, e.g. 'phone call to the ER desk'")
        s.add_argument("--by", default=None, help="who checked")
    p.add_argument("--osm-cache", default=OSM_CACHE)
    p.add_argument("--file", default=VERIFIED)
    a = p.parse_args(argv)
    hs = json.load(open(a.osm_cache, encoding="utf8")) if os.path.exists(a.osm_cache) else []
    if a.cmd == "find":
        for h in hs:
            if a.text.lower() in h["name"].lower():
                print(f"{h['id']:24s} {h['name']}  ({h['address'] or 'no address'})")
        return 0
    if hs and a.hospital_id not in {h["id"] for h in hs}:
        p.error(f"unknown hospital id {a.hospital_id!r}: use find")
    entry = {"source": a.source, "checked_on": date.today().isoformat(), **({"checked_by": a.by} if a.by else {})}
    if a.cmd == "verify":
        if a.what not in FACILITIES and a.what not in SCHEMES:
            p.error(f"what must be one of {', '.join([*FACILITIES, *SCHEMES])}")
        if a.answer not in ("yes", "no"):
            p.error("answer must be yes or no")
        _write(a.hospital_id, a.what, {"available": a.answer == "yes", **entry}, a.file)
    elif a.cmd == "entrance":
        lat, lon = float(a.lat), float(a.lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            p.error("lat/lon out of range")
        _write(a.hospital_id, "entrance", {"lat": lat, "lon": lon, **entry}, a.file)
    else:
        _write(a.hospital_id, "phone", {"number": a.number, **entry}, a.file)
    print(f"recorded {a.cmd} for {a.hospital_id} in {a.file}; restart not needed (the service re-reads it)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
