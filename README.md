# Claude Code Monitor

[![CI](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml)
[![CodeQL](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/github-code-scanning/codeql)
[![Python 3.11 or newer](docs/images/python-version.svg)](pyproject.toml)
[![MIT License](docs/images/license-mit.svg)](LICENSE)

A local CLI that reads Claude Code sessions and builds an HTML dashboard of token usage, cache reads and writes, and estimated cost by task over time. The default classifier, review queue, and dashboard run offline without a model account.

## Why I built this

If a routine lookup accounts for a big share of my Claude Code spend, I want to see what I asked for, how much context Claude reread from cache, and whether a cheaper model is worth trying next time.

## What the dashboard shows

| Section | What you can do |
|---|---|
| **Overview** | Check totals and changes, then open the evidence behind up to three findings ranked by estimated cost or token volume. Groups can overlap. |
| **[Tasks](#investigate-a-task)** | Search and filter all requests, including unflagged work. Compare task types, inspect individual calls and see what each token category cost. |
| **[Efficiency](#context-history)** | Check cache writes, context growth, startup prompts, tools, workers, errors and truncated responses. Follow a thread through compactions in Context history. |
| **[Recommendations](#read-the-review-queue)** | Compare models, save decisions and [record outcomes](#compare-models-and-record-a-trial). |
| **[Trends](#compare-projects-and-days)** | Compare projects and periods, open the [monthly review](#monthly-review) and revisit trial outcomes. |
| **[Settings](docs/configuration.md#dashboard-settings)** | Set spending alerts and queue preferences, inspect policy ceilings and build a command to change rates or privacy options. |

## Try the demo

[Open the interactive orchard demo](https://lilabrooks.github.io/claude-code-monitor/) to explore synthetic usage data in your browser.

From a clone or an extracted source archive, run this command in the directory containing `pyproject.toml`. The [synthetic orchard demo](examples/demo/projects/orchard/) runs offline with Python 3.11+ and its standard library. You can try it without installing Claude Code or setting up an account.

```sh
python3 -m ccmonitor report --no-config --projects-dir examples/demo/projects --cost --out out/demo
```

Open `out/demo/dashboard.html` in a browser. The 17 tasks used **44,232,069 tokens** across 316 model calls. The dashboard shows **$495.14 estimated cost** and **$385.05 potential savings**. The savings estimate prices the same tokens and cache usage at the suggested models’ rates. You’d need to try those models to see how well they do the work.

![Demo dashboard showing estimated cost, potential savings and token usage over two months](docs/images/demo-dashboard.png)

The dashboard opens in **Overview**. Select the January **Exploration** opportunity to open its filtered review queue in **Recommendations**. **Back to overview** restores your report period and place on the page. The flagged task was a frost-alarm lookup. It used 10.27 million tokens across 72 model calls. Switching the main calls to the suggested Sonnet model would price that usage at **$23.57**, down from **$179.23**.

## Use your own sessions

This scans the last 30 days under `~/.claude/projects`. The explicit `heuristic` setting keeps classification local and honors your configured price table.

```sh
python3 -m ccmonitor report --classifier heuristic --since 30d --cost --out out/local --open
```

The command builds and opens `out/local/dashboard.html`. Omit `--open` to only write files. Use `--projects-dir` for another transcript directory or `--project /absolute/path/to/repo` to select one project. Keep work and personal reports in separate output directories. The HTML embeds request text, including flagged tasks hidden by the current filters.

For optional model labels, choose how to reach Claude. Use `--classifier claude-cli` with your configured Claude Code CLI (including an eligible personal subscription), or `--classifier bedrock` for direct AWS access. Preview either with `--dry-run` before sending any excerpts. [Configuration and installation](docs/configuration.md) · [Network traffic and data handling](docs/network.md)

### Quick checks from the terminal

After installation, `ccmonitor` also works in place of `python3 -m ccmonitor`. These summaries read local transcripts without writing a report or running a classifier.

```sh
python3 -m ccmonitor today
python3 -m ccmonitor top --since 7d --by cost --limit 5
python3 -m ccmonitor compare --days 7
python3 -m ccmonitor compare --days 30 --date 2026-02-20 --no-config --projects-dir examples/demo/projects
```

`today` and `compare` use UTC days. Pass `--date YYYY-MM-DD` to choose a historical end day. A comparison ending today cuts both final days at the same UTC time. `top` ranks sessions by estimated cost or tokens. The original scan command and `dashboard --from DIR` still work separately.

Missing rates leave token counts intact. The CLI lists the excluded models and call counts and marks partial estimates and cost rankings. A percentage change in cost requires full pricing for both periods.

### Share usage counts

For the open report, choose **Settings → Share counts only**. Check the projects, UTC dates and call count, then choose **Download aggregate.json**. The download covers all task types and label sources for that selection. The HTML still contains the original report.

A CLI export rescans the requested source. This example covers only the synthetic demo. For a private scan, supply the intended `--projects-dir`, dates, `--project` and `--entrypoint`. One CLI project root includes subdirectories, so it can cover more than the dashboard selection.

```sh
python3 -m ccmonitor report --no-config --projects-dir examples/demo/projects --aggregate-only --out out/share
```

Share only `out/share/aggregate.json`. It contains total and monthly usage counts. It omits prompts, project names, session and task IDs, model names, prices and costs. Months and usage volumes can still be sensitive. Existing files in the output directory remain in place.

## Compare projects and days

Open **Projects** at the top of the dashboard. **Repository** groups directories and linked Git worktrees by default. Expand a row to choose a single directory, or change **Group by** to **Worktree** or **Directory**. The same switch appears above the comparison table in Trends. Switching views keeps the same calls selected.

Search for a name like `dev` to see its context, such as `orchard › dev`. For folders Git cannot verify, use **Projects → Mappings** to assign a repository, group with another folder or create a custom label. Historical folders stay separate until you assign them.

Use **Show** to narrow the list by Git status or manual assignment. For example, select **Last 30 days** as the report period, then open **Projects**, choose **Unmapped** and check **Calls in last 30 days** to find recently used folders that still need attribution. **Historical** means the folder was unavailable at scan time. It can still have recent calls.

Search by name and check one or more projects to see their combined usage, estimated cost and potential savings. **Add matches** adds all matching directories to your selection. With filters on, checking a repository includes only its matching directories. **Reset filters** shows the full list and keeps your selections. Totals update as you select. Choose **Done** to close the list.

Your selection follows you across sections. Select **×** beside a project to remove it or **Show all projects** to restore the full report for the same dates. A shared task counts once in the combined total, with only the selected projects’ calls.

To reuse a selection, open **Projects → Saved groups**, enter a name and choose **Save selection**. Choose the group and select **Apply** to compare it over the current dates. Groups stay in this browser. If a later scan lacks some projects, check the warning before applying the available subset.

In **Trends → Projects & days**, compare the selected projects side by side. Select a project name to focus the dashboard on that project. [Project filters and counting rules](docs/configuration.md#reporting-modes-and-trends)

In **Overview**, choose **Compare projects & days**. The demo has one project. Select **7 days** with the date set to February 20 to compare February 14–20 with February 7–13. Select a day or session to find the matching tasks. Set USD limits in **Settings → Local spending alerts** to highlight days and sessions that meet them.

**Today**, **Last 7 days** and **Last 30 days** end on the UTC scan date. Refresh a snapshot by running `report` again. For a full comparison of two 30-day periods, include at least 60 days in the scan. The dashboard labels missing or partial coverage.

Use **Reporting mode** to lead with API cost, subscription usage, Bedrock endpoint estimates or tokens per task. In **Per task**, use **Compare & review → Mark task complete** to track completed work separately. The monitor has no subscription quota data. [Reporting modes and counting rules](docs/configuration.md#reporting-modes-and-trends)

## Investigate a task

Choose **Tasks → All tasks**. The list ranks tasks by estimated cost and groups calls without a known owner in a separate row. Search by task number, ID or embedded request text. **More filters** includes session, model, effort, thread, review status, cost, call count, cache usage and class confidence. The call filters must match the same call. Each matching row includes the task’s usage within the selected projects and UTC dates, including workers. The class confidence score is uncalibrated.

Select a task to compare uncached input, both cache-write durations, reads and output in tokens and estimated USD. In the demo, cache writes account for $159.02 of the frost-alarm lookup’s $179.23. Rank its largest calls by total cost, tokens, cache-write tokens or cache-write cost. Select **Context** to jump to that call, then select a task number to inspect it.

The dashboard shows short names with repository or recorded parent context when available. Duplicate names get a distinguishing component or number. Calls with no recorded directory get a numbered label. Use `--hide-project-names` with `report` or `dashboard` for numbered labels throughout.

The dashboard embeds request excerpts for flagged tasks by default. To include available excerpts for all tasks, save a separate private dashboard.

```sh
python3 -m ccmonitor dashboard --from out/local --include-requests --output out/local/private.html
```

**Efficiency** covers calls in the selected projects and dates, including unattributed work. Expand each finding to see its evidence and up to five examples. Possible cache overlap is an upper bound. Startup prompt sizes include the initial request, and the counters cannot identify which baseline content was read from cache. Large tool results use estimated sizes and later calls through the next compaction. These measures can overlap. [How to interpret diagnostics](docs/configuration.md#efficiency-diagnostics)

Rebuild the dashboard from existing reports for task exploration. Run a new scan first for the complete set of efficiency diagnostics.

## Monthly review

Open **Trends → Monthly review** to see which task types drove spend, how estimated cost per active task changed, and which policy trials have the largest potential savings. The header switches to a calendar month in UTC. The current month compares matching calendar days and identifies an incomplete scan day. For a full baseline, scan from at least the start of the previous month. Select an opportunity to see its flagged tasks.

The dashboard writes the monthly explanation locally from recorded aggregates. It marks insufficient coverage and missing rates. Generating optional model commentary currently uses the Bedrock integration. Once saved, you can read it offline. [Preview the aggregates and generate a narrative](docs/configuration.md#monthly-review)

## Context history

Open **Efficiency → Context history** and choose a session’s main thread or a worker. Each call shows its prompt size in tokens, including uncached input, cache reads, and cache writes. Task transitions mark the first observed call with a different owner. Recorded compactions show their trigger and any before/after counts in the transcript. In the demo, a manual compaction on February 1 takes the recorded context from 62,000 to 24,000 tokens.

The timeline is built locally. For an older export, rerun the scan and rebuild the dashboard to include thread and compaction records.

## Read the review queue

**Pending trials** on Overview and Monthly review opens unreviewed requests with a positive estimate and a main call in the selected projects and dates. Each link respects your confidence filter. Dismissing a task or saving a plan removes it from the pending list. The policy estimate still includes it. Use **Reviews** in the queue to inspect planned, dismissed, corrected, effort-only and unpriced tasks or potential increases.

Select a flagged request to see why it was flagged, which model and effort it used, and what the policy suggests trying. Date filters select calls by UTC date. A suggested model change keeps subagents at their recorded rates. An effort-only change leaves estimated cost unchanged.

![Frost-alarm lookup flagged for using Opus 4.1. At the same usage, the Sonnet 5.5 trial costs an estimated $23.57 versus $179.23, a potential saving of $155.66.](docs/images/demo-review-queue-detail.png)

**How much confidence should I place in a flag?** The confidence score applies to the task type. It has not been calibrated as a probability of correctness. In a blind comparison on 48 tasks from previously unreviewed sessions, the earlier Haiku v4 classifier agreed with one reviewer’s model-fit verdict on 37 tasks. Against the same reviewer’s labels on that random pilot, the default local heuristic’s review queue caught 9 of the 14 tasks the reviewer would flag and raised 2 wrong flags. On a separate set of follow-up prompts it caught 5 of 19 and raised 4 wrong flags.

The local heuristic remains the default. The optional Haiku classifier uses the v5 prompt. On 12 fresh random development tasks, Haiku matched 11 task types and 4 scopes. None of the 12 warranted a queue flag, so this sample could not measure how often Haiku misses one. [Class, scope, and verdict results, including follow-ups](docs/classifier.md#how-it-was-tested)

## Compare models and record a trial

1. Open a task in **Review queue** or **All tasks** and choose **Compare & review**. In the demo, the January frost-alarm lookup comes to $47.14 on Opus 5.5 or $23.57 on Sonnet 5.5 at the recorded usage. Set **Extra main-thread usage** to see how much more work the lower price could cover. The break-even point assumes the same mix of calls. Changing effort alone has no dollar effect in this calculation.
2. Save **Try next time** with the model, effort and usage you plan to try. You can also keep the current settings, correct the task type for your own records or dismiss the flag. These choices leave Claude Code settings, classifier labels and historical policy estimates unchanged. To restore a dismissed task, open it in **Recommendations → My reviews** and clear the decision.
3. After trying the change, scan again with both requests in the report. In **My reviews → Trials to follow up**, select **Record outcome** and choose a comparable later task. Check its settings and estimated cost. Record retries, corrections, escalation, quality and whether you accepted the result. Use **Add request** to include the cost of any further work needed to finish the task.

**Trends → Trial outcomes** shows how often a verified model change cost less and delivered an acceptable result without retries, corrections, linked follow-ups or escalation. You can inspect excluded pairs and raw cost differences separately. Dates select baseline activity. Pairs appear under the later request’s month. Differences in task complexity can also affect cost.

Reviews live in browser storage. Use **Export reviews** before moving the HTML file, changing browsers or clearing browser data. If storage is blocked, export before closing the tab. If the dashboard skips damaged records, **Download private original** preserves them separately. [Model choices, pricing and review backups](docs/configuration.md#model-comparisons-and-personal-reviews)

## Prices and report files

**Dollar estimates use the [bundled local price table](ccmonitor/assets/pricing.json)**, a dated snapshot of Anthropic list prices. To use your own rates, pass `--pricing FILE` with `--cost` or set a [personal pricing default](docs/configuration.md#use-your-own-rates). Token counts come from the transcripts. **Total tokens** includes cache reads and both cache-write durations. **Excl. reads** omits cache reads.

The bundled table includes standard Sonnet 5.6 rates. The policy still uses Sonnet 5.5 for its mid-tier example. A saved price table stays in effect until you explicitly override it. [Rebuilds and pricing checks](docs/configuration.md#use-your-own-rates)

When prices are missing, the dashboard marks affected estimates **Partial** and lists excluded models and call counts for the selection. Cost includes every priced call. Savings compare the same calls at recorded and proposed rates. Token totals still include every call. [How partial estimates work](docs/configuration.md#partial-estimates)

| File | Contents |
|---|---|
| `usage.json` | Totals, findings, Git grouping metadata, thread references, recorded compactions, local daily totals (`by_day`) and UTC daily totals (`by_day_utc`). A scan with `--cost` also saves the effective price table, including negotiated rates. |
| `tasks.json` | Request excerpts, labels, confidence, model-fit verdicts, and task totals. |
| `calls.csv` | Per-call usage, thread reference, and task ownership. An empty owner means the call is unattributed. |
| `dashboard.html` | Standalone dashboard built from the task and call reports, using saved rates from `usage.json` when available. |

[Contributor checks](CONTRIBUTING.md) · [Report a security issue](SECURITY.md)
