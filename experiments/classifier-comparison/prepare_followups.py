"""Select a diagnostic follow-up packet using local prompts and routing only."""
import argparse
import json
import os
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from prepare import ARMS, POLICY, SIZES, save, sha, user_message, verdict_for_size
from ccmonitor.classify import _dominant, plan_tasks, task_id
from ccmonitor.llm_classify import Item, SEND_ROUTES, payload_for
from ccmonitor.parse import load

SEED = 2026120523
LIMITS = {"retry": 12, "accepted_offer": 12, "referenced_action": 16, "unclear_acceptance": 4}
RETRY = re.compile(r"\b(?:try (?:that |it |this )?again|re-?try|re-?run|redo|repeat (?:that|the|it)|(?:run|check|test|attempt|do) (?:it |that |this )?again)\b", re.I)
ACTION = re.compile(r"\b(?:fix|implement|apply|change|update|review|assess|check|compare|investigate|write|draft|create|add|remove|address|resolve|analy[sz]e|improve|test|explain|debug)\b", re.I)
REFERENCE = re.compile(r"\b(?:it|this|that|them|those|these|both|remaining|above|suggestions?|findings?|propos(?:al|ed)|recommended|issues?|options?|changes?|fixes)\b", re.I)


def stratum(payload, route):
    prompt = payload["prompt"]
    if len(prompt.split()) <= 45 and RETRY.search(prompt):
        return "retry"
    if route == "accept":
        return "accepted_offer"
    if (len(prompt.split()) <= 18 and ACTION.search(prompt) and REFERENCE.search(prompt)
            and (payload["previous_prompt"] or payload["assistant_before"] or payload["omitted"])):
        return "referenced_action"
    if route == "uncertain":
        return "unclear_acceptance"
    return None


def payload_key(payload):
    # The archival checker expects the v4 CLI key. Computing it requires no answers.
    return sha(json.dumps(["v4|claude-cli|haiku|low|False", payload], sort_keys=True).encode())


def prepare(pilot, exclusions, target):
    excluded_ids = set(exclusions.read_text().splitlines())
    original = json.loads((pilot / "sealed/metadata.json").read_text()).values()
    sessions = {r["source"].split("@")[0] for r in original}
    excluded_keys = {r["key"] for r in original}
    plans = plan_tasks(load())[0]
    id_counts = Counter(task_id(p.task) for p in plans)
    excluded_keys.update(payload_key(payload_for(p)) for p in plans
                         if task_id(p.task) in excluded_ids or p.task.session_id in sessions)
    pools = defaultdict(list)
    for p in sorted(plans, key=lambda p: task_id(p.task)):
        tid = task_id(p.task)
        if (id_counts[tid] != 1 or tid in excluded_ids or p.task.session_id in sessions
                or not p.selected or not p.eligible or p.route.kind not in SEND_ROUTES):
            continue
        payload = payload_for(p)
        key = payload_key(payload)
        group = stratum(payload, p.route.kind)
        if group and key not in excluded_keys:
            pools[group].append((group, p, Item(tid, key, payload)))
            excluded_keys.add(key)

    rng = random.Random(SEED)
    sample = []
    for k, limit in LIMITS.items():
        sample.extend(rng.sample(pools[k], min(limit, len(pools[k]))))
    rng.shuffle(sample)
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name in ("review", "sealed", "inputs"):
        (target / name).mkdir()
    inp = target / "inputs"
    for name in ("schema.json", "v4.txt", "candidate.txt"):
        (inp / name).write_bytes((pilot / "inputs" / name).read_bytes())
    blind, metadata, groups = [], {}, defaultdict(list)
    for n, (k, p, item) in enumerate(sample, 1):
        alias = f"F{n:02}"
        blind.append({"id":alias, **item.payload})
        model, effort, _ = _dominant(p.task)
        policy = {c:{s:verdict_for_size(c, model, effort, s)[0] for s in [*SIZES, "unknown"]}
                  for c in POLICY}
        policy["unknown"] = dict.fromkeys([*SIZES, "unknown"], "unassessed (action unknown)")
        metadata[alias] = {"source":item.task_id, "route":p.route.kind, "stratum":k,
                           "key":item.key, "policy":policy}
        groups[p.task.project].append((alias, item))
    save(target / "review/blind.json", blind)
    save(target / "sealed/metadata.json", metadata)
    batches = []
    for group in groups.values():
        for offset in range(0, len(group), 25):
            rows = group[offset:offset+25]
            name = f"batch-{len(batches)+1:02}.txt"
            (inp / name).write_text(user_message([item for _,item in rows]))
            batches.append({"file": name, "ids":[alias for alias,_ in rows]})
    files = [*inp.iterdir(), target / "review/blind.json", target / "sealed/metadata.json"]
    save(target / "manifest.json", {
        "cohort":"targeted_followups", "seed":SEED, "tasks":len(sample),
        "sessions":len({p.task.session_id for _,p,_ in sample}),
        "eligible_by_stratum":{s:len(pools[s]) for s in LIMITS}, "caps":LIMITS,
        "excluded_pilot_sessions":len(sessions), "exclusions_sha256":sha(exclusions.read_bytes()),
        "arms":ARMS, "batches":batches,
        "sha256":{str(p.relative_to(target)):sha(p.read_bytes()) for p in files}})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pilot","exclusions","target"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    prepare(args.pilot,args.exclusions,args.target)
