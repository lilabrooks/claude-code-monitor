"""Freeze a local paired evaluation. No inference client is constructed."""
import argparse
import csv
import hashlib
import json
import os
import random
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from ccmonitor.classify import POLICY, SIZES, verdict_for_size
from ccmonitor.llm_classify import PROMPT_VERSION, SCHEMA, SYSTEM, select_items, user_message
from ccmonitor.parse import load

SEED = 2026120517
N = 48
ARMS = ("v4-haiku", "candidate-haiku", "candidate-sonnet")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def prepare(archive, exclusions, out):
    if PROMPT_VERSION != "v4":
        raise ValueError("Prepare the historical cohort using the v4 input builder.")
    seen = set(exclusions.read_text().splitlines())
    seen_sessions = {t.split("@")[0] for t in seen}
    rows = {r["id"]: r for r in json.loads((archive / "tasks.json").read_text())}
    keys = {r["task_id"]: r["key"] for r in
            map(json.loads, (archive / "classify-cache.jsonl").read_text().splitlines()) if r["v"] == "v4"}
    # Also remove verbatim copies of prior payloads from other sessions.
    used = {keys[t] for t in seen if t in keys}
    items, _ = select_items(load(), "v4|claude-cli|haiku|low|False")
    eligible = []
    for item in sorted(items, key=lambda i: i.task_id):
        t = item.task_id
        if (t not in rows or rows[t]["session"] in seen_sessions or item.key != keys.get(t)
                or item.key in used or rows[t]["route"] not in ("direct", "accept", "uncertain")):
            continue
        eligible.append(item)
        used.add(item.key)
    chosen = random.Random(SEED).sample(eligible, N)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for sub in ("inputs", "review", "sealed"):
        (out / sub).mkdir()
    inp = out / "inputs"
    (inp / "v4.txt").write_text(SYSTEM)
    (inp / "candidate.txt").write_bytes((HERE / "candidate.txt").read_bytes())
    save(inp / "schema.json", SCHEMA)
    gold_meta, blind, groups = {}, [], defaultdict(list)
    for i, item in enumerate(chosen, 1):
        row = rows[item.task_id]
        alias = f"B{i:02}"
        blind.append({"id": alias, **item.payload})
        groups[row["project"]].append((alias, item))
        verdicts = {c: {s: verdict_for_size(c, row["model"], row["effort"], s)[0]
                        for s in [*SIZES, "unknown"]} for c in POLICY}
        verdicts["unknown"] = dict.fromkeys([*SIZES, "unknown"], "unassessed (action unknown)")
        gold_meta[alias] = {"source": item.task_id, "key": item.key, "route": row["route"],
                            "policy": verdicts}
    save(out / "review" / "blind.json", blind)
    save(out / "sealed" / "metadata.json", gold_meta)
    batches = []
    for entries in groups.values():
        for start in range(0, len(entries), 25):
            group = entries[start:start + 25]
            name = f"batch-{len(batches)+1:02}.txt"
            (inp / name).write_text(user_message([it for _, it in group]))
            batches.append({"file": name, "ids": [alias for alias, _ in group]})
    files = [*inp.iterdir(), out / "review/blind.json", out / "sealed/metadata.json"]
    save(out / "manifest.json", {"seed": SEED, "eligible_unique": len(eligible), "tasks": N,
         "sessions": len({rows[i.task_id]["session"] for i in chosen}), "excluded_ids": len(seen),
         "excluded_sessions": len(seen_sessions), "exclusions_sha256": sha(exclusions.read_bytes()),
         "arms": ARMS, "batches": batches, "sha256": {
             str(p.relative_to(out)): sha(p.read_bytes()) for p in files}})
    with (out / "review/labels.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "class", "scope"])
        w.writerows((r["id"], "", "") for r in blind)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("archive", "exclusions", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    prepare(args.archive, args.exclusions, args.out)
