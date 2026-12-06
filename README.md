# Claude Code Monitor

[![CI](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml)
[![Python 3.11 or newer](docs/images/python-version.svg)](pyproject.toml)
[![MIT License](docs/images/license-mit.svg)](LICENSE)

See which tasks use the most tokens, how much of that usage comes from cache reads and writes, and where a lower model or effort setting might be worth trying. The CLI reads local Claude Code session files and builds an interactive HTML dashboard. The default workflow runs offline with Python 3.11 or later and the standard library.

## Why I built this

I wanted to understand where my Claude Code tokens go and what I could do differently. If a routine lookup accounts for a big share of my spend, I want to see what I asked for, how much context Claude reread from cache, and whether a cheaper model is worth trying next time.

![Demo dashboard showing estimated cost, potential savings and token usage over two months](docs/images/demo-dashboard.png)

## Try the demo

**Requirements:** Python 3.11 or newer to generate the report and a browser to open it. From a clone or an extracted source archive, open a terminal in the directory containing `pyproject.toml`. You can run the demo directly, without a virtual environment, `pip install`, Node.js, or a build step.

The demo uses bundled [synthetic orchard transcripts](examples/demo/projects/orchard/) and the local heuristic classifier. Neither command invokes Haiku or requires Claude Code, an account, or credentials. The examples cover all eight task types, including designing a sensor data model, debugging an empty reading, locating the frost threshold, and researching rainfall units.

```sh
python3 -m ccmonitor --no-config --projects-dir examples/demo/projects --cost --out out/demo
python3 -m ccmonitor dashboard --no-config --from out/demo
```

Open `out/demo/dashboard.html` in a browser. The synthetic workload has **44,232,069 tokens** across 17 tasks and 316 model calls. Using the [bundled local price table](ccmonitor/assets/pricing.json), it shows **$495.14 estimated cost** and **$385.05 potential savings**.

Under **Spend and usage over time**, expand **January** and select **Exploration**. The frost-alarm lookup across 72 archived orchard blocks used 10.27 million tokens. Pricing those calls at the policy trial’s rates takes the estimate from **$179.23 to $23.57**. Both figures use the same recorded token counts.

## Use your own sessions

```sh
python3 -m ccmonitor --since 30d --cost --out out/local
python3 -m ccmonitor dashboard --from out/local
```

The default input directory is `~/.claude/projects`. Use `--projects-dir` for another transcript collection. Add `--project /absolute/path/to/repo` to select a directory and its descendants. Path components match in full. If a short selector matches several directories, the CLI asks for a full path. Use separate output directories for work and personal reports.

If you want the `ccmonitor` command on your path or the optional Bedrock SDK, create your own virtual environment. On macOS or Linux:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
ccmonitor --help
```

For Bedrock, use `python -m pip install '.[bedrock]'` in the install step. Pip handles the build dependencies declared in [pyproject.toml](pyproject.toml). On Windows, use `py -3` with a 3.11+ interpreter for the checkout commands and `.\.venv\Scripts\Activate.ps1` to activate the optional environment in PowerShell.

## Read the dashboard

- **Estimated cost** prices each recorded call using its model, endpoint, and token categories. **Total tokens** includes input, output, cache reads, and both cache-write durations. **Excl. reads** shows how much usage remains after removing cache reads.
- **Potential savings** reprices the same token counts under the policy trial. A flagged task keeps its subagents at their recorded models. An effort-only change leaves the estimate unchanged. The trial’s quality and actual future usage require a real comparison.
- **Review queue** shows requests whose model or effort exceeded the policy at the report’s confidence threshold. Select a request for its reasons and exact counts. Date filters select calls by UTC date. The task’s full main-thread configuration determines its verdict.

## Where the dollar estimates come from

**The default price table is [`ccmonitor/assets/pricing.json`](ccmonitor/assets/pricing.json).** It ships with the app and contains a dated snapshot of Anthropic list prices in USD per million tokens, with cache rates and endpoint multipliers. The app reads this file locally. It does not look up current prices or query your AWS bill. Token counts and model-fit flags are independent of prices.

To use your Bedrock rates or company discounts, copy the table to a private location and edit the relevant entries. A scan with `--cost` saves the effective rates in `usage.json`. The dashboard uses those rates for both the recorded calls and the policy trial, even if you later move or edit the price file. Treat that export as private when it includes negotiated rates.

```sh
python3 -m ccmonitor --since 30d --cost --pricing ~/private/bedrock-rates.json --out out/work
python3 -m ccmonitor dashboard --from out/work
```

Pass `--pricing FILE` to the dashboard to try a different table for that rendering. If an export has no saved rates, the dashboard uses your configured table or the bundled file.

If a model is missing from the table, its calls still count toward token usage. Their `usd` cells in `calls.csv` are blank. Dollar totals in `usage.json` include only priced calls, and `unpriced_models` lists the missing models and their call counts.

## Optional per-user defaults

Without a config file, scans use the local heuristic. To set personal defaults on macOS or Linux, create `~/.config/ccmonitor/config.toml` (or `$XDG_CONFIG_HOME/ccmonitor/config.toml` if set to an absolute path). On Windows, use `%APPDATA%\ccmonitor\config.toml`. You can also select a file with `--config PATH` on either command.

To make a private price table your default **and keep classification offline**, you only need one line:

```toml
pricing = "bedrock-rates.json"
```

Relative price paths start in the config file's directory. Scans still need `--cost` to export dollar estimates. To opt into sending classifiable tasks to Amazon Bedrock on ordinary scans, add these lines and use your normal AWS credential chain:

```toml
classifier = "bedrock"
classifier_model = "anthropic.claude-haiku-5-5"
```

The three supported keys are `pricing`, `classifier` (`heuristic`, `bedrock`, or `claude-cli`), and `classifier_model` for the selected provider. Keep credentials out of this file. Explicit flags override individual defaults. Switching providers uses the new provider's default model unless you also pass `--classifier-model`. Use `--classifier heuristic` for an offline scan that keeps your pricing, or `--no-config` to ignore the entire file. Run `python3 -m ccmonitor --dry-run` to preview a configured provider's workload locally. Dashboard generation always runs locally.

An unreadable or invalid config, an unknown key, or a missing explicit `--config` file stops the command with an error. ccmonitor only auto-loads defaults from the per-user location.

## Privacy and classification

To report a security issue confidentially, follow the [security policy](SECURITY.md).

[Network traffic and data handling](docs/network.md) lists inbound and outbound connections by mode, the exact classifier fields, and what stays in local reports and caches.

[How the classifier works and how it was tested](docs/classifier.md) explains task types, scope, follow-up routing, and the blind-label agreement behind the review queue.

| Mode | Where the data goes |
|---|---|
| Default (`heuristic`) | Parsing, task classification, and dashboard generation run locally. |
| `--classifier bedrock` | Sends bounded request and context excerpts to the selected model through Amazon Bedrock. Requires the optional SDK (`python3 -m pip install '.[bedrock]'`) and authorized AWS access. |
| `--classifier claude-cli` | Sends excerpts through the provider configured in the local Claude CLI. Confirm its provider before using it with work data. |

The optional classifiers can receive words the user pasted, the previous prompt, and part of the preceding assistant reply. A project filter selects records by directory. Text quoted inside an eligible record can still contain material from elsewhere. To preview the number of tasks and estimated classifier tokens without sending requests, use `--classifier bedrock --dry-run`.

Generated reports can contain request text, paths, session identifiers, and model choices. The standalone HTML embeds its data so it can open offline. Use the synthetic demo when sharing a screenshot or report publicly.

## Report files and checks

| File | Contents |
|---|---|
| `usage.json` | Aggregate usage, costs when requested, findings, and attribution diagnostics |
| `tasks.json` | Request excerpts, labels, confidence, configuration, verdicts, and task totals |
| `calls.csv` | Individual calls, token categories, task owner, and subagent indicator. An empty owner means unattributed. |
| `dashboard.html` | Interactive report generated from `tasks.json` and `calls.csv` |

Existing exports that predate the task-owner column need a fresh analyzer run before rendering. To run the offline tests, use `python3 -B -m unittest`. The [reconciliation script](scripts/reconcile.py) can also compare a session against an existing offline ccusage export.

For a browser check, generate the demo above and run `node tests/dashboard-browsers.cjs out/demo/dashboard.html` in a development environment with `playwright-core` and its matching Chromium, Firefox, and WebKit browsers installed. The [browser tests](tests/dashboard-browsers.cjs) open the local file and exercise the cost and token views, month-to-queue navigation, task details, and savings sort at phone, tablet, and desktop widths.

GitHub Actions runs the Python suite on Linux and Windows, builds a wheel from the source archive, and checks the installed CLI against the synthetic demo totals. Chromium runs on every pull request. Dashboard-related changes and manual CI runs also exercise Firefox and WebKit.

CI also scans Git history for credentials with Gitleaks on the GitHub runner. The scan runs after a push and redacts findings in the logs. Dependabot checks Python dependencies, GitHub Actions, the browser test driver, and the scanner image weekly.

Before pushing, run `python3 scripts/check_release.py` after staging your changes. It checks the Git index against the repository’s ignore rules and the audited orchard fixtures and public price table. An intentional fixture or pricing update requires reviewing the new content and updating its recorded Git blob ID in the script.
