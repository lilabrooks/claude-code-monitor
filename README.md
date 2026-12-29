# Claude Code Monitor

[![CI](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml)
[![CodeQL](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/github-code-scanning/codeql)
[![Python 3.11 or newer](docs/images/python-version.svg)](pyproject.toml)
[![MIT License](docs/images/license-mit.svg)](LICENSE)

Claude Code Monitor turns local Claude Code transcripts into a searchable HTML dashboard.
See which projects use the most tokens, trace a costly task back to individual calls, and
compare model prices at the same usage. The default scan and dashboard work offline.

[Open the interactive demo](https://lilabrooks.github.io/claude-code-monitor/) · [Run locally](#run-locally) · [Use your own sessions](#use-your-own-sessions)

**On a Claude subscription?** Choose **Reporting mode → Subscription** for tokens, calls and
usage per task. Dollar figures estimate API costs at the selected rates. The monitor has no
access to your subscription payments, credit purchases or remaining quota.

## Try the demo

The online demo uses [synthetic transcripts](examples/demo/projects/orchard/) from an orchard project.
Start with **All dates** and **API cost**. You can explore the report without signing in.

![Orchard overview with 17 active tasks, 316 calls and cache writes as the largest estimated cost](docs/images/demo-dashboard.png)

The demo covers **44,232,069 tokens** across January and February 2026. The **$495.14**
estimate includes cache reads and writes. The **$385.05** in potential savings assumes the
suggested models use the same tokens and cache as the originals. Actual usage and result
quality can change. [Inspect the largest task](#investigate-a-task) to see how the comparison works.

### Run locally

You need **Python 3.11+** and a copy of this repository. The demo uses only the Python
standard library and runs without Claude Code or an account. If you have Git, clone the repository.

```sh
git clone https://github.com/lilabrooks/claude-code-monitor.git
cd claude-code-monitor
```

Run the examples from the folder containing `pyproject.toml`. In Windows PowerShell, use
`py -3` in place of `python3` and join continued lines by removing the trailing `\`.

```sh
python3 -m ccmonitor report --no-config \
  --projects-dir examples/demo/projects \
  --cost --out out/demo
```

Open `out/demo/dashboard.html` in a browser. The demo has fixed dates, so recent date filters
can return an empty view.

## Use your own sessions

From the [repository root](#run-locally), scan the last 30 days of transcripts in
`~/.claude/projects`. This command classifies tasks locally and opens the report in
**Subscription** mode. The `--cost` flag saves the rates used for optional price comparisons.

```sh
python3 -m ccmonitor report \
  --classifier heuristic --since 30d \
  --cost --mode subscription \
  --out out/local --open
```

- Omit `--open` to write the files without launching a browser. Reopen `out/local/dashboard.html`
  at any time. Run `report` again to include new calls.
- If no calls match, check the date range and transcript location. Use `--projects-dir` for
  another location or [`--project`](docs/configuration.md#select-projects) for one directory and its descendants.
- [Compare projects](#compare-projects-and-days) or switch [reporting modes](docs/configuration.md#reporting-modes-and-trends)
  without rescanning. You can also view API cost, Bedrock cost or usage per task.

**Keep the report directory private.** The HTML includes project names and flagged request excerpts,
even when filters hide them. `--hide-project-names` replaces project labels with numbers, but
excerpts can still contain names. [Share counts only](#report-files-and-privacy) if someone needs totals.

### Quick terminal checks

These commands read local transcripts without classifying tasks or writing reports.
If you [install the CLI](docs/configuration.md), you can use `ccmonitor` in place of `python3 -m ccmonitor`.

```sh
python3 -m ccmonitor today
python3 -m ccmonitor top --since 7d \
  --by tokens --limit 5
python3 -m ccmonitor compare --days 7
```

- `today` summarizes usage since midnight UTC.
- `top` lists the five busiest sessions by token count in this example. Use `--by cost` for estimated dollars.
- `compare` shows changes between the last seven UTC days, including today, and the preceding seven.
  To try it on the demo, append `--date 2026-02-20 --no-config --projects-dir examples/demo/projects`.

## Compare projects and days

1. Choose a **Report period**, then open **Projects**. **Repository** groups directories and linked
   Git worktrees. Expand a repository or change **Group by** to **Worktree** or **Directory**.
2. Search by name or use **Show** to find verified, unverified, historical or mapped directories.
   To see active directories, choose **Last 30 days** as the period and check **Calls in last 30 days**.
3. Check individual rows or choose **Add matches**. Checking a filtered repository selects only
   matching directories. **Done** closes the picker.
4. Open **Trends → Projects & days** to compare projects side by side.
   Select a day or session to see the tasks behind it.

The orchard demo has one project. This separate synthetic example combines the `dev` directory
from `atlas` with the `plugin` repository.

![Project picker showing two selected directories across two Git repositories with calls in February](docs/images/demo-projects.png)

Search and status filters narrow the list. Checked directories determine report totals.
**Reset filters** keeps your selection. **Show all projects** restores all projects for the same dates.
Use **Saved groups** to reuse a selection in the same browser. A task that spans two selected
projects counts once in the combined total.

**Historical** means the directory was unavailable at scan time. It can still have recent calls.
**Unverified** means the scan couldn't confirm which Git repository owns the directory.
Choose **Unmapped** to find folders in either category without a manual assignment.
Use **Mappings** to [assign them to a project](docs/configuration.md#repository-worktree-and-directory-views).

## Investigate a task

In the demo’s **API cost** view, choose **Exploration** for January 2026 under **Pending trials**.
Select the frost-alarm request in the review queue. Of its **$179.23** estimated cost,
**$159.02** came from cache writes across 72 calls. Pricing those calls at Sonnet 5.5 rates
gives **$23.57**. A trial can tell you whether that model handles the task well.

![Task 1 compares Opus 4.1 with a Sonnet 5.5 trial at $23.57 and breaks down usage by token type](docs/images/demo-review-queue-detail.png)

- Open **Tasks → All tasks** to search by task number, ID or embedded request text.
  To search excerpts from unflagged tasks, rebuild the dashboard with `--include-requests`.
- **Efficiency → Context history** shows how prompts grew and where compactions occurred.
  [Cache diagnostics](docs/configuration.md#efficiency-diagnostics) estimate possible overlap.
  The counters cannot identify exactly which content was reused.
- In **Compare & review**, choose an alternative model and adjust **Extra main-thread usage**.
  Save **Try next time** to record a plan. You still choose the model in Claude Code.
  After trying the change, rescan both tasks and open **Recommendations → My reviews** to
  [record the outcome](docs/configuration.md#model-comparisons-and-personal-reviews).
- **Trends → Monthly review** shows changes by task type. **Trial outcomes** shows whether a
  recorded change reduced estimated cost and delivered an acceptable result.

Treat flags as leads for investigation. In a [comparison with one reviewer](docs/classifier.md#default-heuristic-against-the-same-frozen-labels),
the default queue caught 9 of 14 flagged tasks in the random sample and 5 of 19 in the follow-up sample.
The confidence score applies to the task type. It does not predict whether a cheaper model will succeed.

## Report files and privacy

Keep the three data files from each scan together. `usage.json` holds the summary, `tasks.json`
contains labels and request excerpts, and `calls.csv` lists individual calls. You can rebuild
the HTML from these files without rescanning the transcripts.

```sh
python3 -m ccmonitor dashboard \
  --from out/local --mode subscription
```

- A scan with `--cost` saves the [effective rates](docs/configuration.md#use-your-own-rates) in
  `usage.json`, including custom prices. [Partial estimates](docs/configuration.md#partial-estimates)
  list excluded models and call counts. Token totals still include every call.
- Choose **Settings → Share counts only → Download aggregate.json** to export counts for the selected
  projects and UTC dates. Share only that file. It omits prompts, project names, IDs and prices.
  Months and usage volumes can still be sensitive. For a fresh counts-only scan from the CLI,
  use `report --aggregate-only` with a separate output directory.
- Decisions live in browser storage. [Export reviews](docs/configuration.md#saving-and-recovering-reviews)
  before moving the HTML, switching browsers or clearing browser data.
- Optional [Claude CLI and Bedrock classification](docs/configuration.md#choose-a-classifier)
  can send excerpts to a provider. Check [what leaves your machine](docs/network.md) and use
  `--dry-run` to estimate request and token counts before sending anything.

## Help and contributing

[Configuration guide](docs/configuration.md) · [Report an issue](https://github.com/lilabrooks/claude-code-monitor/issues) · [Security reports](SECURITY.md) · [Contributor checks](CONTRIBUTING.md) · [MIT license](LICENSE)
