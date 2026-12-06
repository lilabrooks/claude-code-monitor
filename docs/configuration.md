# Configuring Claude Code Monitor

The [demo](../README.md#try-the-demo) runs from the checkout. For the `ccmonitor` command on your path, install into a virtual environment. From the repository root on macOS or Linux, run:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
ccmonitor --help
```

On Windows, use `py -3` with Python 3.11+ to create the environment, then activate it in PowerShell with `.\.venv\Scripts\Activate.ps1`.

## Choose a classifier

| Setting | What it uses |
|---|---|
| `heuristic` (default) | Local request text and transcript activity. Requires only Python. |
| `claude-cli` | Runs the installed `claude -p` using its configured account and model access. If you sign in with an eligible personal Claude plan, requests use that plan’s limits. [Anthropic’s plan guidance](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan) |
| `bedrock` | Calls Bedrock directly. Install `python -m pip install '.[bedrock]'` in the virtual environment and configure approved AWS access. |

Preview either model classifier locally. This example uses the synthetic demo and reads no personal configuration.

```sh
python3 -m ccmonitor --no-config --projects-dir examples/demo/projects --classifier claude-cli --classifier-model haiku --dry-run
```

The monitor uses the connection you select. For company sessions governed by a Bedrock-only policy, keep the scan local or use an approved Bedrock route. The CLI uses its own configuration and inherits your environment. [Classifier payloads and destinations](network.md) · [Connecting another source of Anthropic models](../CONTRIBUTING.md#connecting-another-source-of-anthropic-models)

### Interpreting dry-run token estimates

The preview counts only uncached tasks selected for a request, after the task limit. It estimates payload input at four characters per token and lists the CLI input allowance separately. The ordinary CLI allowance comes from an earlier non-bare run (about 7,000 tokens per request). CLI settings and installed context can change this figure. Bedrock has no CLI allowance. Neither the character estimate nor the allowance is a meter reading.

For CLI `haiku` or `claude-haiku-5-5` with the current production prompt, low effort and ordinary (non-bare) mode, the output reference is **96 tokens per task plus 184 per request**. It includes thinking tokens. [Issue #30](https://github.com/lilabrooks/claude-code-monitor/issues/30) ran the same prompt and schema on first-party Claude Pro with CLI 2.1.332 in safe mode. The preview does not resolve model aliases or check login. Treat the reference as conditional on that model and route. Batches larger than the observed maximum of 16 are marked as extrapolations. Other models, backends, effort settings and bare mode use an uncalibrated fallback of 84 tokens per task (the old 2,100-token allowance at 25 tasks).

The output fit used the 12 random batches (48 tasks) and kept all 14 follow-up batches (42 tasks from separate sessions) for validation. On those held-out batches the reference estimated 6,608 output tokens against 7,996 observed. The previous flat estimate was 29,400. The revised-prompt arms, including the two measured Sonnet failures, used a different prompt and were excluded from the fit. The CLI reported input, cache-write and cache-read tokens without a separate meter for CLI overhead. These measurements do not establish a subscription quota or invoice amount.

## Use your own rates

Copy the [bundled price table](../ccmonitor/assets/pricing.json) to a private location and edit the relevant USD rates per million tokens, cache rates, and endpoint multipliers. The app reads the file locally. The dollar estimates depend on those rates; task labels and token counts come from the scan.

```sh
python3 -m ccmonitor --classifier heuristic --since 30d --cost --pricing ~/private/model-rates.json --out out/work
python3 -m ccmonitor dashboard --from out/work
```

A scan with `--cost` saves the effective rates in `usage.json`, including negotiated prices. The dashboard uses them for both actual and suggested models, even after the original file moves or changes. Pass `--pricing FILE` to the dashboard to reprice that rendering. For exports without saved rates, the dashboard uses your configured table or the bundled table.

A model missing from the table still contributes to token usage. Its `usd` cells in `calls.csv` are blank. Dollar totals in `usage.json` include only priced calls, and `unpriced_models` lists the affected models and call counts.

## Monthly review

The dashboard compares each month with the previous calendar month. For the month of the scan, it compares through the same UTC day number, capped at the length of the previous month. The last day can be incomplete. A task with calls in both periods counts once in each. A partial scan window or missing price limits the comparison. The review queue gives the evidence behind each proposed trial.

Inspect the exact monthly aggregates locally before requesting a narrative. This example uses February from the synthetic demo.

```sh
python3 -m ccmonitor dashboard --no-config --from out/demo --preview-month 2026-02
```

Monthly review and its preview work offline. Generating new model commentary currently uses direct Bedrock even when classification uses the Claude CLI. To add commentary to the HTML, install the optional Bedrock dependency with `python -m pip install '.[bedrock]'`, configure authorized AWS access, and set `MODEL_ID` to an approved model ID or inference profile. Run the command for the month you want to explain. You can pass `--aws-region REGION` explicitly.

```sh
python3 -m ccmonitor dashboard --from out/demo --summarize-month 2026-02 --summary-model "$MODEL_ID"
```

Open **Details → Monthly review** and select that month. The CLI saves the latest narrative for each month beside the reports in `monthly-review-YYYY-MM.json`. Ordinary dashboard builds embed matching saved text offline. Changed evidence or instructions invalidate the old text. Requesting another model or region generates a replacement. The narrative can suggest a trial. Actual savings and task quality require trying it. [Network traffic and data handling](network.md)

## Set personal defaults

| Platform | Config file |
|---|---|
| macOS or Linux | `~/.config/ccmonitor/config.toml`, or `$XDG_CONFIG_HOME/ccmonitor/config.toml` when that variable contains an absolute path |
| Windows | `%APPDATA%\ccmonitor\config.toml` |

To keep classification offline and use a private table by default, place this line in the config file. Relative price paths start in the config file’s directory.

```toml
pricing = "model-rates.json"
```

To use the signed-in Claude CLI on ordinary scans, add these lines. Eligible, uncached excerpts will go to the CLI’s configured destination.

```toml
classifier = "claude-cli"
classifier_model = "haiku"
```

For direct Bedrock access, use the following classifier settings instead. Set `classifier_model` to a model or inference profile your AWS account can invoke.

```toml
classifier = "bedrock"
classifier_model = "anthropic.claude-haiku-5-5"
```

The supported keys are `pricing`, `classifier`, and `classifier_model`. Credentials belong in the provider’s credential configuration.

Explicit CLI flags override individual defaults. Switching providers uses the new provider’s default model unless you supply `--classifier-model`. Use `--classifier heuristic` for an offline scan that keeps your pricing. Both the scan and the dashboard accept `--config PATH` to read a specific file or `--no-config` to ignore personal settings. A missing explicit config file, an unreadable or invalid file, or an unknown key stops the command with an error.

## Select projects

`--projects-dir` selects the transcript collection. Within that collection, `--project` selects a directory and its descendants by whole path components. A short selector that matches several roots requires a full path. For sharing or troubleshooting, use [synthetic demo data](../examples/demo/projects/orchard/).
