"""Deterministic annotation manifests, stratified samples and delivery diffs."""
from hashlib import sha256
import json


def canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def fingerprint(payload):
    return sha256(canonical(payload)).hexdigest()


def build_manifest(release, tasks, events, per_annotator, seed):
    rows = [{**row, "events": events[row["id"]]} for row in tasks]
    strata = []
    for owner in ("annotator_a", "annotator_b"):
        candidates = [row for row in rows if row["annotator"] == owner]
        ranked = sorted(candidates, key=lambda row: (fingerprint([seed, row["id"], row["version"]]), row["id"]))
        chosen = [row["id"] for row in ranked[:per_annotator]]
        strata.append({"annotator": owner, "available": len(candidates),
                       "selected": chosen, "shortage": per_annotator - len(chosen)})
    return {"format": 1, "release": release, "seed": seed, "per_annotator": per_annotator,
            "item_count": len(rows), "tasks": rows, "review_sample": strata}


def compare_manifests(base, current):
    previous = {row["id"]: row for row in base["tasks"]}
    updated = {row["id"]: row for row in current["tasks"]}
    return {"base": base["release"], "current": current["release"],
            "added": sorted(updated.keys() - previous.keys()),
            "removed": sorted(previous.keys() - updated.keys()),
            "changed": sorted(key for key in previous.keys() & updated.keys() if previous[key] != updated[key])}


def verify_manifest(envelope):
    manifest = envelope["manifest"]
    digest = envelope["sha256"]
    return isinstance(digest, str) and manifest.get("format") == 1 and fingerprint(manifest) == digest
