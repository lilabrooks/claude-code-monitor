# Network traffic and data handling

With the default heuristic classifier, local files and no AI summary request, a scan makes **zero outbound requests**. Every mode runs as a command and exits. The monitor opens no listening port and accepts no inbound connections. Model replies, when requested, arrive on connections initiated by the CLI or its configured provider client.

| Operation | Network activity |
|---|---|
| Scan transcripts, count tokens, estimate costs | Reads files under `~/.claude/projects` or `--projects-dir` and a local price table. No price lookup, billing API, telemetry, or update check. |
| Run `report` | Uses the scan's configured classifier and builds the dashboard. An explicit `--ai-summary` can initiate a separate request. Only `--open` launches a browser with the local file URL. |
| Run `today`, `top`, `compare` or `report --aggregate-only` | Reads local transcripts and skips model classification even if configured. The quick summaries use a local price table. The aggregate export skips pricing. |
| Generate or open the dashboard locally | Writes one HTML file with its data, styles, and JavaScript embedded. Opening it from disk, filtering, and inspecting tasks or per-call context history require no server or external assets. |
| Compare models, save a review or record an outcome | Computes prices locally and saves choices in browser storage. You can export or import a local JSON backup. No provider receives the reviews. |
| Read the Overview summary or run `dashboard --preview-summary` | Uses local data. Changing periods, filtering projects and opening a task work offline. |
| Run `report` or `dashboard` with `--ai-summary claude-cli` or `--ai-summary bedrock` | On a cache miss, sends aggregate usage statistics, fixed instructions and an output schema to the requested provider. |
| Read Monthly review or run `dashboard --preview-month YYYY-MM` | Computes monthly aggregates and a plain-language explanation locally. Opening the button never contacts a provider. |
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

## What leaves the machine during an Overview summary

The optional [Overview summary](configuration.md#overview-summary) sends only the previewed
report fields plus fixed instructions and a response schema. The fields include the selected
period (`all` or one month), call and active task counts, total tokens, and percentages
by cache use and task type. These can reveal the timing, volume and mix of work.
Comparisons and recommendations are computed locally. The monitor excludes request text,
file and project names, IDs, individual calls, model histories, review decisions, prices
and dollar estimates.

Claude CLI and Bedrock use the routes described below. The summary provider is independent
of the classifier. A failure keeps the analysis local without trying a second provider.
The report folder stores the latest successful response and its fingerprint in
`overview-summary.json`. The generated HTML includes the selected provider, requested model
and saved text. Keep both files private. The dashboard builds task links locally.
The guide in flagged task details opens a fixed Claude Code documentation link in a new tab.
Loading or filtering the dashboard makes no request to the documentation site.

## What leaves the machine during a monthly summary

The direct Bedrock request contains date windows, coverage status, counts of active tasks and calls, token and cache totals, estimated USD costs, flag counts, missing-price counts, and estimated policy savings. Values include report totals and a breakdown by fixed task-type names. These aggregates can reveal work volume and spend at your effective rates. Request excerpts, task IDs, paths, pricing-table entries and individual calls stay in the local reports. The separate narrative cache contains a fingerprint, model, region setting, and returned text. It has no automatic expiry.

## Where a model request goes

**Direct Bedrock.** The SDK's standard destination is HTTPS on port 443 at `bedrock-mantle.{region}.api.aws/anthropic/v1/messages`. The monitor passes `--aws-region` when supplied and otherwise uses SDK settings. Depending on the credential source, authentication can also contact AWS STS, IAM Identity Center, or a container or instance metadata endpoint. The monitor does not enforce a network allowlist or set AWS retention, logging, or model routing policies. Check the effective SDK environment, AWS account, model, and region for the deployment. [AWS Messages API](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-messages-api.html) · [AWS credential sources](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html) · [Bedrock data retention](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html)

**Claude CLI.** The monitor runs `claude -p` from an empty temporary directory. It inherits the caller's environment, disables tools, requests strict MCP configuration, and turns off session persistence for that invocation. The CLI may add user-level instructions or run configured hooks. Its destinations and retention depend on the installed CLI and provider. Choosing `claude-cli` does not enforce Bedrock-only routing. [Invocation and flags](../ccmonitor/llm_classify.py)

## Local files and installation

**Settings → Share counts only** creates a local download for the selected projects and UTC dates, including every task type and label source. A separate CLI scan with `report --aggregate-only` writes the same format to `aggregate.json` using the CLI filters. Its fields are fixed UTC month labels, a format version and counts of tasks, calls and tokens. It contains no excerpts, IDs, model names, project paths, rates or costs. Usage volumes can still reveal activity. Share only that file, especially if the output directory holds older private reports.

A full scan runs local `git rev-parse` in existing recorded directories. It reads the checkout root and shared Git directory without contacting a remote or reading remote URLs. The project catalog in `usage.json` contains scoped identifiers, short names and status. The HTML uses those identifiers to combine directories. Numbered mode omits the directory, repository and worktree names from this metadata. Directory names already in request text can still appear.

The browser stores the grouping view, manual mappings and any custom labels separately from review backups. The browser also stores saved project group names and opaque project references, reporting mode, queue preferences and daily and session spending thresholds separately from review backups. Limits are evaluated on Overview and in **Trends → Projects & days** without a background service. Pricing and privacy fields in **Settings** build a local command. Copying it puts the entered paths and model IDs on your clipboard. Completion marks are part of the local review and its JSON backup.

Reports under `--out` can contain request excerpts, model-generated reasons, paths, identifiers, and usage. With `--cost`, `usage.json` also contains a copy of the effective price table, including any private rates. Sharing the HTML shares its embedded data, including flagged requests hidden by the current filters and the UTC timestamps, token usage, and compaction events on each reported thread.

The dashboard includes per-call model, effort, token costs and diagnostic signals. It records error times and large tool-result times and sizes without embedding the error messages or tool output in those diagnostics. Project labels include short repository, worktree and directory names by default. A recorded parent can help distinguish historical folders. Use `--hide-project-names` with `report` or `dashboard` to replace those labels with numbers. `--include-requests` includes every available task excerpt and accepted offer, including unflagged tasks. The `report` command also records the project-name preference in `usage.json` for rebuilds. The CSV still contains the original project values. Search and filters cannot redact it. Request excerpts can themselves contain paths, tool output or sensitive data.

The HTML also includes model IDs and per-task daily comparison costs for the selected alternatives. These values can reveal private rates. By default the choices include all models in your price table. Use `--available-model` to limit them.

If a browser journal has invalid rows, the dashboard preserves a private copy before replacing it. **Download private original** can include invalid records or extra fields. This file is separate from a validated review backup.

Review storage and exported backups contain hashed collection and task identifiers, selected models and effort, usage assumptions, decisions, preferred task types, reported outcomes and linked follow-up task references. They omit request text, transcript paths, raw session IDs and pricing tables. Treat backups as private. The scanner, classifiers and monthly narrative generator do not read them. Regenerating or sharing the HTML does not embed your reviews.

Model runs append labels, reasons, task identifiers, and cache keys to local `classify-cache*.jsonl` files: `classify-cache.jsonl` for unrestricted runs and one `classify-cache.scope-<hash>.jsonl` per `--project` value. A scoped run never reads another scope's file or rows, because an answer can be shaped by the other tasks in its batch. Rows from older classifier versions are ignored, not deleted. These files have no automatic expiry. Files on network mounts or in synced folders follow the storage service's own transfer and retention settings.

Running from an existing checkout requires no package download for the default workflow. Cloning and installing are separate network operations. Git can contact the chosen repository host, and pip can contact its configured package index for build dependencies or the optional Bedrock SDK. The reconciliation script reads an existing ccusage JSON export from disk. It never launches or installs ccusage. [Package dependencies](../pyproject.toml) · [Reconciliation script](../scripts/reconcile.py)
