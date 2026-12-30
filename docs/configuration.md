# Configuring Claude Code Monitor

The [demo](../README.md#try-the-demo) runs from the checkout. You can [install the release wheel](../README.md#install-the-cli) or install from source. For a source install on macOS or Linux, run the following from the repository root.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
ccmonitor --version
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

A new `report` without `--cost` saves a fingerprint of the effective table. A rebuild that would silently change those rates stops and asks for an explicit `--pricing FILE`. The dashboard identifies the rate source in Settings and warns about unsaved local rates. Generated commands run with `--no-config`. Replace `PRICE_FILE` when shown. Leave `--expect-pricing` intact to verify a matching rate table.

The bundled regional multiplier applies to identifiable Claude 4.5 and later regional profiles outside GovCloud. Older regional profiles, unsupported versions and GovCloud profiles need an explicit regional rate. A saved or custom `endpoint_multiplier.regional` takes precedence. Explicit fast-mode calls are excluded from price estimates because the monitor has no provider-specific fast rate. Calls without a speed marker use standard rates.

Keep `usage.json`, `tasks.json` and `calls.csv` from the same scan. The dashboard compares the exact task file with the checksum in `usage.json` before rendering, previewing or contacting Bedrock. Older reports without this checksum show an unverified warning.

A model missing from the table still contributes to token usage. Its `usd` cells in `calls.csv` are blank. Dollar totals in `usage.json` include only priced calls, and `unpriced_models` lists the affected models and call counts.

### Partial estimates

The dashboard lists missing model IDs and excluded call counts for the current selection. A **Partial** label means the amount covers only calls with known prices. Token and activity counts include every call in the selection.

- **Estimated cost** includes each priced call, even if other calls in the same task or on the same day have no price.
- **Potential savings** and the percentage use a common set of calls. Each needs a recorded price and prices for all applicable policy options. A missing proposal rate excludes the call from savings only. The warning counts a call with no recorded price once, even if its proposal price is also missing. Unchanged calls, including workers, contribute their known cost to the baseline and zero savings.
- **Unavailable** means no calls can be priced for that estimate. A published zero rate counts as a price. If every flagged main call lacks a comparison, savings stay unavailable even when other costs are known.

For example, if $80 of a $100 priced total can be compared and its trial costs $60, the dashboard shows $20 in potential savings, or 25% of the $80 matched cost. Cost changes between periods require complete pricing. A daily or session alert can still fire when the priced calls alone meet the limit. Only fully priced sessions enter the high-cost comparison.

To fill a gap, add the model to a local price table and rebuild with `ccmonitor dashboard --from out/work --pricing PATH`. This overrides the saved rates for the new HTML. The model list in the warning stays local when you request optional monthly commentary.

## Dashboard settings

The sidebar lists the seven sections. Use the button at the top left to collapse it for more table space. On smaller screens the same button opens a drawer. Choose a section or press Escape to close the drawer.

Select the half-filled circle at the top right or open **Settings → Appearance**. **System** follows changes to your device’s colour scheme. **Light** and **Dark** stay fixed. The browser saves your choice locally when it can. Browsers may keep separate preferences for each local HTML file. Changing appearance keeps your project selection, dates and report data intact.

**Overview** shows the estimated cost and potential savings for the selected projects and period. When a reviewed task contributes to the estimate, the caption shows the amount still pending or **No pending savings**. Select the reviewed task count to open **My reviews**.

**Review tasks** opens the suggestions that make up the pending amount. These are unreviewed tasks that meet your confidence filter and have positive savings at the low end of the range. The button counts each matching task once. When none qualify, use **Explore tasks**.

In **Subscription**, potential API savings appear beside total tokens. The percentage uses the estimated API cost shown beneath the saving. If coverage is partial, it uses only the matched calls. These estimates cannot predict your subscription bill or quota. In **Per task**, expand **Potential API savings** for the price comparison.

Hover over a **?**, tap it or focus it with Tab for help. Press Escape to close the explanation. Open **Cost breakdown** or **Token breakdown** for cache reads, writes and other usage.

All sections share the project selection and report period, with a separate calendar selector in Monthly review. **Overview** keeps your selected dates. **Back to overview** restores the dates and scroll position from when you opened another section and keeps the current project selection. **What stands out** ranks observed activity by estimated cost, or by tokens in usage modes and when prices are missing. The same calls can appear in several findings. Use each link to check the underlying evidence. If the largest attributable task falls outside the top three, a separate link opens it. Overview also links to triggered limits and limits that missing rates make uncertain.

**Recommendations → Review queue** starts with **Pending savings** unless you have saved another default. The count shows how many active flags have pending savings. **Exclude dismissed** shows every active flag, including tasks with limited history, under the same filters. Each request shows its project, task number and task type. Choose **More columns** for the date, label source and reason for the suggestion.

After a decision removes the current task, closing it returns you to the next available request. If the page empties, the queue returns to the preceding page. If the last pending suggestion disappears, **Show all active flags** lets you inspect the remaining flags.

In **Tasks → All tasks**, savings and review status stay visible for every sort order. **Filters** combines custom dates, task type, source, model, effort and usage limits. The number in parentheses counts active fields in the panel, with the date range counted once. The result count updates as you filter. On a phone, select **Show 20 results** (or your current count) to jump to the list with the filters still applied. Use **Clear filters** to start over. Open the help next to the task count to see which request excerpts the file contains.

When rates are missing, expand the pricing notice to see the excluded calls and affected models. Token counts still include every call. The rate notice also identifies a price table that differs from the scan.

**Settings** lets you select a default review queue and narrow existing flags with a minimum class confidence. Open **Model limits and confidence** for the policy table. It displays standard tier and effort ceilings by task type and scope. Scan verdicts and original estimates stay intact. To change the threshold used for classification, run a fresh scan with the desired `--min-confidence` value. The dashboard reports the scan threshold when the export contains it.

Under **Pricing, privacy and rebuilding the report**, enter your report directory, optional price table and available models. Choose which excerpts and project names to include, then copy the generated command into a POSIX shell. It reads existing report files and writes `configured.html` alongside them. The browser does not run the command. Existing HTML keeps its embedded data, so check which file you are sharing.

**Project directory names** is on by default. Tasks and Trends show short directory, repository and worktree names when available. Duplicate labels use additional components or numbers. Numbers follow the order projects first appear in the report and stay fixed as you filter. A missing name falls back to a number. Clear the checkbox or use `--hide-project-names` with `report` or `dashboard` to use numbered labels throughout. A scan made with `report --hide-project-names` keeps numbered labels when rebuilt. Pass `dashboard --include-project-names` to show names again. Request excerpts for unflagged tasks still require `--include-requests`.

## Reporting modes and trends

Use the **Reporting mode** selector or pass `--mode` to `report` or `dashboard`. A command-line choice sets the initial view. Otherwise the dashboard uses the last choice saved in this browser for the report collection, with API cost as the default. Changing modes does not change pricing, classifier settings or which calls were recorded.

| Mode | Main measures |
|---|---|
| `api` | Estimated cost, potential savings and token volume |
| `subscription` | Total tokens and potential API savings. The estimate cannot predict your subscription bill or quota. The highest-usage task is linked below Projects. |
| `bedrock` | Total estimated cost across all calls and subtotals for identifiable regional and global profiles. Unlabeled calls remain in the total. Use `--pricing` for effective rates and endpoint multipliers. |
| `task` | Tokens per active task and per task explicitly marked complete in **Compare & review**. Remove a mark with **Undo task completion**. |

### Repository, worktree and directory views

During a full scan the monitor asks local Git for the checkout root and common Git directory of each distinct recorded working directory that still exists. A missing Git executable or failed lookup leaves that directory unverified. A rebuild uses the scan’s saved evidence. Older exports without this evidence continue to work at directory level. Run a fresh scan to populate the repository view.

| Group by | What belongs together |
|---|---|
| **Repository** (default) | All checkouts sharing one local Git common directory, plus your explicit assignments. Separate clones and nested repositories stay distinct. |
| **Worktree** | Each checkout and its own directories. A linked worktree has its own row. Manual assignments cannot establish worktree membership. |
| **Directory** | Each distinct recorded working directory. Labels show the repository, linked checkout where applicable, and a short distinguishing suffix. |

Open **Projects** to compare groups for the selected period. Clear **All projects**, check several groups and choose **Apply** to combine them. **Cancel** restores the last applied selection. To choose individual directories, open **Search and group projects** or select the project name at the top. While the picker is open, its **Apply** button controls the selection. **Cancel** or Escape returns you to your previous choices.

**Pending selection** appears when the checked directories differ from the selection in the report header. If you choose two directories in a six-directory repository, the row shows **2 of 6 directories selected** with their combined totals. **Full group for comparison** shows all six, including those two. **Open** follows the selected subset. The order of projects still uses the full groups so rows stay in place as you select them.

In **Subscription**, Overview, Projects and Trends put the highest potential API savings first. For a range, the lower estimate determines the order. Token volume breaks ties. **Partial** covers calls with matching prices. **Unavailable** means the report cannot calculate savings. API cost and Bedrock rank projects by estimated cost. Per task ranks them by tokens.

Open one project to see up to three tasks ranked by potential savings. **View all tasks** opens the full list in **Highest savings** order, using the low end of each range and then token count. Estimates include reviewed tasks and cover only calls in the selected project and dates. In Subscription and Per task, the comparison uses API rates.

**Model used → Recommended** pairs each main model with the policy suggestion behind the estimate. The smaller line below each model shows its reasoning effort. If the selected calls used several levels, the row lists them together. **Effort unrecorded** means the calls did not specify a level.

If the suggested model or effort varies by task size, the row lists each option. **No suggestion** means the policy proposed no trial. **Subagent only** means the selection contains no main calls to reprice. Open the task to see which model ran in the selection and which ran the main task. If a filter excludes the main calls, **Compare & review** offers to widen the projects, dates or both.

Choose **Group by** in the picker or Trends. The browser remembers the view for this collection. Expand a group using the arrow beside its name. Checking a group selects its member directories. A partly checked group reflects an exact subset. Switching views keeps that subset, and a shared task counts once within each combined selection. The CLI `--project` option continues to match a directory and its descendants.

Use **Show** in the picker to narrow the directory list. **All statuses** is the default.

- **Git verified** means Git identified a repository at scan time.
- **Unverified** means Git ownership could not be confirmed. Older reports without repository information also use this label.
- **Historical** means the folder was unavailable at scan time. A recorded parent can help identify it. The folder may still have recent calls.
- **Unmapped** includes historical and unverified directories without an active manual assignment. **Manually mapped** shows directories with an active assignment. A mapped directory keeps its original scan status.

In **Settings → Project mappings → Review or change mappings**, choose the directory and an existing Git repository, another folder or a new custom label. Multiple assignments can share the same target. Remove a mapping to undo it. If a target disappears, the directory stays separate. Verified Git ownership on a later scan takes precedence. Mappings affect Repository view and leave the selected calls and review identities intact.

With a date range selected, check **Calls in this period** (labeled with your chosen dates) to show only directories with calls in that UTC window. The monthly review uses its own calendar month. The list checks the full scan, including worker calls and projects outside your current selection. The checkbox disappears for **All dates**.

Search by displayed name, numbered label or status. Search ignores case. Combine search with **Show** and activity to narrow the list. A count such as **2/7** beside a group means two of its seven directories match. Checking that group affects just those two. Press Enter in search to toggle the first result or use **Add matches** to add all results. The picker starts with **All projects** checked when the report covers all projects. Clear that checkbox or use **Clear selection** before adding just the matches. Select at least one project to enable **Apply**.

Changing list filters keeps your selections and reports how many selected directories are hidden. **Reset filters** restores the full list. **Apply** updates the report. **Cancel** or Escape discards uncommitted picker changes. Remove a project with **×**, or use **Show all projects** to return to the full report for the same dates. On small screens, long names use distinct abbreviations. The picker lists full names.

Under **Saved groups**, name the checked projects and choose **Save selection**. To reuse the group, select it and choose **Load**, check the selection and choose **Apply**. The date range stays the same. If projects are missing, the dashboard shows how many before you decide whether to apply the available subset. If none remain, **Load** is disabled. The saved membership stays intact.

Saved groups store the exact checked directories, including when a repository gains new folders later. Groups use directory identifiers scoped to the review collection, so changes to project numbers or duplicate names do not change membership. The browser stores the group name you enter and opaque identifiers. Use the same browser and dashboard location to reopen them. Review backups exclude groups. If browser storage is blocked, changes last only until the tab closes or reloads.

The dashboard groups calls by their recorded directory, including worker and unattributed calls. Usage, costs, price warnings and policy savings use only matching calls. Task classifications and saved decisions still apply to the whole request. A worker's cost stays fixed in a policy trial, so a project containing only that task's workers gets no savings from changing the main model.

In **Trends → Projects & days**, compare costs, potential savings and usage for each selected project. A shared task may have several possible model changes. The dashboard applies each candidate to all its selected calls before calculating the savings range. The combined range can therefore differ from the sum of the individual ranges.

Select a project name in the table to focus the dashboard on that project. Select its name again to see all projects. Open **Cache & model details** to see the model mix and cache cost. Model mix counts calls. Cache cost includes reads and both write durations. A session or day opens **All tasks** with matching filters. Filtering changes the view only. The HTML and review backups still contain data from the full report and review collection.

An active task has at least one attributed call in that group. Unattributed calls contribute to total cost and usage and stay outside per-task averages. A completed task counts only when every call in the task is present in the scan and the selected group. A task spanning two projects or UTC months can count as active in both, and counts once in the overall active total. The aggregate export uses the same active-task definition.

Shortcuts end on the UTC scan date. Use the date and **1 day**, **7 days** or **30 days** controls to compare any historical window with the preceding window of the same length. A window ending on the scan day compares through the same time on both final days. Partial scan coverage, empty windows, missing prices or zero baselines can prevent a percentage comparison. Daily bars show active days. The report only knows about available transcripts.

In **Activity by month**, a partial month shows the dates included in the total. Select a month to open **Monthly review**, which uses its own calendar dates.

Under **Settings → Local spending alerts**, enter daily or session limits in USD. The dashboard flags estimates at or above the chosen amount for the selected projects combined over the chosen dates. Clear a field to disable that limit. Separate high-cost flags identify sessions above twice the median estimated session cost when at least three sessions have prices and the median is positive. These flags are prompts for investigation. Session length and task complexity vary.

### Estimating savings from lower effort

Select **Includes … from lower effort** in Overview to find tasks with an estimate. The **Includes effort estimate** filter includes reviewed tasks and respects the queue’s minimum confidence. The task list marks these amounts **Incl. effort**. Open a task to see separate amounts for model pricing and lower effort, the estimated output reduction and the number of earlier sessions at each level.

The estimate uses only the local report. It compares complete tasks of the same type and size on the **suggested model**, across projects. A task needs one recorded model and effort level throughout its main calls. The comparison excludes the current session and any task with calls on or after the UTC day the request began. Each effort level needs at least five distinct earlier sessions. The report calculates average output tokens per main call for each task, then takes the median within each session and level.

For a conservative comparison, the report removes the highest session value at the original effort and the lowest at the suggested effort, then compares the two medians. The estimated reduction per call is the smaller of that gap and the task’s own excess above the lower-effort median. Only positive differences count. The dashboard scales each main call’s output proportionally, rounds down to whole tokens and prices the reduction at that call’s suggested output rate. Model savings already reflect the original output at the suggested price, so the reduction counts once. Project and date filters select only their share of the result. They leave the historical comparison unchanged.

For effort-only suggestions, **Limited history** means the report lacks enough comparable sessions or complete information. **No clear drop** means the comparison shows no reliable reduction or the task already used little output. When a model change is also possible, the dashboard still shows its price difference. Missing prices or ambiguous trial settings prevent an effort estimate.

These are observed differences between tasks. Difficulty can vary within a size, especially when the scan infers size from calls, edits and subagent activity. The estimate keeps input, cache use, call count and worker usage fixed. It cannot predict quality, extra attempts or actual savings. Recorded usage, saved monthly comparisons and manual **Compare & review** scenarios retain their original usage assumptions.

## Model comparisons and personal reviews

**Compare & review** offers every model in the effective price table by default. To limit the alternatives, repeat `--available-model` with the exact model IDs you can use. The list controls the interactive comparison. The policy trial still uses its own tier ceilings and examples. The dashboard does not query a provider for model access or supported effort levels.

```sh
python3 -m ccmonitor dashboard --from out/work --pricing ~/private/model-rates.json \
  --available-model claude-opus-5-5 --available-model claude-sonnet-5-5
```

**Fixed usage** shows the price at the recorded token counts. Lowering effort alone leaves this price unchanged. **Based on history** estimates how much the original recommendation could cost if output falls as it did on comparable tasks. If you change the model, effort or extra usage, **Original recommendation only** identifies the estimate that still belongs to the original suggestion.

The fixed-usage table reprices each selected main-thread call with a known recorded rate on its original endpoint using its context size, cache buckets and output tokens. Choosing a single model applies it to every such call, including calls already below a policy ceiling. **Keep recorded models** preserves the original mix. A missing rate for a selected alternative makes that scenario unavailable.

The scenario adds the selected percentage of the main-thread estimate and keeps worker cost fixed. The break-even percentage is the recorded main-thread cost divided by the alternative main-thread cost, minus one, expressed as a percentage. This assumes more calls in the same proportions. Longer individual calls could cross a pricing threshold, and actual cache behavior can change.

The task heading identifies the project in the current selection. A **+1 more** label means the selected calls span two projects. **Save decision** applies to the entire task across projects and dates. For a shared task, check the scope beside the save button. Dismissing the task in one project marks it **Dismissed** in the others. Each project keeps its historical estimate. Use **Clear decision** to undo the dismissal.

**My reviews** filters by the original task’s call dates. **Record outcome** lists strictly later requests with calls in the selected projects, with the same type first. Each original task can have one editable outcome. The outcome keeps the plan saved at the time, even if you change the decision later. The comparison uses both tasks’ calls in the selected projects across all dates, including workers, at the current report rates.

Use **Linked follow-up work → Add request** to include each corrective request made after the attempt. The combined estimate counts each call once within that attempt. Missing rates or tasks outside the selection can make the total partial or unavailable. Retry and correction counts alone cannot identify the cost of unlinked work. Shared links are marked because the same request can appear in several comparisons.

**Trends → Trial outcomes** offers **Review a task** before you have saved any reviews in the selected period. Once you have reviews, use **Open my reviews** and **Record outcome** to link a later attempt. Each linked pair counts separately. The three measures answer different questions.

- **Acceptable, cheaper and no follow-up** counts successes among verified trials. Both tasks must be whole, fully priced and include main calls. The saved plan must change the model for at least one baseline main call. Every later main call must match the planned model and effort. Keeping recorded effort requires a single known baseline effort. Success requires lower cost, explicit acceptance, zero retries and corrections, no linked follow-ups and an explicit **No** to escalation. Unknown answers stay in the denominator. A dash means no verified trials.
- **Marked acceptable** counts your affirmative answers across all displayed pairs.
- **Lower estimated cost** compares whole, fully priced pairs with main calls, regardless of the plan or result. It excludes subsequent follow-up costs. Task complexity can vary, so a difference alone cannot establish the effect of a model change.

### Saving and recovering reviews

For persistence, rebuild at the same HTML path and open it in the same browser profile. File storage varies by browser. A fresh scan matches reviews by prompt record within the same resolved transcript directory, project root and entrypoint filter. Equivalent CLI project selectors share a collection. All-project scans remain separate. Changing dashboard filters, dates or task numbers leaves the collection unchanged. Older exports and records without prompt IDs can lose a match when identifiers change.

**Export reviews** downloads a private version 2 JSON backup of all valid reviews in the collection, including tasks outside the current scan. **Import reviews** accepts versions 1 and 2, restores missing records and keeps existing decisions and outcomes. Version 1 outcomes start without linked follow-ups. If browser storage is unavailable or unreadable, export before closing or reloading the tab.

An older project selector could have referred to a different directory. Check the matching tasks in the preview before choosing **Merge into this collection**. A confirmed merge from previous browser storage also copies display preferences if the current collection has none. Reload to apply them. The previous collection stays intact.

If a record fails validation, **My reviews** shows its row number and reason. The first valid review for each key is kept. Before replacing damaged browser data, the dashboard saves a separate local copy of the original. **Download private original** includes skipped records and any unrecognized fields. Handle it as sensitive data. For imported files, retain the source file. Its original download is available only in the current tab.

## Efficiency diagnostics

Project filters use each compaction, error or large tool result’s own recorded directory, even when a thread spans several projects. A note counts events omitted because their project is unknown, including events in older exports without project identifiers. Choose **Show all projects** to include those events and events from directories without model calls. Checking every project leaves the filter active.

Use **Efficiency → Diagnostics** to inspect the selected UTC dates across every task type and label source. The cost breakdown uses each priced call’s endpoint, model and context size. If a price is missing, the warning lists excluded calls. Unknown cache-write durations appear separately in diagnostics. For prices and the exported token buckets, the scanner assigns unallocated tokens to the 5-minute bucket. In `calls.csv`, `cache_write_unknown` is a subset of `cache_write_5m`. A response gap can suggest possible overlap but cannot establish expiry or recoverable cost.

- **Largest cache writes by tokens.** Calls appear in order of write token count. The largest write can cost less than a smaller one because rates vary by model and cache duration. With the default threshold, a call with at least 20,000 write tokens is a possible rebuild if it has a previous call and reads fewer tokens than it writes. The upper bound is the smaller of its writes and the preceding call’s combined cache reads and writes. The preceding call can be outside the date selection. A model switch can coincide with a write without causing it.
- **Context.** Growth compares the first observed prompt with the peak in each selected thread. Startup counts only main threads whose first recorded call is in the selection. The CLI estimates a baseline by capping each prompt at the first prompt’s size, including the first call. Recorded compactions show before and after counts when available.
- **Tool results.** The scan records result sizes of at least 10,000 estimated tokens. The dashboard multiplies each size by later calls on that thread in the selected period through the next compaction. This assumes the result stayed in context. A link to the next call identifies where to look, without assigning the result to that call’s task.
- **Reliability.** API error timestamps belong to threads. A response stopped at `max_tokens` belongs to its call. Neither event proves a retry or a failed task.

The new diagnostic columns and timestamps require a fresh scan. Older reports with call ownership still support task exploration and cost breakdowns. Reports without thread references cannot jump to context history.

## Overview summary

Expand **Local summary** on Overview to see the trend, the leading project and task,
and the largest pending saving for your selection. The local summary works offline.
AI generation is off by default.

To add a short description of which types of work used the most tokens, use **Settings → Optional AI summary**
or the commands below from a current source checkout. The settings page prepares commands
for your terminal. They check the rates and the summary input against the open report.
Check the [aggregate payload and provider route](network.md#what-leaves-the-machine-during-an-overview-summary)
before sending. Provider usage can count toward a plan or incur charges.

First, preview the data locally. This reads the saved scan without running a classifier.

```sh
python3 -m ccmonitor dashboard --no-config --from out/local --preview-summary
```

Choose **one** provider. Claude CLI uses the installed `claude` command, its current
credentials and the `haiku` model alias unless you pass `--summary-model`.

```sh
python3 -m ccmonitor dashboard --no-config --from out/local \
  --ai-summary claude-cli --output out/local/overview.html
```

For direct Bedrock, install `python -m pip install '.[bedrock]'`, configure AWS access
and set `MODEL_ID` to an approved model that supports structured JSON output.
You can add `--aws-region REGION`.

```sh
python3 -m ccmonitor dashboard --no-config --from out/local \
  --ai-summary bedrock --summary-model "$MODEL_ID" --output out/local/overview.html
```

Open `out/local/overview.html`. To generate a summary during a new scan instead, add the
same provider flags to `report`. Classification is a separate choice. Use `--no-config`
and `--classifier heuristic` to keep task classification local.

- **Dates.** By default, usage covers all dates in the scan. The trend compares the most
  recent active calendar month with the preceding month using the UTC windows described
  below. Add `--summary-period 2026-02` to both preview and generation for one month.
  A missing or clipped comparison produces a local note.
- **Filters.** The AI text applies to all projects in that saved scan for the requested
  period. Changing the scope shows fresh local figures. Returning restores the AI text.
  To summarize a single project, scan it with `report --project` into a separate directory.
- **Usage.** Select the leading project to focus on it. The summary uses tokens in
  Subscription and Per task modes and estimated cost in API cost and Bedrock cost modes when prices
  are complete. It omits the project name for ties, incomplete attribution or a single
  project. Task types in the AI description link to matching tasks for the same dates.
  Their percentages always show shares of tokens.
- **Recommendation.** Overview shows the first task in **Recommendations → Pending savings**
  when sorted by **Highest savings**. Ranges rank by their lower estimate. The project
  name identifies where the task ran. The trial and savings estimate apply to that task
  alone at the report's rates. They cannot predict your subscription bill.
  Select the task to see the recorded settings, proposed trial and reasons for the flag.
  The task details also link to [Claude Code's model and effort guide](https://code.claude.com/docs/en/best-practices#change-the-model-and-effort).
  **Compare** opens the trial in **Compare & review**. For multiple possible settings
  or partial pricing, **View estimate** opens the breakdown. Saving a decision or
  changing the confidence threshold updates the recommendation locally.
- **Reuse.** Repeat the same command to reuse the latest successful summary in
  `overview-summary.json`. Changes to the aggregate input, provider, requested model,
  region, instructions or response schema invalidate the match. Omit `--ai-summary`
  to build a local-only Overview. Provider failures fall back to the local summary.

## Monthly review

With a project filter active, the local monthly explanation and comparisons cover the selected projects together. Choose **Show all projects** to see saved Bedrock commentary and commands for the full report.

The dashboard compares each month with the previous calendar month. For the month of the scan, it compares through the same UTC day number, capped at the length of the previous month. The last day can be incomplete. A task with calls in both periods counts once in each. A partial scan window or missing price limits the comparison. The review queue gives the evidence behind each proposed trial.

The header switches to **Review month (UTC)** here. Changing it leaves your earlier date selection intact. Pending trials use the same confidence and decision filters as the linked queue. The monthly totals and optional commentary use the original scan flags. A worker-only month retains its costs and contributes no main-model trial.

Inspect the exact monthly aggregates locally before requesting a narrative. The dashboard’s commands check both the rate table and the monthly figures with `--expect-pricing` and `--expect-month`. If either check fails, verify the report directory and rate file and generate a fresh preview. The summary command keeps the dashboard’s privacy and comparison options and writes a separate monthly HTML file. This example uses February from the synthetic demo.

```sh
python3 -m ccmonitor dashboard --no-config --from out/demo --preview-month 2026-02
```

The monthly explanation uses local aggregates, including the largest task-type change when coverage permits. It works offline even when the report has no saved model commentary. The separate Monthly review commentary uses direct Bedrock. To add commentary to the HTML, install the optional Bedrock dependency with `python -m pip install '.[bedrock]'`, configure authorized AWS access, and set `MODEL_ID` to an approved model ID or inference profile. Run the command for the month you want to explain. You can pass `--aws-region REGION` explicitly.

```sh
python3 -m ccmonitor dashboard --no-config --from out/demo --output out/demo/monthly-2026-02.html --summarize-month 2026-02 --summary-model "$MODEL_ID"
```

Open **Trends → Monthly review** and select that month. The CLI saves the latest narrative for each month beside the reports in `monthly-review-YYYY-MM.json`. Ordinary dashboard builds embed matching saved text offline. Changed evidence or instructions invalidate the old text. Requesting another model or region generates a replacement. The narrative can suggest a trial. Actual savings and task quality require trying it. [Network traffic and data handling](network.md)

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
