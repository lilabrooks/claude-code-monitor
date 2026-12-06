# Contributor checks

Run commands from the repository root. The Python suite uses synthetic data and fake provider responses and runs offline:

```sh
python3 -B -m unittest
```

To compare token attribution with a saved offline ccusage export, see the [reconciliation script](scripts/reconcile.py). Exports that predate the task-owner column need a fresh scan before dashboard rendering.

## Test the dashboard

Generate the [README demo](README.md#try-the-demo) first. With Node.js and npm installed, run these commands on macOS or Linux. The first two commands install the pinned test driver and its matching Chromium browser.

```sh
npm ci --prefix ci --ignore-scripts --no-audit --no-fund
ci/node_modules/.bin/playwright-core install chromium
NODE_PATH="$PWD/ci/node_modules" node tests/dashboard-browsers.cjs out/demo/dashboard.html chromium
```

On a Linux runner that needs browser system libraries, use `install --with-deps chromium` in the second command. For a full browser run, install `chromium firefox webkit` and omit the final `chromium` argument from the test command. The [browser tests](tests/dashboard-browsers.cjs) cover cost and token views, queue navigation, task details, and savings sorting at four viewport widths.

## Before pushing

After staging your changes in Git, run:

```sh
python3 scripts/check_release.py
```

The check compares the Git index with the repository’s ignore rules and the audited orchard fixtures and public price table. For an intentional fixture or pricing change, review the new content before updating its recorded Git blob ID in the script.

GitHub Actions tests Python on Linux and Windows, builds a wheel from the source archive, and runs the installed CLI against the demo totals. Chromium runs on every pull request. Dashboard-related changes and manual CI runs also exercise Firefox and WebKit. Gitleaks scans Git history on the runner and redacts findings in its logs. Dependabot checks Python dependencies, GitHub Actions, the browser driver, and the scanner image weekly.
