"""
Model governance (design section 17): every model has a model card, and every result names the model, the data and
the code it came from.

    ml/models/<model>/<version>/model-card.json     purpose, data, features, settings, evaluation, known limits

Models are retrained from the dataset on every run (seconds at this size), so the card describes what produced
each insight. A stored model file is loaded only after its SHA-256 matches the card's: a pickle can run code.
"""

import hashlib
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from ml import store

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "ml/models/"


def code_commit():
    """The commit of the code that ran: Jenkins' GIT_COMMIT, else git's HEAD, else ""."""
    if os.environ.get("GIT_COMMIT"):
        return os.environ["GIT_COMMIT"]
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def card(model, purpose, dataset, builds, features, evaluation=None, limits=None):
    """A model card. model: the module's MODEL dict (name, version, settings)."""
    return {"name": model["name"], "version": model["version"], "purpose": purpose,
            "data": {"job": dataset.job, "snapshot": dataset.hash, "builds": builds},
            "features": features, "settings": model.get("settings", {}), "evaluation": evaluation or {},
            "limits": limits or [], "code_commit": code_commit(),
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}


def card_key(name, version):
    return f"{PREFIX}{name}/{version}/model-card.json"


def save_card(s3, bucket, model_card):
    return store.put_json(s3, bucket, card_key(model_card["name"], model_card["version"]), model_card)


def verified(data, expected_sha256):
    """data, if its SHA-256 is the expected one; otherwise refuse to load it."""
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected_sha256:
        raise store.StoreError(f"model file SHA-256 {actual} does not match its card ({expected_sha256}): not loaded")
    return data


def lineage(dataset, target, models):
    """Where an insight came from: the dataset snapshot, the build's evidence, the models and the code."""
    source = next((r for r in dataset.records if r["telemetry"] is target), None)
    return {"dataset": {"job": dataset.job, "snapshot": dataset.hash, "builds": len(dataset.records)},
            "evidence": {"source": source["source"], "zip_sha256": source["zip_sha256"]} if source else None,
            "output_xml_sha256": target["source"]["sha256"],
            "models": [{"name": m["name"], "version": m["version"]} for m in models],
            "code_commit": code_commit()}
