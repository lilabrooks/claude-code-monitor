"""Optional Bedrock explanation of the exact aggregates shown in Monthly review."""
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from .llm_classify import bedrock_client

INSTRUCTIONS = """Write a short plain-text monthly review for the owner of this Claude Code report.
Use only the supplied UTC periods and task-type aggregates. Cost and savings are estimated USD.
Tasks count distinct attributed tasks active in that period. Cache reads and writes are tokens.
Describe the main observed spend driver, then compare task volume and cost per task where both
periods have comparable data. Coverage 'empty' means no recorded calls, 'partial' means the
scan window is clipped or unknown, and 'observed' describes only the available transcripts.
The as_of day can be incomplete. Null dollar amounts have incomplete pricing. Avoid attributing
cause or quality from these counts. Savings are a conservative same-token policy trial, never
realized savings. Suggest at most two specific trials supported by the flagged types. If there
is no priced opportunity or comparable baseline, say so. Use at most 160 words."""


def _instructions(review):
    if any(p["totals"]["unpriced"] or p["totals"]["unpriced_trials"]
           for p in (review["current"], review["previous"])):
        return INSTRUCTIONS + """
Unpriced counts recorded calls excluded from cost. Unpriced_trials counts flagged main calls
excluded from savings when either price is missing. Label affected dollar sums as partial.
Avoid spend changes and per-task costs for incomplete pricing. Compare token counts instead."""
    return INSTRUCTIONS


def _key(review, model, region):
    serialized = json.dumps([_instructions(review), review, model, region], sort_keys=True,
                            separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(serialized.encode()).hexdigest()


def _saved(path, review):
    try:
        item = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (UnicodeError, ValueError):
        return None
    if (isinstance(item, dict) and isinstance(item.get("model"), str)
            and isinstance(item.get("text"), str) and item["text"].strip()
            and item.get("key") == _key(review, item["model"], item.get("region"))):
        return item
    return None


def _generate(review, model, region):
    try:
        reply = bedrock_client(region).messages.create(
            model=model, max_tokens=1500, system=_instructions(review),
            messages=[{"role": "user", "content": json.dumps(review, sort_keys=True, allow_nan=False)}])
    except Exception as exc:
        raise RuntimeError(f"Bedrock monthly review failed ({type(exc).__name__}): {exc}") from exc
    if reply.stop_reason != "end_turn":
        raise ValueError(f"Bedrock monthly review was incomplete ({reply.stop_reason}).")
    text = "\n".join(block.text for block in reply.content if block.type == "text").strip()
    if not text:
        raise ValueError("Bedrock returned no monthly review text.")
    return text


def add_narratives(reviews, report_dir, requested=None, model=None, region=None):
    """Load only matching local explanations. Generate only for an explicitly selected month."""
    if requested is not None and (requested not in reviews or not reviews[requested]["current"]["totals"]["calls"]):
        raise ValueError("Choose a summary month with recorded calls in this report.")
    for month, review in reviews.items():
        path = report_dir / f"monthly-review-{month}.json"
        saved = _saved(path, review)
        if month == requested and (not saved or saved["model"] != model or saved.get("region") != region):
            saved = dict(key=_key(review, model, region), model=model, region=region,
                         text=_generate(review, model, region))
            with NamedTemporaryFile("w", dir=report_dir, delete=False, encoding="utf-8") as output:
                tmp = Path(output.name)
                try:
                    json.dump(saved, output, ensure_ascii=False)
                except BaseException:
                    output.close()
                    tmp.unlink(missing_ok=True)
                    raise
            try:
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
        if saved:
            review["narrative"] = {"model": saved["model"], "text": saved["text"]}
