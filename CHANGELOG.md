# Changelog

## Unreleased

- Expand **Local summary** on Overview to compare usage over time and find the largest
  pending saving. The task and its project appear together. Open the task to see why
  it was flagged or compare the proposed model and effort.
- Optionally add an [AI summary](docs/configuration.md#overview-summary) with Claude CLI
  or Amazon Bedrock. Preview the aggregate figures offline with `dashboard --preview-summary`.
  Trends, savings estimates and recommendations are calculated locally.

## [0.2.1](https://github.com/lilabrooks/claude-code-monitor/releases/tag/v0.2.1) · 2026-12-29

- When `ccmonitor report` finds no matching calls, it shows the active filters, explains
  that no dashboard was written and suggests how to check the date range or transcript
  folder. Any existing dashboard stays untouched.
- After `report --open` requests a browser launch, the CLI shows the saved dashboard path
  as a fallback. If the launch fails, the warning includes the path to open manually.
- The [first dashboard instructions](README.md#use-your-own-sessions) now cover older
  sessions and how to open a saved report.

## [0.2.0](https://github.com/lilabrooks/claude-code-monitor/releases/tag/v0.2.0) · 2026-12-29

The first GitHub release of Claude Code Monitor helps you find a promising task, try a
different model or reasoning effort, and record whether the change worked.

### Dashboard

- Explore seven sections in a GNOME-inspired layout with system, light and dark themes.
  Use the sidebar, keyboard navigation and contextual help on desktop or mobile.
- Compare projects, worktrees and directories. See which directories are selected and
  how their totals compare with the full group before applying changes.
- Open a project to see tasks ranked by potential savings, with the models and effort
  levels used and recommended for each task.
- Distinguish pending savings from historical estimates after a review. Record a trial
  and link follow-up work to see whether the new approach met your needs.

### Estimates and diagnostics

- Subscription mode shows token use alongside potential savings at API rates.
  These estimates cannot predict your subscription bill or remaining quota.
- When enough comparable earlier sessions exist, estimates include the potential
  reduction in output tokens from lowering effort. Task details separate that
  estimate from the model price difference.
- See the selected dates for partial months, inspect cache writes ranked by tokens
  and follow individual calls into context history.

### Installation and testing

- Install the [Python wheel](README.md#install-the-cli) with Python 3.11 or newer.
  Run `ccmonitor --version` to check the installed version.
- CI tests the installed dashboard in Chromium, Firefox and WebKit on dashboard changes.
  Synthetic reports cover sparse history, shared tasks, similar project names and pagination.
  Chromium also checks contrast, accessible names and keyboard navigation.

### Updating an existing report

Use **Recommendations → My reviews → Export reviews** to back up saved decisions.
Rebuild the dashboard from a compatible report directory with
`ccmonitor dashboard --from out/local`, substituting your report path.
Reopen the same HTML path in the same browser profile to retain local reviews.
Older reports that lack call ownership need a fresh scan.
