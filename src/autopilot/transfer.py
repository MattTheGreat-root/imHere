"""Explicit transfer of reviewed course mappings. Local account state stays local."""
import json

from .adapters import validate_mapping


def export_mappings(store, path):
    payload = {"version": 1, "mappings": {
        key: validate_mapping(value) for key, value in store.saved_mappings().items()
    }}
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def import_mappings(store, path):
    with path.open(encoding="utf-8") as stream:
        content = stream.read(512_001)
    if len(content) > 512_000:
        raise ValueError("Transfer file exceeds the supported size")
    payload = json.loads(content)
    if not isinstance(payload, dict) or set(payload) != {"version", "mappings"} or payload["version"] != 1:
        raise ValueError("Invalid AUTopilot transfer file")
    if not isinstance(payload["mappings"], dict):
        raise ValueError("Invalid course mappings")
    mappings = {}
    for key, value in payload["mappings"].items():
        if not isinstance(key, str) or not 0 < len(key) <= 80:
            raise ValueError("Invalid course key")
        mappings[key] = validate_mapping(value)
    store.save_mappings(mappings)
    return len(mappings)
