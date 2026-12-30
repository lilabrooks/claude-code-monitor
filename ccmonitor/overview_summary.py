"""Optional usage commentary. Trends, recommendations and links stay local."""
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

from .classify import POLICY
from .llm_classify import ClaudeCLIBackend, bedrock_client

INSTRUCTIONS = """Write one short factual observation about the mix of Claude Code work.
Describe the leading task type or how the top two compare. Use plain English, at most
75 characters. Write task types as bracketed keys from by_task_type. Use one or two
different keys with positive shares. The dashboard turns each key into a task link
and adds its token percentage. For example: "Most tokens went to [debugging] and [research]."
Use only categories in the data. Never add numbers, links, markup, advice, explanations
of causes, time comparisons or claims about savings, quality or billing."""
SCHEMA = {"type": "object", "properties": {"usage": {"type": "string"}},
          "required": ["usage"], "additionalProperties": False}


def _percent(amount, base):
    return round(100 * amount / base) if base else None


def evidence(tasks, period="all"):
    """Only fixed categories and counters leave the report. Comparisons stay local."""
    categories = Counter()
    count = calls = reads = writes = 0
    for task in tasks:
        days = [v for day, v in task["days"].items() if period == "all" or day[:7] == period]
        if not days:
            continue
        kind = "unattributed" if task.get("unattributed") else task["c"]
        if kind not in POLICY and kind != "unattributed":
            kind = "unknown"
        count += int(not task.get("unattributed"))
        for n, inputs, short, long, read, output in days:
            categories[kind] += inputs + short + long + read + output
            calls += n
            reads += read
            writes += short + long
    if not calls:
        raise ValueError("Choose a summary period with recorded calls in this report.")
    tokens = sum(categories.values())
    return dict(period=period, calls=calls, active_tasks=count, tokens=tokens,
                token_share_percent=dict(cache_reads=_percent(reads, tokens), cache_writes=_percent(writes, tokens),
                                         by_task_type={k: _percent(v, tokens) for k, v in categories.items()}))


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


def _validate(reply, data):
    if not isinstance(reply, dict) or set(reply) != {"usage"} or not isinstance(reply["usage"], str):
        raise ValueError("Unexpected summary fields.")
    text = " ".join(reply["usage"].split())
    if len(text) > 100 or not text.isprintable() or re.search(r"[\d$<>%:/]|www\.", text, re.I):
        raise ValueError("Invalid summary text.")
    # Resolve references against the exact preview. The model supplies neither
    # a percentage nor an HTML fragment, task ID, destination or recommendation.
    shares = data["token_share_percent"]["by_task_type"]
    parts = re.split(r"\[([a-z_]+)\]", text)
    kinds = parts[1::2]
    if not 1 <= len(kinds) <= 2 or len(set(kinds)) != len(kinds) or any(not shares.get(k) for k in kinds):
        raise ValueError("Unknown or missing task types.")
    if any(re.search(r"[\[\]]", s) for s in parts[::2]):
        raise ValueError("Invalid task reference.")
    return dict(usage=text, shares={k: shares[k] for k in kinds})


def _generate(data, provider, model, region):
    message = encode(data)
    if provider == "claude-cli":
        answer, _ = ClaudeCLIBackend(model, system=INSTRUCTIONS, schema=SCHEMA, timeout=120).run(message)
        return answer
    if provider != "bedrock":
        raise ValueError("Unknown summary provider.")
    response = bedrock_client(region).messages.create(
        model=model, max_tokens=1500, system=INSTRUCTIONS,
        messages=[{"role": "user", "content": message}],
        output_config={"format": {"type": "json_schema", "schema": SCHEMA}})
    if response.stop_reason != "end_turn":
        raise ValueError("Incomplete summary.")
    text, = [block.text for block in response.content if block.type == "text"]
    return json.loads(text)


def _save(path, record):
    stream = NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8")
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(encode(record))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _key(data, provider, model, region):
    return digest([data, provider, model, region, INSTRUCTIONS, SCHEMA])


def generate(directory, data, provider, model, region):
    """Only called on explicit opt-in. Cache failure never switches providers."""
    model = model or "haiku"
    region = region if provider == "bedrock" else None
    if not data["tokens"]:
        print("No tokens to summarize. Showing the local summary.", file=sys.stderr)
        return dict(unavailable=True, provider=provider, period=data["period"])
    key = _key(data, provider, model, region)
    path = directory / "overview-summary.json"
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(cached, dict) and cached.get("key") == key:
            lines = _validate(cached.get("reply"), data)
            return dict(provider=provider, model=model, period=data["period"], lines=lines)
    except (OSError, ValueError):
        pass
    try:
        reply = _generate(data, provider, model, region)
        lines = _validate(reply, data)
    except Exception as error:
        # SDK and subprocess errors can contain credentials or echoed input.
        print(f"AI summary unavailable via {provider} ({type(error).__name__}). "
              "Check the model and provider access. Showing the local summary.", file=sys.stderr)
        return dict(unavailable=True, provider=provider, period=data["period"])
    try:
        _save(path, dict(key=key, reply=reply))
    except OSError:
        print("Could not cache the AI summary. The dashboard still includes it.", file=sys.stderr)
    return dict(provider=provider, model=model, period=data["period"], lines=lines)
