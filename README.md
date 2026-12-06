# Claude Code Monitor

[![CI](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml)
[![CodeQL](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/github-code-scanning/codeql)
[![Python 3.11 or newer](docs/images/python-version.svg)](pyproject.toml)
[![MIT License](docs/images/license-mit.svg)](LICENSE)

A local CLI that reads Claude Code sessions and builds an HTML dashboard of token usage, cache reads and writes, and estimated cost by task over time. The default classifier, review queue, and dashboard run offline without a model account.

## Why I built this

If a routine lookup accounts for a big share of my Claude Code spend, I want to see what I asked for, how much context Claude reread from cache, and whether a cheaper model is worth trying next time.

## What the dashboard shows

- **Spend and cache.** Track tokens and estimated cost by month and task type, with separate counts for cache reads and writes. [PR 5](https://github.com/lilabrooks/claude-code-monitor/pull/5) adds attribution for queued prompts you send while Claude is still working.
- **[Context history](#context-history).** Follow input size from call to call in a main or subagent thread. See where the task changed and when Claude compacted the conversation.
- **[Review queue](#read-the-review-queue).** Read each flagged request, compare the model and effort used with the suggested alternative, and sort by estimated savings at the same token usage.
- **[Monthly review](#monthly-review).** Compare spending with the previous month and see which task types drove the change.

## Try the demo

[Open the interactive orchard demo](https://lilabrooks.github.io/claude-code-monitor/) to explore synthetic usage data in your browser.

From a clone or an extracted source archive, run these commands in the directory containing `pyproject.toml`. The [synthetic orchard demo](examples/demo/projects/orchard/) runs offline with Python 3.11+ and its standard library. You can try it without installing Claude Code or setting up an account.

```sh
python3 -m ccmonitor --no-config --projects-dir examples/demo/projects --cost --out out/demo
python3 -m ccmonitor dashboard --no-config --from out/demo
```

Open `out/demo/dashboard.html` in a browser. The 17 tasks used **44,232,069 tokens** across 316 model calls. The dashboard shows **$495.14 estimated cost** and **$385.05 potential savings**. The savings estimate prices the same tokens and cache usage at the suggested models’ rates. You’d need to try those models to see how well they do the work.

![Demo dashboard showing estimated cost, potential savings and token usage over two months](docs/images/demo-dashboard.png)

The dashboard opens in **Summary**. Select the January **Exploration** opportunity to open its filtered review queue in **Details**. **Back to summary** restores your report period and place on the page. The flagged task was a frost-alarm lookup. It used 10.27 million tokens across 72 model calls. Switching the main calls to the suggested Sonnet model would price that usage at **$23.57**, down from **$179.23**.

## Use your own sessions

This scans the last 30 days under `~/.claude/projects`. The explicit `heuristic` setting keeps classification local and honors your configured price table.

```sh
python3 -m ccmonitor --classifier heuristic --since 30d --cost --out out/local
python3 -m ccmonitor dashboard --from out/local
```

Open `out/local/dashboard.html`. Use `--projects-dir` for another transcript directory or `--project /absolute/path/to/repo` to select one project. Keep work and personal reports in separate output directories. The HTML embeds request text, including flagged tasks hidden by the current filters.

For optional model labels, choose how to reach Claude. Use `--classifier claude-cli` with your configured Claude Code CLI (including an eligible personal subscription), or `--classifier bedrock` for direct AWS access. Preview either with `--dry-run` before sending any excerpts. [Configuration and installation](docs/configuration.md) · [Network traffic and data handling](docs/network.md)

## Monthly review

In **Details**, open **Monthly review** to see which task types drove spend, how estimated cost per active task changed, and which policy trials have the largest potential savings. The current month compares matching calendar days in UTC. For a full baseline, scan from at least the start of the previous month. Select an opportunity to see its flagged tasks.

From **Summary**, select **Monthly summary and recommendations** to open the local review. Generating optional model commentary currently uses the Bedrock integration. Once saved, you can read it offline. [Preview the aggregates and generate a narrative](docs/configuration.md#monthly-review)

## Context history

In **Details**, open **Context history** and choose a session’s main thread or a worker. Each call shows its prompt size in tokens, including uncached input, cache reads, and cache writes. Task transitions mark the first observed call with a different owner. Recorded compactions show their trigger and any before/after counts in the transcript. In the demo, a manual compaction on February 1 takes the recorded context from 62,000 to 24,000 tokens.

The timeline is built locally. For an older export, rerun the scan and rebuild the dashboard to include thread and compaction records.

## Read the review queue

Select a flagged request to see why it was flagged, which model and effort it used, and what the policy suggests trying. Date filters select calls by UTC date. A suggested model change keeps subagents at their recorded rates. An effort-only change leaves estimated cost unchanged.

![Frost-alarm lookup flagged for using Opus 4.1. At the same usage, the Sonnet 5.5 trial costs an estimated $23.57 versus $179.23, a potential saving of $155.66.](docs/images/demo-review-queue-detail.png)

**How much confidence should I place in a flag?** The confidence score applies to the task type. It has not been calibrated as a probability of correctness. In a blind comparison on 48 tasks from previously unreviewed sessions, the earlier Haiku v4 classifier agreed with one reviewer’s model-fit verdict on 37 tasks. Against the same reviewer’s labels on that random pilot, the default local heuristic’s review queue caught 9 of the 14 tasks the reviewer would flag and raised 2 wrong flags. On a separate set of follow-up prompts it caught 5 of 19 and raised 4 wrong flags.

The local heuristic remains the default. The optional Haiku classifier uses the v5 prompt. On 12 fresh random development tasks, Haiku matched 11 task types and 4 scopes. None of the 12 warranted a queue flag, so this sample could not measure how often Haiku misses one. [Class, scope, and verdict results, including follow-ups](docs/classifier.md#how-it-was-tested)

## Prices and report files

**Dollar estimates use the [bundled local price table](ccmonitor/assets/pricing.json)**, a dated snapshot of Anthropic list prices. To use your own rates, pass `--pricing FILE` with `--cost` or set a [personal pricing default](docs/configuration.md#use-your-own-rates). Token counts come from the transcripts. **Total tokens** includes cache reads and both cache-write durations. **Excl. reads** omits cache reads.

| File | Contents |
|---|---|
| `usage.json` | Totals, findings, thread references, and recorded compactions. A scan with `--cost` also saves the effective price table, including negotiated rates. |
| `tasks.json` | Request excerpts, labels, confidence, model-fit verdicts, and task totals. |
| `calls.csv` | Per-call usage, thread reference, and task ownership. An empty owner means the call is unattributed. |
| `dashboard.html` | Standalone dashboard built from the task and call reports, using saved rates from `usage.json` when available. |

[Contributor checks](CONTRIBUTING.md) · [Report a security issue](SECURITY.md)
