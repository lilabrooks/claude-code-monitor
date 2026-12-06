# Configuring Claude Code Monitor

The [demo](../README.md#try-the-demo) runs from the checkout. For the `ccmonitor` command on your path, install into a virtual environment. From the repository root on macOS or Linux, run:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
ccmonitor --help
```

On Windows, use `py -3` with Python 3.11+ to create the environment, then activate it in PowerShell with `.\.venv\Scripts\Activate.ps1`. For direct Bedrock classification, use `python -m pip install '.[bedrock]'` in the install step and configure authorized AWS access. The `claude-cli` backend requires a configured Claude CLI.

## Use your own rates

Copy the [bundled price table](../ccmonitor/assets/pricing.json) to a private location and edit the relevant USD rates per million tokens, cache rates, and endpoint multipliers. The app reads the file locally. The dollar estimates depend on those rates; task labels and token counts come from the scan.

```sh
python3 -m ccmonitor --classifier heuristic --since 30d --cost --pricing ~/private/bedrock-rates.json --out out/work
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

To add an interpretation to the HTML, install the optional Bedrock dependency with `python -m pip install '.[bedrock]'`, configure authorized AWS access, and set `MODEL_ID` to an approved model ID or inference profile. Run the command for the month you want to explain. You can pass `--aws-region REGION` explicitly.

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
pricing = "bedrock-rates.json"
```

To opt into sending eligible, uncached task excerpts to Bedrock on ordinary scans, add the following settings. Set `classifier_model` to a model or inference profile your AWS account can invoke.

```toml
classifier = "bedrock"
classifier_model = "anthropic.claude-haiku-5-5"
```

The supported keys are `pricing`, `classifier`, and `classifier_model`. The classifier choices are `heuristic` (default), `bedrock`, and `claude-cli`. Credentials belong in the provider’s credential configuration. For a Bedrock workload preview without submitting requests, run `python3 -m ccmonitor --classifier bedrock --dry-run`. [Classifier payloads and destinations](network.md)

Explicit CLI flags override individual defaults. Switching providers uses the new provider’s default model unless you supply `--classifier-model`. Use `--classifier heuristic` for an offline scan that keeps your pricing. Both the scan and the dashboard accept `--config PATH` to read a specific file or `--no-config` to ignore personal settings. A missing explicit config file, an unreadable or invalid file, or an unknown key stops the command with an error.

## Select projects

`--projects-dir` selects the transcript collection. Within that collection, `--project` selects a directory and its descendants by whole path components. A short selector that matches several roots requires a full path. For sharing or troubleshooting, use [synthetic demo data](../examples/demo/projects/orchard/).
