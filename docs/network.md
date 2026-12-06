# Network traffic and data handling

With the default heuristic classifier and local files, a scan makes **zero outbound requests**. Every mode runs as a command and exits. The monitor opens no listening port and accepts no inbound connections. Model replies, when requested, arrive on connections initiated by the CLI or its configured provider client.

| Operation | Network activity |
|---|---|
| Scan transcripts, count tokens, estimate costs | Reads files under `~/.claude/projects` or `--projects-dir` and a local price table. No price lookup, billing API, telemetry, or update check. |
| Generate or open the dashboard locally | Writes one HTML file with its data, styles, and JavaScript embedded. Opening it from disk, filtering, and inspecting tasks or per-call context history require no server or external assets. |
| Read Monthly review or run `dashboard --preview-month YYYY-MM` | Computes or displays monthly aggregates locally. Opening the button never contacts a provider. |
| Generate a narrative with `dashboard --summarize-month YYYY-MM --summary-model MODEL_ID` | On a cache miss the CLI sends the selected and previous periods’ aggregates and fixed review instructions directly to Bedrock. |
| Preview model classification with `--dry-run` | Reads local transcripts and any matching cache. Prints estimated request and token counts without starting Claude or connecting to AWS. |
| Classify with `bedrock` | The Python process sends eligible, uncached task excerpts to the Bedrock Messages API through the optional Anthropic SDK. |
| Classify with `claude-cli` | The Python process passes the same excerpts to the installed `claude` executable on standard input. That program controls its provider, authentication, and other traffic. |

A per-user config can select a model classifier for future scans, including runs that omit `--classifier`. To force a local scan even on a configured machine, use `python3 -m ccmonitor --no-config --classifier heuristic`. Generating the dashboard never invokes either classifier. A failed model classification can fall back to the local heuristic. The monitor does not try the other model connection. For work data restricted to Bedrock, run offline or choose a route approved for that data. A personal CLI login is a separate destination.

## What leaves the machine during classification

Each model request includes the classification instructions, answer schema, and a batch of tasks. The default batch size is 25. Each task gets a temporary ID such as `t0` alongside four fields.

| Field | Contents |
|---|---|
| `prompt` | Up to 1,200 characters of the cleaned request, keeping the start and end of long prompts. |
| `previous_prompt` | Up to the first 200 characters of the eligible previous user prompt. |
| `assistant_before` | For requests of 40 words or fewer, up to 400 characters from the end of the eligible preceding assistant reply after collapsing whitespace. When the cut crosses backtick-quoted code, the monitor restores its delimiter. Wider delimiters consume part of the quoted excerpt. The field is at most 404 characters, including delimiters. |
| `omitted` | Names of context fields withheld by the monitor: outside `--project`, from another directory, because resumed copies disagree about the prompt text, or beyond a context bound (project change, compaction, interrupt, broken or disputed parent link). |

The payload has no separate fields for project paths, session IDs, raw tool results, images, or token counts. **Anything quoted in the excerpts can leave the machine**, including pasted code, secrets, paths, or tool output. The monitor does not redact secrets. `--project` tests each excerpt's source directory. Date filters select usage by call time, so an eligible earlier request or reply can still supply context for an in-window task. [Payload construction](../ccmonitor/llm_classify.py) · [Task and context selection](../ccmonitor/classify.py)

## What leaves the machine during a monthly summary

The direct Bedrock request contains date windows, coverage status, counts of active tasks and calls, token and cache totals, estimated USD costs, flag counts, missing-price counts, and estimated policy savings. Values include report totals and a breakdown by fixed task-type names. These aggregates can reveal work volume and spend at your effective rates. Request excerpts, task IDs, paths, pricing-table entries and individual calls stay in the local reports. The separate narrative cache contains a fingerprint, model, region setting, and returned text. It has no automatic expiry.

## Where a model request goes

**Direct Bedrock.** The SDK's standard destination is HTTPS on port 443 at `bedrock-mantle.{region}.api.aws/anthropic/v1/messages`. The monitor passes `--aws-region` when supplied and otherwise uses SDK settings. Depending on the credential source, authentication can also contact AWS STS, IAM Identity Center, or a container or instance metadata endpoint. The monitor does not enforce a network allowlist or set AWS retention, logging, or model routing policies. Check the effective SDK environment, AWS account, model, and region for the deployment. [AWS Messages API](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-messages-api.html) · [AWS credential sources](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html) · [Bedrock data retention](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html)

**Claude CLI.** The monitor runs `claude -p` from an empty temporary directory. It inherits the caller's environment, disables tools, requests strict MCP configuration, and turns off session persistence for that invocation. The CLI may add user-level instructions or run configured hooks. Its destinations and retention depend on the installed CLI and provider. Choosing `claude-cli` does not enforce Bedrock-only routing. [Invocation and flags](../ccmonitor/llm_classify.py)

## Local files and installation

Reports under `--out` can contain request excerpts, model-generated reasons, paths, identifiers, and usage. With `--cost`, `usage.json` also contains a copy of the effective price table, including any private rates. Sharing the HTML shares its embedded data, including flagged requests hidden by the current filters and the UTC timestamps, token usage, and compaction events on each reported thread.

Model runs append labels, reasons, task identifiers, and cache keys to local `classify-cache*.jsonl` files: `classify-cache.jsonl` for unrestricted runs and one `classify-cache.scope-<hash>.jsonl` per `--project` value. A scoped run never reads another scope's file or rows, because an answer can be shaped by the other tasks in its batch. Rows from older classifier versions are ignored, not deleted. These files have no automatic expiry. Files on network mounts or in synced folders follow the storage service's own transfer and retention settings.

Running from an existing checkout requires no package download for the default workflow. Cloning and installing are separate network operations. Git can contact the chosen repository host, and pip can contact its configured package index for build dependencies or the optional Bedrock SDK. The reconciliation script reads an existing ccusage JSON export from disk. It never launches or installs ccusage. [Package dependencies](../pyproject.toml) · [Reconciliation script](../scripts/reconcile.py)
