"""Offline agreement and error diagnostics using each task's frozen policy table."""
import math
from collections import Counter, defaultdict
from statistics import median


def predicted_verdict(policy, answer, alias):
    cls, scope, confidence = answer.get("class"), answer.get("scope"), answer.get("confidence")
    if (not isinstance(cls, str) or cls not in policy
            or not isinstance(scope, str) or scope not in policy[cls]
            or type(confidence) not in (int, float) or not math.isfinite(confidence)
            or not 0 <= confidence <= 1):
        raise ValueError(f"Invalid prediction for {alias}")
    return policy[cls][scope]


def transitions(ids, before, after):
    """Count moves into and out of a queue on the same paired tasks."""
    return {"paired": len(ids),
            "entered": sum(after[i] and not before[i] for i in ids),
            "left": sum(before[i] and not after[i] for i in ids)}


def agreement(meta, left, right, left_dashboard, right_dashboard, show_disagreements=False):
    """Use the packet's observed configurations and routes; blind labels are unnecessary."""
    def predictions(answers):
        verdicts = {i: predicted_verdict(meta[i]["policy"], a, i) for i, a in answers.items()}
        flags = {i: a["confidence"] >= 0.5 and verdicts[i] == "over-provisioned" for i, a in answers.items()}
        return verdicts, flags

    left_verdict, left_flags = predictions(left)
    right_verdict, right_flags = predictions(right)

    def counts(ids):
        paired = [i for i in ids if i in left and i in right]
        return {
            "tasks": len(ids), "paired": len(paired),
            "left_only": sum(i in left and i not in right for i in ids),
            "right_only": sum(i in right and i not in left for i in ids),
            "neither": sum(i not in left and i not in right for i in ids),
            "class_match": sum(left[i]["class"] == right[i]["class"] for i in paired),
            "scope_match": sum(left[i]["scope"] == right[i]["scope"] for i in paired),
            "frozen_verdict_match": sum(left_verdict[i] == right_verdict[i] for i in paired),
            "frozen_flags": transitions(paired, left_flags, right_flags),
            "dashboard_flags": (transitions(paired, left_dashboard, right_dashboard)
                                if left_dashboard is not None and right_dashboard is not None else None),
        }

    groups = defaultdict(list)
    for i, entry in meta.items():
        route = entry["route"]
        if route not in ("direct", "inherit", "accept", "uncertain"):
            raise ValueError(f"Unknown packet route for {i}")
        groups[route].append(i)
    report = {"overall": counts(meta),
              "by_route": {route: counts(ids) for route, ids in sorted(groups.items())}}
    if show_disagreements:
        report["frozen_verdict_disagreement_aliases"] = sorted(
            i for i in left.keys() & right.keys() if left_verdict[i] != right_verdict[i])
    return report


def diagnostics(meta, labels, answers):
    """Substitute one blind label at a time and count equivalent pairs at the observed configuration."""
    matches = {"original": 0, "with_blind_class": 0, "with_blind_scope": 0}
    bands = {band: {"class_match": 0, "answered": 0} for band in ("below_0.5", "0.5_to_below_0.7", "0.7_and_up")}
    histogram = Counter()
    equivalent_counts = []
    unknown_blind = unknown_predicted = 0
    for i, ref in labels.items():
        policy = meta[i]["policy"]
        gold_class, gold_scope = ref["class"], ref["scope"]
        target = policy[gold_class][gold_scope]
        pair_counts = Counter(v for scopes in policy.values() for v in scopes.values())
        equivalent = pair_counts[target]
        equivalent_counts.append(equivalent)
        histogram[sum(pair_counts.values()), equivalent] += 1
        unknown_blind += gold_scope == "unknown"
        if i not in answers:
            continue
        a = answers[i]
        matches["original"] += predicted_verdict(policy, a, i) == target
        matches["with_blind_class"] += policy[gold_class][a["scope"]] == target
        matches["with_blind_scope"] += policy[a["class"]][gold_scope] == target
        if a["confidence"] < 0.5:
            band = "below_0.5"
        elif a["confidence"] < 0.7:
            band = "0.5_to_below_0.7"
        else:
            band = "0.7_and_up"
        bands[band]["answered"] += 1
        bands[band]["class_match"] += a["class"] == gold_class
        unknown_predicted += a["scope"] == "unknown"
    return {
        "tasks": len(labels), "answered": len(answers), "missing": len(labels) - len(answers),
        "frozen_verdict_matches": matches, "class_by_confidence": bands,
        "blind_unknown_scope": unknown_blind, "predicted_unknown_scope": unknown_predicted,
        "median_equivalent_pairs": median(equivalent_counts) if equivalent_counts else None,
        "equivalent_pair_distribution": [
            {"total_pairs": total, "equivalent_pairs": n, "tasks": count}
            for (total, n), count in sorted(histogram.items())],
    }
