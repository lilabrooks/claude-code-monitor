"""Verify the frozen packet, score local receipts, or summarize archival v4 answers."""
import argparse
import csv
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

from agreement import agreement, diagnostics, predicted_verdict


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text())


def one_per_id(rows, expected):
    result = {r["id"]: r for r in rows}
    if len(result) != len(rows) or set(result) != set(expected):
        raise ValueError("Missing, duplicate, or unexpected task ID")
    return result


def packet_inputs(root):
    m = read(root / "manifest.json")
    for name, expected in m["sha256"].items():
        if digest((root / name).read_bytes()) != expected:
            raise ValueError(f"Frozen file changed: {name}")
    meta = read(root / "sealed/metadata.json")
    ids = [i for b in m["batches"] for i in b["ids"]]
    if len(ids) != m["tasks"] or len(meta) != len(ids) or set(meta) != set(ids):
        raise ValueError("Batch coverage mismatch")
    return m, meta


def packet(root):
    m, meta = packet_inputs(root)
    labels_path = root / "review/labels.csv"
    if digest(labels_path.read_bytes()) != (root / "sealed/labels.sha256").read_text().strip():
        raise ValueError("Frozen labels changed")
    with labels_path.open(newline="") as f:
        labels = one_per_id(list(csv.DictReader(f)), meta)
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
            result = predicted_verdict(policy, answer, i)
            c, s, confidence = answer["class"], answer["scope"], answer["confidence"]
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


# Sources the default heuristic writes in classify.fit_report. A model run adds "backend:model"
# sources and marks failed-request fallbacks with "classifier failed"; neither is a heuristic answer.
HEURISTIC_SOURCES = {"heuristic", "heuristic (offered action)", "heuristic (action unknown)"}
INHERITED_SOURCES = {"inherited", "inherited (uncertain)"}
# Size sources the heuristic path of fit_report writes: "footprint" for every labelled task and "unknown"
# for an uncertain acceptance with no action. An inherited row keeps its own footprint unless its parent's
# size came from a request scope, which only a model answer gives.
HEURISTIC_SIZE_SOURCES = {"footprint", "unknown"}


def _usage_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key == "tasks_sha256" and key in fields:
            raise ValueError("Duplicate task digest")
        fields[key] = value
    return fields


def scan_pairing(tasks_path, tasks_sha256):
    """Validate the companion's heuristic backend and any declared binding to the scored bytes."""
    usage = tasks_path.parent / "usage.json"
    try:
        usage.lstat()  # a dangling or inaccessible entry exists; only a missing one is absent
    except FileNotFoundError:
        return "absent"
    except OSError as error:
        raise ValueError(f"{usage} could not be checked ({type(error).__name__})") from None
    try:
        raw = usage.read_bytes()
    except OSError as error:
        raise ValueError(f"{usage} exists but could not be read ({type(error).__name__})") from None
    try:
        data = json.loads(raw, object_pairs_hook=_usage_fields)
    except (ValueError, UnicodeDecodeError):
        raise ValueError(f"{usage} is not valid JSON") from None
    findings = data.get("findings") if isinstance(data, dict) else None
    fit = [f for f in findings if isinstance(f, dict) and f.get("id") == "task_fit"] \
        if isinstance(findings, list) else []
    if len(fit) != 1:
        raise ValueError(f"{usage} needs exactly one task_fit finding")
    record = fit[0].get("classifier")
    if not isinstance(record, dict) or not isinstance(record.get("classifier"), str):
        raise ValueError(f"{usage} has no classifier backend in its task_fit finding")
    if record["classifier"] != "heuristic":
        raise ValueError(f"{usage} records a classifier other than the heuristic")
    if "tasks_sha256" not in data:
        return "legacy_unbound"
    if data["tasks_sha256"] != tasks_sha256:
        raise ValueError("Companion tasks_sha256 does not match the scored task bytes")
    return "verified"


def _recognized_source(value, allowed):
    # Source fields come from JSON and can contain unhashable arrays or objects.
    return isinstance(value, str) and value in allowed


def _check_provenance(rows, row, alias):
    """Walk inherited_from links, then require inherited links ending at a heuristic answer."""
    chain, seen = [row], {row["id"]}
    while chain[-1].get("inherited_from"):
        pid = chain[-1]["inherited_from"].get("task")
        if pid in seen:
            raise ValueError(f"Cycle in inherited_from links: {alias}")
        if pid not in rows:
            raise ValueError(f"Parent missing from the scan (date-filtered export?): {alias}")
        seen.add(pid)
        chain.append(rows[pid])
    for child, parent in zip(chain, chain[1:]):
        if (not _recognized_source(child.get("source"), INHERITED_SOURCES)
                or child["inherited_from"].get("source") != parent.get("source")):
            # Never echo a source: a model run writes its backend and model identifier there.
            raise ValueError(f"Invalid inherited link: {alias}")
    if not _recognized_source(chain[-1].get("source"), HEURISTIC_SOURCES):
        raise ValueError(f"Not a heuristic label: {alias}")


def heuristic_answers(tasks_path, meta):
    """Read one task snapshot for its digest, provenance checks and both sets of verdicts."""
    data = tasks_path.read_bytes()
    tasks_sha256 = digest(data)
    pairing = scan_pairing(tasks_path, tasks_sha256)
    provenance = {"tasks_sha256": tasks_sha256, "usage_pairing": pairing,
                  "classifier_backend": ("not checked: no usage.json beside tasks.json; row provenance only"
                                         if pairing == "absent" else "heuristic")}
    rows = {}
    for r in json.loads(data):
        if r["id"] in rows:
            raise ValueError(f"Duplicate task ID in {tasks_path}")
        rows[r["id"]] = r
    answers, flags, origins = {}, {}, {}
    for i, entry in meta.items():
        row = rows.get(entry["source"])
        if row is None:
            raise ValueError(f"Task missing from {tasks_path}: {i}")
        _check_provenance(rows, row, i)
        if not _recognized_source(row.get("size_source"), HEURISTIC_SIZE_SOURCES):
            raise ValueError(f"Size source not written by the heuristic: {i}")
        origins[i] = (row["source"], row["size_source"])
        answers[i] = {"class": row["class"], "confidence": row["confidence"],
                      "scope": row["size"] if row["size"] in ("small", "medium", "large") else "unknown"}
        # The dashboard queues exactly this verdict (ccmonitor/dashboard.py, _task_row). It already
        # applies the footprint relax-only rule and appends "(low confidence)" below the threshold.
        flags[i] = row["verdict"] == "over-provisioned"
    return answers, flags, origins, provenance


def dashboard_flag_score(labels, meta, flags):
    """Exported dashboard flags against the reviewer's frozen-policy over-provisioned verdicts."""
    counts = Counter(true_positive=0, false_positive=0, false_negative=0)
    for i, ref in labels.items():
        gold = meta[i]["policy"][ref["class"]][ref["scope"]] == "over-provisioned"
        counts["true_positive"] += flags[i] and gold
        counts["false_positive"] += flags[i] and not gold
        counts["false_negative"] += gold and not flags[i]
    return dict(counts)


def heuristic_report(tasks_path, meta, labels, exclude=()):
    excluded = {alias.strip() for alias in exclude}
    excluded.discard("")
    unknown = excluded.difference(labels)
    if unknown:
        raise ValueError(f"Unknown alias to exclude: {', '.join(sorted(unknown))}")
    answers, flags, origins, provenance = heuristic_answers(tasks_path, meta)
    kept = {i: r for i, r in labels.items() if i not in excluded}
    return {
        **provenance,
        "excluded": sorted(excluded),
        "label_sources": dict(Counter(origins[i][0] for i in kept)),
        "size_sources": dict(Counter(origins[i][1] for i in kept)),
        "frozen_policy": {
            "note": ("predicted class and exported size mapped through each task's frozen policy table; "
                     "comparable with model arms, not what the dashboard shows. scope_match compares the "
                     "heuristic's exported size, mostly footprint-derived, with the reviewer's request scope."),
            **score(kept, meta, {i: answers[i] for i in kept})[0]},
        "dashboard_flags": {
            "note": "the exported verdict the review queue uses, against the reviewer's frozen-policy flags",
            **dashboard_flag_score(kept, meta, flags)},
    }


def model_config(m, config):
    models = read(config)
    if (set(models) != set(m["arms"]) or models["v4-haiku"] != models["candidate-haiku"]
            or models["candidate-haiku"] == models["candidate-sonnet"] or not all(models.values())):
        raise ValueError("Expected two identical pinned Haiku IDs and one distinct Sonnet ID")
    return models


def arm_receipts(root, m, arm, model, results):
    answers, totals = {}, Counter()
    receipt_hash = hashlib.sha256()
    missing_meters = set()
    dollars = 0
    cost_known = True
    for batch in m["batches"]:
        path = results / arm / (Path(batch["file"]).stem + ".json")
        data = path.read_bytes()
        receipt_hash.update(hashlib.sha256(data).digest())  # fixed-length digests in manifest batch order
        receipt = json.loads(data)
        _, fingerprint = spec(root, m, arm, batch, model)
        if receipt["request_sha256"] != fingerprint or receipt["model"] != model:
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
    totals.update({k: 0 for k in missing_meters})
    usage = {k: None if k in missing_meters else v for k, v in totals.items()}
    return answers, usage, dollars if cost_known else None, receipt_hash.hexdigest()


def compare(root, m, meta, labels, results, config):
    models = model_config(m, config)
    summary, metrics = {}, {}
    for arm in m["arms"]:
        answers, usage, dollars, _ = arm_receipts(root, m, arm, models[arm], results)
        stats, metrics[arm] = score(labels, meta, answers)
        summary[arm] = {**stats, "usage": usage, "estimated_usd": dollars}
    for a,b in zip(m["arms"], m["arms"][1:]):
        gains = [i for i in labels if metrics[b][i] and not metrics[a][i]]
        losses = [i for i in labels if metrics[a][i] and not metrics[b][i]]
        ca, cb = summary[a]["estimated_usd"], summary[b]["estimated_usd"]
        net = len(gains) - len(losses)
        summary[f"{b} vs {a}"] = {"gained": gains, "lost": losses, "net_correct": net,
            "additional_usd_per_net_correct_verdict":
                (cb-ca)/net if net > 0 and None not in (ca, cb) else None}
    return summary


def source_options(parser, prefix=""):
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(f"--{prefix}heuristic", type=Path, metavar="TASKS_JSON")
    group.add_argument(f"--{prefix}arm", nargs=3, metavar=("ARM", "MODELS_JSON", "RESULTS"))


def answer_source(root, m, meta, tasks, arm_args):
    if tasks is not None:
        answers, flags, _, provenance = heuristic_answers(tasks, meta)
        return answers, flags, {"type": "heuristic", **provenance}
    arm, config, results = arm_args
    if arm not in m["arms"]:
        raise ValueError("Unknown receipt arm")
    model = model_config(m, Path(config))[arm]
    answers, _, _, fingerprint = arm_receipts(root, m, arm, model, Path(results))
    return answers, None, {"type": "receipts", "arm": arm, "receipt_set_sha256": fingerprint}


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
    heur.add_argument("--exclude", default="", help="comma-separated aliases, e.g. changed inputs")
    paired = sub.add_parser("agreement")
    source_options(paired, "left-")
    source_options(paired, "right-")
    paired.add_argument("--disagreement-aliases", action="store_true")
    source_options(sub.add_parser("diagnostics"))
    args = parser.parse_args()
    if args.command == "agreement":
        m, meta = packet_inputs(args.root)
        left, left_flags, left_info = answer_source(args.root, m, meta, args.left_heuristic, args.left_arm)
        right, right_flags, right_info = answer_source(args.root, m, meta, args.right_heuristic, args.right_arm)
        report = agreement(meta, left, right, left_flags, right_flags, args.disagreement_aliases)
        print(json.dumps({"left": left_info, "right": right_info, **report}, indent=2))
        raise SystemExit(0)
    m, meta, labels = packet(args.root)
    if args.command == "verify":
        print(f"{len(labels)} frozen labels; {len(m['batches'])} verified batches")
    elif args.command == "check-current-inputs":
        changes = check_current_inputs(args.root, meta)
        print(json.dumps({"unchanged":len(meta)-len(changes), "changed":changes}, indent=2))
        raise SystemExit(1 if changes else 0)
    elif args.command == "diagnostics":
        answers, _, info = answer_source(args.root, m, meta, args.heuristic, args.arm)
        print(json.dumps({"source": info, **diagnostics(meta, labels, answers)}, indent=2))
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
        exclude = args.exclude.split(",")
        print(json.dumps(heuristic_report(args.tasks, meta, labels, exclude), indent=2))
    else:
        print(json.dumps(compare(args.root,m,meta,labels,args.results,args.models),indent=2))
