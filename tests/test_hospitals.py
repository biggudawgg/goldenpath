"""Hospital facts: OSM is unverified, people-checked entries are verified, everything else unknown."""
import json

from goldenpath import hospitals as H


def osm(hid="way-1", **kw):
    h = {"id": hid, "name": "City Hospital", "lat": 12.97, "lon": 77.59, "address": None, "phone": "080 1",
         "website": None, "operator_type": None, "beds": None, "emergency": None, "specialities": [], "entrance": None}
    return {**h, **kw}


def test_merge_statuses():
    m = H.merge(osm(emergency="yes", specialities=["cardiology", "trauma"]), None)
    f = m["facilities"]
    assert f["emergency"] == {"available": True, "status": "unverified", "source": "OpenStreetMap tag emergency=yes",
                              "checked_on": None, "checked_by": None}
    assert f["trauma"]["status"] == "unverified" and f["trauma"]["available"] is True
    assert f["cardiac"]["status"] == "unknown"  # cardiology is not a cath lab: never mapped
    assert m["osm_specialities"] == ["cardiology", "trauma"]
    assert m["schemes"]["pmjay"]["status"] == "unknown" and m["verified_count"] == 0
    assert m["phone"]["status"] == "unverified" and m["entrance"] is None


def test_verified_overrides_osm():
    v = {"facilities": {"emergency": {"available": False, "source": "called", "checked_on": "2026-12-01", "checked_by": "a"}},
         "pmjay": {"available": True, "source": "pmjay site", "checked_on": "2026-12-02"},
         "entrance": {"lat": 12.971, "lon": 77.591, "source": "visit", "checked_on": "2026-12-03"}}
    m = H.merge(osm(emergency="yes"), v)
    assert m["facilities"]["emergency"]["available"] is False and m["facilities"]["emergency"]["status"] == "verified"
    assert m["schemes"]["pmjay"]["status"] == "verified" and m["verified_count"] == 2
    assert m["entrance"]["status"] == "verified" and m["entrance"]["lat"] == 12.971


def test_load_verified_skips_malformed(tmp_path):
    p = tmp_path / "v.json"
    p.write_text(json.dumps({"hospitals": {"way-1": {
        "facilities": {"trauma": {"available": True, "source": "called", "checked_on": "2026-12-01"},
                       "burns": {"available": True, "checked_on": "2026-12-01"},  # no source
                       "helipad": {"available": True, "source": "x", "checked_on": "2026-12-01"},  # unknown facility
                       "stroke": {"available": "yes", "source": "x", "checked_on": "2026-12-01"}},  # not a bool
        "pmjay": {"available": True, "source": "x", "checked_on": "yesterday"},  # bad date
        "entrance": {"lat": "12.9", "lon": 77.5, "source": "x", "checked_on": "2026-12-01"}}}}))  # lat not a number
    v = H.load_verified(str(p))
    assert list(v["way-1"]["facilities"]) == ["trauma"] and "pmjay" not in v["way-1"] and "entrance" not in v["way-1"]
    p.write_text("{not json")
    assert H.load_verified(str(p)) == {}


def test_cli_records_and_finds(tmp_path, capsys):
    cache, f = tmp_path / "osm.json", tmp_path / "v.json"
    cache.write_text(json.dumps([osm()]))
    args = ["--osm-cache", str(cache), "--file", str(f)]
    assert H.main([*args, "find", "city"]) == 0 and "way-1" in capsys.readouterr().out
    H.main([*args, "verify", "way-1", "trauma", "yes", "--source", "phone call", "--by", "asha"])
    H.main([*args, "entrance", "way-1", "12.9701", "77.5902", "--source", "site visit"])
    v = H.load_verified(str(f))["way-1"]
    assert v["facilities"]["trauma"]["available"] is True and v["facilities"]["trauma"]["checked_by"] == "asha"
    assert v["entrance"]["lat"] == 12.9701
    try:
        H.main([*args, "verify", "way-404", "trauma", "yes", "--source", "x"])
        raise AssertionError("unknown id accepted")
    except SystemExit:
        pass
