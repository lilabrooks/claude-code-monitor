# Contributor checks

Run commands from the repository root. The Python suite uses synthetic data and fake provider responses and runs offline:

```sh
python3 -B -m unittest
```

To compare token attribution with a saved offline ccusage export, see the [reconciliation script](scripts/reconcile.py). Exports that predate the task-owner column need a fresh scan before dashboard rendering.

## Connecting another source of Anthropic models

Attribution, task routing, the classifier prompt and schema, verdict policy, and dashboard stay in the monitor. The two built-in classifier backends handle authentication through their clients and translate one batch into a structured reply and usage. To add an access route for your deployment, start with the backends in [llm_classify.py](ccmonitor/llm_classify.py), register the choice in [config.py](ccmonitor/config.py), and select it in the [CLI](ccmonitor/__main__.py).

Keep the connection opt-in and load any extra dependency only when needed. Verify the request and reply mapping with a fake client, including a failed request that stays on the chosen route. Document where excerpts go in [Network traffic and data handling](docs/network.md). The default scan, dry run, and dashboard must still work offline.

## Review changes to model-fit verdicts

In the PR 5 review, the default heuristic changed queue membership for two of 1,461 billed tasks. One moved from `right-sized (low confidence)` at 0.30 to `over-provisioned` at 1.00. The other moved the opposite way, leaving the queue count unchanged. The separate model replay had **zero usable cache hits**, so its effect on verdicts was unmeasured. [Historical comparison](https://github.com/lilabrooks/claude-code-monitor/issues/10)

Use this checklist for PRs that could change attribution, routing or verdicts.

1. Run both revisions on the same frozen transcripts, project, date range and confidence threshold. Use separate output directories. Run the default heuristic explicitly with `--no-config --classifier heuristic`.
2. Pair billed rows from `tasks.json` by task identity. If a revision changed report IDs, use the session and prompt-record UUID in the local transcripts to verify a match. Count added, removed and unmatchable tasks separately. For each matched task whose verdict changed, record its old and new verdict and confidence. The dashboard flags a row when its verdict is exactly `over-provisioned`.
3. Report how many tasks **entered** and **left** the queue. Use anonymous aliases for changed tasks in public evidence. Keep prompts, session IDs and local report files private.
4. For a cached-model comparison, give each revision an identical copy of the saved cache with the same backend, model and settings. Use `--classifier-limit 0` for offline replay. Record the exact and payload hit counts from `usage.json` (`findings[0].classifier.cache_matches`) for each revision. Compare directly answered tasks with usable hits on **both** sides and report that paired count. Report inherited verdict changes separately. If there are no paired hits, mark the direct model effect **unmeasured**.

This synthetic example uses two matched task IDs. Run it with `python3 -B -m doctest CONTRIBUTING.md`.

```pycon
>>> before = {"A": "right-sized (low confidence)", "B": "over-provisioned"}
>>> after = {"A": "over-provisioned", "B": "right-sized (low confidence)"}
>>> def flagged(verdicts):
...     return {task for task, verdict in verdicts.items() if verdict == "over-provisioned"}
>>> len(flagged(before)), len(flagged(after))
(1, 1)
>>> sorted(flagged(after) - flagged(before)), sorted(flagged(before) - flagged(after))
(['A'], ['B'])

```

## Test the dashboard

Generate the [README demo](README.md#try-the-demo) first. With Node.js and npm installed, run these commands on macOS or Linux. The first two commands install the pinned test driver, axe-core and the matching Chromium browser.

```sh
npm ci --prefix ci --ignore-scripts --no-audit --no-fund
ci/node_modules/.bin/playwright-core install chromium
NODE_PATH="$PWD/ci/node_modules" node tests/dashboard-browsers.cjs out/demo/dashboard.html chromium
```

On a Linux runner that needs browser system libraries, use `install --with-deps chromium` in the second command. For a full browser run, install `chromium firefox webkit` and omit the final `chromium` argument from the test command. The [browser tests](tests/dashboard-browsers.cjs) cover cost and token views, queue navigation, task details, and savings sorting at four viewport widths.

In Chromium, the [accessibility checks](tests/dashboard-accessibility.cjs) visit all seven sections with Tab and Enter in light and dark mode at desktop and phone widths. They check keyboard focus, accessible names and text contrast. The tests inject axe-core locally. It never ships in the dashboard. Check new controls with a keyboard and screen reader as well.

Set `CCM_FAILURE_SCREENSHOTS=out/browser-failure` on the test command to save light and dark overviews at both widths if a browser check fails. The appearance, accessibility and viewport checks also capture the failing view when possible. CI uploads only the failure PNGs from its synthetic run and keeps them for seven days. Use the synthetic demo for screenshots. A real report can reveal private requests, project names and prices.

[Generated cases](tests/test_dashboard_datasets.py) exercise a quiet first scan, identical requests across six regional projects, 11 flagged requests in four similarly named projects and two full pages of 20 review candidates. The [browser checks](tests/dashboard-datasets.cjs) build those reports from temporary transcripts with the offline classifier. They check the names actually visible on narrow screens, exact selections after removing a project, filter counts and keyboard focus after paging or dismissal.

The [scope checks](tests/dashboard-scope.cjs) cover shared tasks, subagent calls, activity without a task, missing prices, effort estimates and the last pending dismissal. The [repository checks](tests/dashboard-repositories.cjs) compare partial directory selections against whole worktrees and repositories. Run the Python suite for the separate no-matching-calls case.

## Before pushing

After staging your changes in Git, run:

```sh
python3 scripts/check_release.py
```

The check compares the Git index with the repository’s ignore rules and the audited orchard fixtures and public price table. For an intentional fixture or pricing change, review the new content before updating its recorded Git blob ID in the script.

GitHub Actions runs Python tests on Linux and Windows. The package job runs `python scripts/check_release.py --dist dist` to check that the source archive includes the test suite and its helpers and that the wheel includes the dashboard assets. It installs the wheel outside the checkout, verifies the orchard totals and passes the generated HTML to the browser job.

Chromium runs on every pull request. Dashboard and packaging changes and manual CI runs also exercise Firefox and WebKit. Only runs on `main` can publish the orchard demo to Pages. Gitleaks scans Git history on the runner and redacts findings in its logs. Dependabot checks Python dependencies, GitHub Actions, the browser test dependencies and the scanner image weekly.

[CodeQL](.github/workflows/codeql.yml) scans GitHub Actions, JavaScript/TypeScript and Python on every pull request to `main`, every push to `main` and Saturdays at 04:21 UTC. To verify Dependabot coverage, check the first commit of a dependency update before pushing any changes. The CodeQL run should show `dependabot[bot]` as the triggering actor and all three analyses should upload results.
