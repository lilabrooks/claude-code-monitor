# Claude Code Monitor

[![Release v0.2.1](docs/images/release.svg)](https://github.com/lilabrooks/claude-code-monitor/releases/tag/v0.2.1)
[![Python 3.11 or newer](docs/images/python-version.svg)](pyproject.toml)
[![MIT License](docs/images/license-mit.svg)](LICENSE)
[![CI on main](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/ci.yml)
[![CodeQL on main](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/lilabrooks/claude-code-monitor/actions/workflows/github-code-scanning/codeql)

**Understand where your Claude Code tokens go and where you could save.**

Claude Code Monitor turns your local session history into a searchable, GNOME-inspired
dashboard. Compare projects, trace a costly task to individual calls and estimate savings
from switching models or lowering reasoning effort. The default scan and dashboard work
offline without an account or API key.

[Open demo](https://lilabrooks.github.io/claude-code-monitor/) · [Install CLI](#install-the-cli) · [Scan your sessions](#use-your-own-sessions)

## What can I learn?

- [What changed since last month, and which task should I review first?](#read-the-overview-summary)
- [Which projects use the most tokens?](#compare-projects-and-days)
- [Which tasks could cost less with a different model or effort level?](#investigate-a-task)
- [Did a change save money while keeping the result acceptable?](docs/configuration.md#model-comparisons-and-personal-reviews)

**On a Claude subscription?** Choose **Reporting mode → Subscription** to see total tokens
and **Potential API savings** side by side. The estimate combines model price differences
with [possible reductions in output tokens](docs/configuration.md#estimating-savings-from-lower-effort)
when there is enough comparable history. It cannot predict your subscription bill or remaining quota.

## Try the demo

The online demo uses [synthetic transcripts](examples/demo/projects/orchard/) from an orchard project.
Start with **All dates** and **API cost**. Choose **Review 6 tasks** and open the frost-alarm
request to see how switching models could save **$155.66** at the same usage.

The screenshot shows **Local summary** expanded in a dashboard built from source.

![Orchard Overview shows $385.05 in potential savings across six tasks and links to the $155.66 estimate for Task 1](docs/images/demo-dashboard.png)

The demo covers **44,232,069 tokens** across January and February 2026. The **$495.14**
estimate includes cache reads and writes. The **$385.05** in potential savings assumes the
suggested models use the same tokens and cache as the originals. Actual usage and result
quality can change. [Inspect the largest saving](#investigate-a-task) to see how the comparison works.

Use the top-left button to show or hide the sidebar. Open **Appearance** with the half-filled
circle at the top right. **System** follows your device theme. Choose **Light** or **Dark**
to override it across all seven sections.

Hover over a **?**, focus it with Tab or tap it for a short explanation. Escape closes the help.
Open **Cost breakdown** to see where the tokens went.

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

## Install the CLI

To use `ccmonitor` without cloning the repository, download the
[v0.2.1 wheel](https://github.com/lilabrooks/claude-code-monitor/releases/download/v0.2.1/claude_code_monitor-0.2.1-py3-none-any.whl)
and open a terminal in the folder containing it. Use Python 3.11 or newer.

On macOS or Linux, create and activate a virtual environment.

```sh
python3 -m venv .venv
source .venv/bin/activate
```

On Windows, use `py -3 -m venv .venv` and `.\.venv\Scripts\Activate.ps1` in PowerShell.
Then install the downloaded wheel and check the version on any platform.

```sh
python -m pip install --no-index ./claude_code_monitor-0.2.1-py3-none-any.whl
ccmonitor --version
```

You should see `ccmonitor 0.2.1`. With the environment active, you can replace
`python3 -m ccmonitor` with `ccmonitor` in the examples below.
[See what's new in v0.2.1](CHANGELOG.md) or [install from source](docs/configuration.md).

## Use your own sessions

With the CLI installed or from the [repository root](#run-locally), scan the last 30 days of transcripts in
`~/.claude/projects`. This command classifies tasks locally and opens the report in
**Subscription** mode. The `--cost` flag saves the rates used for optional price comparisons.

```sh
python3 -m ccmonitor report \
  --classifier heuristic --since 30d \
  --cost --mode subscription \
  --out out/local --open
```

- **No calls matched?** The CLI lists the active filters and leaves any previous dashboard
  untouched. For older sessions, change `--since 30d` to `--since 90d` or remove it to scan
  all dates. If you expected recent activity, check `~/.claude/projects` or use
  `--projects-dir` to point to your transcripts.
- **Browser didn't open?** After a successful scan, open the path printed by the CLI
  (`out/local/dashboard.html` in this example). Omit `--open` to save the files without
  launching a browser. Run `report` again to include new calls.
- Use [`--project`](docs/configuration.md#select-projects) to scan one directory and its
  descendants. Within a report, [compare projects](#compare-projects-and-days) or switch
  [reporting modes](docs/configuration.md#reporting-modes-and-trends) without rescanning.

**Keep the report directory private.** The HTML includes project names and flagged request excerpts,
even when filters hide them. `--hide-project-names` replaces project labels with numbers, but
excerpts can still contain names. [Share counts only](#report-files-and-privacy) if someone needs totals.

### Quick terminal checks

These commands read local transcripts without classifying tasks or writing reports.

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

### Read the Overview summary

Use a [source checkout](#run-locally) for Overview summaries. The v0.2.1 wheel predates this feature.

Expand **Local summary** below the totals.

- **Trend** compares the latest active month with the previous month in **All dates**.
- **Usage** points to the project and task with the most tokens or highest estimated cost.
- **Recommendation** shows the largest pending saving. Select the task beside its project
  name to see why it was flagged. **Compare** opens the proposed model and effort for
  that task alone. Save a decision to move to the next task.

**Optional AI summary** adds a sentence about the types of work that used the most
tokens. Select a task type to explore matching tasks. The dashboard calculates trends
and savings and chooses the recommendation locally.

In this February example, **Task 13** used the most tokens. **Task 16** had the largest
potential saving. The screenshot uses synthetic orchard data and a sample AI response.

![Subscription summary in dark mode showing exploration at 49% of tokens and a $97.72 potential API saving for Task 16](docs/images/demo-ai-summary.png)

Preview the exact figures for the [local demo](#run-locally) without contacting a provider.

```sh
python3 -m ccmonitor dashboard --no-config --from out/demo \
  --summary-period 2026-02 --preview-summary
```

To generate commentary, choose Claude CLI or Amazon Bedrock in **Settings → Optional AI summary**.
The page prepares [commands to run in your terminal](docs/configuration.md#overview-summary).
Review [what the provider receives](docs/network.md#what-leaves-the-machine-during-an-overview-summary) first.

## Compare projects and days

1. Choose a **Period**. In **Subscription**, Overview shows the three projects with the largest
   potential API savings alongside their token and call counts. Select a row to open that project.
   The top three tasks show **Model used → Recommended** alongside potential savings.
   Each model’s effort level appears just below its name. **Incl. effort** marks savings
   based in part on earlier sessions. Select the lower-effort amount in Overview to see those tasks.
   Choose **View all tasks** to compare the whole project or select a task for the calculation.
2. Open **Projects** to compare every project. Clear **All projects** and check the ones you want.
   Check **Pending selection** at the bottom, then choose **Apply** to see their combined totals.
3. In **Trends → Projects & days**, select a day or session to see the tasks behind it.

The orchard demo has one project. This separate synthetic example combines `atlas` and `plugin`.

![Pending selection of atlas and plugin across seven directories](docs/images/demo-projects.png)

For finer control, open **Search and group projects** or select the project name above the report.
**Group by** switches between repositories, worktrees and directories. Search by name or use
**Show** to filter by status. To focus on just the matches, choose **Clear selection**, then
**Add matches**. Checking a filtered repository selects only matching directories. Choose
**Apply** to update the report. **Cancel** or Escape discards changes to the selection and grouping.

**Reset filters** keeps your selection. **Show all projects** restores all projects for the same dates.
Use **Saved groups** to reuse a selection in the same browser. A task that spans two selected
projects counts once in the combined total.

**Historical** means the directory was unavailable at scan time. It can still have recent calls.
**Unverified** means the scan couldn't confirm which Git repository owns the directory.
Choose **Unmapped** to find folders in either category without a manual assignment.
Use **Mappings** to [assign them to a project](docs/configuration.md#repository-worktree-and-directory-views).

## Investigate a task

**Tasks → All tasks** shows each task’s estimated savings, used and suggested models and
reasoning effort even when you sort by tokens or cost. Open **Filters** to narrow the results.
On a phone, choose **Show results** to close the filters and jump to the matching tasks.
**Next** and **Previous** move focus to the first task on the new page.

In the demo’s **API cost** view, choose **Review 6 tasks**. The queue starts with the largest
pending saving. Both **Overview** and **Recommendations** start with the same six pending
opportunities in a fresh report. To include the seventh active flag, choose **Exclude dismissed**.
Select the frost-alarm request. Of its **$179.23** estimated cost,
**$159.02** came from cache writes across 72 calls. Pricing those calls at Sonnet 5.5 rates
gives **$23.57**. A trial can tell you whether that model handles the task well.

![Orchard Task 1 shows why it was flagged and compares Opus 4.1 at $179.23 with a Sonnet 5.5 trial at $23.57](docs/images/demo-review-queue-detail.png)

- Open **Tasks → All tasks** to search by task number, ID or embedded request text.
  To search excerpts from unflagged tasks, rebuild the dashboard with `--include-requests`.
- **Efficiency → Context history** shows how prompts grew and where compactions occurred.
  [Cache diagnostics](docs/configuration.md#efficiency-diagnostics) estimate possible overlap.
  The counters cannot identify exactly which content was reused.
- In **Compare & review**, choose an alternative model and adjust **Extra main-thread usage**.
  Save **Try next time** to record a plan. You still choose the model in Claude Code.
  Overview keeps the original estimate and shows how much is still pending.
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
- Optional Overview summaries send aggregate figures. Project names, requests and review
  decisions stay local. Keep the cached response in `overview-summary.json` private.
- Optional [Claude CLI and Bedrock classification](docs/configuration.md#choose-a-classifier)
  can send excerpts to a provider. Check [what leaves your machine](docs/network.md) and use
  `--dry-run` to estimate request and token counts before sending anything.

## Help and contributing

[Configuration guide](docs/configuration.md) · [Report an issue](https://github.com/lilabrooks/claude-code-monitor/issues) · [Security reports](SECURITY.md) · [Contributor checks](CONTRIBUTING.md) · [MIT license](LICENSE)
