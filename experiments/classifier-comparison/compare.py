"""Verify the frozen packet, score local receipts, or summarize archival v4 answers."""
import argparse
import csv
import hashlib
import json
import math
from collections import Counter
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text())


def one_per_id(rows, expected):
    result = {r["id"]: r for r in rows}
    if len(result) != len(rows) or set(result) != set(expected):
        raise ValueError("Missing, duplicate, or unexpected task ID")
    return result


def packet(root):
    m = read(root / "manifest.json")
    for name, expected in m["sha256"].items():
        if digest((root / name).read_bytes()) != expected:
            raise ValueError(f"Frozen file changed: {name}")
    labels_path = root / "review/labels.csv"
    if digest(labels_path.read_bytes()) != (root / "sealed/labels.sha256").read_text().strip():
        raise ValueError("Frozen labels changed")
    meta = read(root / "sealed/metadata.json")
    ids = [i for b in m["batches"] for i in b["ids"]]
    with labels_path.open(newline="") as f:
        labels = one_per_id(list(csv.DictReader(f)), meta)
    if len(ids) != m["tasks"] or len(meta) != len(ids) or set(meta) != set(ids):
        raise ValueError("Batch coverage mismatch")
    for i, r in labels.items():
        meta[i]["policy"][r["class"]][r["scope"]]
    return m, meta, labels


def spec(root, m, arm, batch, model):
    system = "v4.txt" if arm == "v4-haiku" else "candidate.txt"
    body = {"model": model, "system": (root / "inputs" / system).read_text(),
            "messages": [{"role": "user", "content": (root / "inputs" / batch["file"]).read_text()}],
            "max_tokens": 16000, "output_config": {"effort": "low", "format": {
                "type": "json_schema", "schema": read(root / "inputs/schema.json")}}}
    return body, digest(json.dumps(body, sort_keys=True, ensure_ascii=False).encode())


def check_current_inputs(root, meta):
    # Build only local task plans. Compare text directly so cache-key version changes
    # cannot masquerade as changed classifier evidence.
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from ccmonitor.classify import plan_tasks, task_id
    from ccmonitor.llm_classify import SEND_ROUTES, payload_for
    from ccmonitor.parse import load

    plans = {task_id(p.task): p for p in plan_tasks(load())[0]}
    changes = {}
    for entry in read(root / "review/blind.json"):
        i = entry["id"]
        pl = plans.get(meta[i]["source"])
        if pl is None or not pl.eligible or pl.route.kind not in SEND_ROUTES:
            changes[i] = "missing, ineligible or now inherited"
            continue
        expected = {k:v for k,v in entry.items() if k != "id"}
        if pl.route.kind != meta[i]["route"] or payload_for(pl) != expected:
            changes[i] = "route or excerpt changed"
    return changes


def score(labels, meta, answers):
    counts, bits = Counter(), {}
    for i, ref in labels.items():
        answer = answers.get(i)
        policy = meta[i]["policy"]
        reference = policy[ref["class"]][ref["scope"]]
        result = None
        flag = False
        counts["tasks"] += 1
        if answer is not None:
            c, s, confidence = answer["class"], answer["scope"], answer["confidence"]
            if (c not in policy or s not in policy[c] or type(confidence) not in (int,float)
                    or not math.isfinite(confidence) or not 0 <= confidence <= 1):
                raise ValueError(f"Invalid prediction for {i}")
            result = policy[c][s]
            flag = confidence >= .5 and result == "over-provisioned"
            counts["answered"] += 1
            counts["class_match"] += c == ref["class"]
            counts["scope_match"] += s == ref["scope"]
            counts["both_match"] += (c, s) == (ref["class"], ref["scope"])
            for field, val in (("class", c), ("scope", s)):
                counts[field+"_false_unknown"] += val == "unknown" and ref[field] != "unknown"
                counts[field+"_unsupported_known"] += val != "unknown" and ref[field] == "unknown"
            sizes = ["small","medium","large"]
            if s in sizes and ref["scope"] in sizes:
                counts["known_scope_pairs"] += 1
                counts["undersized"] += sizes.index(s) < sizes.index(ref["scope"])
                counts["oversized"] += sizes.index(s) > sizes.index(ref["scope"])
            if confidence >= .5 and result in ("under-provisioned", "over-provisioned"):
                counts["wrong_actionable_flag"] += result != reference
            counts["verdict_abstained"] += result.startswith(("undetermined", "unassessed"))
        bits[i] = result == reference
        counts["verdict_match"] += bits[i]
        gold_flag = reference == "over-provisioned"
        counts["over_queue_true_positive"] += flag and gold_flag
        counts["over_queue_false_positive"] += flag and not gold_flag
        counts["over_queue_false_negative"] += not flag and gold_flag
    counts["failed"] = len(labels) - counts["answered"]
    return dict(counts), bits


def heuristic_answers(tasks_path, meta):
    """Map each gold task to its row in a local heuristic scan's tasks.json."""
    rows = {r["id"]: r for r in read(tasks_path)}
    answers, sources = {}, Counter()
    for i, entry in meta.items():
        row = rows.get(entry["source"])
        if row is None:
            raise ValueError(f"Task missing from {tasks_path}: {i}")
        origin, seen = row, set()
        while origin["inherited_from"] and origin["id"] not in seen:
            seen.add(origin["id"])
            origin = rows.get(origin["inherited_from"]["task"], {"source": "missing parent",
                                                                  "inherited_from": None, "id": None})
        if not origin["source"].startswith("heuristic"):
            raise ValueError(f"Not a heuristic label ({origin['source']}): {i}")
        sources[row["source"]] += 1
        answers[i] = {"class": row["class"], "confidence": row["confidence"],
                      "scope": row["size"] if row["size"] in ("small", "medium", "large") else "unknown"}
    return answers, dict(sources)


def compare(root, m, meta, labels, results, config):
    models = read(config)
    if (set(models) != set(m["arms"]) or models["v4-haiku"] != models["candidate-haiku"]
            or models["candidate-haiku"] == models["candidate-sonnet"] or not all(models.values())):
        raise ValueError("Expected two identical pinned Haiku IDs and one distinct Sonnet ID")
    summary, metrics = {}, {}
    for arm in m["arms"]:
        answers, totals = {}, Counter()
        missing_meters = set()
        dollars = 0
        cost_known = True
        for batch in m["batches"]:
            path = results / arm / (Path(batch["file"]).stem + ".json")
            receipt = read(path)
            _, fingerprint = spec(root, m, arm, batch, models[arm])
            if receipt["request_sha256"] != fingerprint or receipt["model"] != models[arm]:
                raise ValueError(f"Request identity mismatch: {path}")
            if receipt["status"] == "ok":
                ids = batch["ids"]
                indexed = one_per_id(receipt["tasks"], [f"t{j}" for j in range(len(ids))])
                for j, i in enumerate(ids):
                    answers[i] = indexed[f"t{j}"]
            elif receipt["status"] != "failed" or receipt.get("tasks"):
                raise ValueError(f"Invalid terminal status: {path}")
            for k in ("input_tokens","cache_write_tokens","cache_read_tokens","output_tokens"):
                val = receipt["usage"][k]
                if val is None:
                    missing_meters.add(k)
                    cost_known = False
                    continue
                if type(val) is not int or val < 0:
                    raise ValueError(f"Invalid usage: {path}")
                totals[k] += val
            usd = receipt["usd"]
            if usd is None:
                cost_known = False
            elif type(usd) in (int,float) and math.isfinite(usd) and usd >= 0:
                dollars += usd
            else:
                raise ValueError(f"Invalid cost: {path}")
        stats, metrics[arm] = score(labels, meta, answers)
        totals.update({k: 0 for k in missing_meters})
        usage = {k: None if k in missing_meters else v for k, v in totals.items()}
        summary[arm] = {**stats, "usage":usage, "estimated_usd":dollars if cost_known else None}
    for a,b in zip(m["arms"], m["arms"][1:]):
        gains = [i for i in labels if metrics[b][i] and not metrics[a][i]]
        losses = [i for i in labels if metrics[a][i] and not metrics[b][i]]
        ca, cb = summary[a]["estimated_usd"], summary[b]["estimated_usd"]
        net = len(gains) - len(losses)
        summary[f"{b} vs {a}"] = {"gained": gains, "lost": losses, "net_correct": net,
            "additional_usd_per_net_correct_verdict":
                (cb-ca)/net if net > 0 and None not in (ca, cb) else None}
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("verify")
    sub.add_parser("check-current-inputs")
    arc = sub.add_parser("archive")
    arc.add_argument("cache",type=Path)
    request = sub.add_parser("request")
    for k in ("arm", "batch", "model"):
        request.add_argument(k)
    run = sub.add_parser("score")
    run.add_argument("models",type=Path)
    run.add_argument("results",type=Path)
    heur = sub.add_parser("heuristic")
    heur.add_argument("tasks",type=Path)
    args = parser.parse_args()
    m, meta, labels = packet(args.root)
    if args.command == "verify":
        print(f"{len(labels)} frozen labels; {len(m['batches'])} verified batches")
    elif args.command == "check-current-inputs":
        changes = check_current_inputs(args.root, meta)
        print(json.dumps({"unchanged":len(meta)-len(changes), "changed":changes}, indent=2))
        raise SystemExit(1 if changes else 0)
    elif args.command == "archive":
        by_task = {r["task_id"]:r for r in map(json.loads,args.cache.read_text().splitlines()) if r["v"]=="v4"}
        saved = {}
        for i,r in meta.items():
            hit = by_task[r["source"]]
            if hit["key"] != r["key"]:
                raise ValueError(f"Archived input mismatch: {i}")
            saved[i] = hit
        print(json.dumps(score(labels,meta,saved)[0],indent=2))
    elif args.command == "request":
        if args.arm not in m["arms"]:
            parser.error("Unknown arm")
        b = next(b for b in m["batches"] if b["file"]==args.batch)
        body, fingerprint = spec(args.root, m, args.arm, b, args.model)
        print(json.dumps({"request_sha256":fingerprint,"body":body},ensure_ascii=False))
    elif args.command == "heuristic":
        answers, sources = heuristic_answers(args.tasks, meta)
        print(json.dumps({"tasks_sha256": digest(args.tasks.read_bytes()), "label_sources": sources,
                          **score(labels, meta, answers)[0]}, indent=2))
    else:
        print(json.dumps(compare(args.root,m,meta,labels,args.results,args.models),indent=2))
