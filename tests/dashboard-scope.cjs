// Follow a task across projects and UTC months from transcript to offline download.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

module.exports = async function checkScope(browser, file) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ccmonitor-scope-'));
  const context = await browser.newContext({ viewport: {width: 360, height: 800} });
  try {
    execFileSync('python3', ['-B', '-S', '-c',
      'import sys; from tests.test_report_integrity import generate, Path; generate(Path(sys.argv[1]))', dir],
      { cwd: path.join(__dirname, '..') });
    const expected = JSON.parse(fs.readFileSync(path.join(dir, 'aggregate.json')));
    await context.route(/^https?:/i, route => route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const click = selector => page.click(selector);
    const text = selector => page.innerText(selector);
    const period = value => page.selectOption('#period', value);
    const project = async name => {
      await click('#project');
      await page.getByRole('checkbox', {name, exact:true}).check();
      await click('#projectDone');
    };
    const download = async () => {
      const ready = page.waitForEvent('download');
      await click('#downloadCounts');
      const file = await ready;
      assert.equal(file.suggestedFilename(), 'aggregate.json');
      const data = fs.readFileSync(await file.path(), 'utf8');
      assert.doesNotMatch(data, /alpha|beta|gamma|private|unpriced|claude-|cost|model|price|prompt|request|session|\//i);
      const result = JSON.parse(data);
      assert.deepEqual(Object.keys(result).sort(), Object.keys(expected).sort());
      assert.deepEqual(Object.keys(result.totals).sort(), Object.keys(expected.totals).sort());
      assert.deepEqual(Object.keys(result.totals.tokens).sort(), Object.keys(expected.totals.tokens).sort());
      return result;
    };
    await page.goto(pathToFileURL(path.join(dir, 'dashboard.html')).href);
    await click('#settingsTab');
    assert.deepEqual(await download(), expected);
    await project('alpha');
    assert.match(await text('#shareScope'), /alpha.*1 call.*100,000 tokens/);
    const one = await download();
    assert.equal(one.totals.calls, 1);
    assert.equal(one.totals.total_tokens, 100000);
    assert.deepEqual(one.months_utc, {'2026-01':one.totals});
    await period('2026-02');
    const empty = await download();
    assert.equal(empty.totals.calls, 0);
    assert.deepEqual(empty.months_utc, {});
    await project('beta');
    const worker = await download();
    assert.deepEqual(worker.totals, expected.months_utc['2026-02']);
    await period('all');
    const combined = await download();
    assert.deepEqual(combined.months_utc, {'2026-01': one.totals, '2026-02': worker.totals});
    assert.equal(combined.totals.active_tasks, 1);
    assert.equal(combined.totals.attributed_tokens, 100070);
    await click('#allProjects');
    assert.deepEqual(await download(), expected);

    await click('.thresholds summary');
    await page.fill('#dayLimit', '1');
    await click('#limitForm [type=submit]');
    await click('#summaryTab');
    assert.match(await text('#overviewAlert'), /1 uncertain/);
    await click('#overviewAlert');
    assert.match(await text('#limitAlert'), /1 uncertain/);
    await click('#back');
    await project('alpha');
    assert.ok(await page.isHidden('#overviewAlert'));
    await project('beta');
    await period('2026-02');
    assert.equal(await page.locator('#opps button').count(), 0);
    await click('#recommendationsTab');
    assert.equal(await page.locator('#rows .inspect').count(), 0);
    await click('#tasksTab');
    await click('#explorerRows .inspect');
    assert.match(await text('#detailBody'), /Worker calls only/);
    assert.doesNotMatch(await text('#detailBody'), /Policy trial/);
    assert.match(await text('#detailBody'), /Duration unverified for 3 write tokens/);
    assert.match(await text('#detailBody'), /5-min cache writes\s+2\s/);
    assert.match(await text('#detailBody'), /1-hour cache writes\s+11\s/);
    await click('#close');
    await click('#trendsTab');
    await click('[data-pane="monthly"]');
    assert.ok(await page.isHidden('#period'));
    assert.ok(await page.isVisible('#reviewMonth'));
    assert.equal(await page.inputValue('#reviewMonth'), '2026-02');
    assert.deepEqual(await page.evaluate(() => monthlyReviews['2026-02'].current.totals),
      await page.evaluate(() => reportMonths['2026-02'].current.totals));
    assert.equal(await page.locator('#monthTrials button').count(), 0);
    await page.selectOption('#reviewMonth', '2026-01');
    await click('#monthTrials button');
    assert.equal(await page.inputValue('#queueVisibility'), 'opportunities');
    assert.equal(await page.locator('#rows .inspect').count(), 1);
    await click('#rows .inspect');
    await click('[data-task-view="comparePanel"]');
    await page.selectOption('#decision', 'dismiss');
    await click('#decisionForm [type=submit]');
    await click('#close');
    await click('#back');
    assert.equal(await page.inputValue('#period'), '2026-02');
    await period('all');
    assert.equal(await page.locator('#opps button').count(), 0);
    assert.match(await text('#metrics'), /\$0\.20/);
    await click('#trendsTab');
    await click('[data-pane="monthly"]');
    await page.selectOption('#reviewMonth', '2026-01');
    assert.equal(await page.locator('#monthTrials button').count(), 0);
    await click('#recommendationsTab');
    await page.selectOption('#queueVisibility', 'dismissed');
    assert.equal(await page.locator('#rows .inspect').count(), 1);

    // The report period must survive opening and changing a calendar review.
    await page.goto(pathToFileURL(path.resolve(file)).href);
    assert.ok(await page.isHidden('#overviewAlert'));
    await click('#trendsTab');
    await page.fill('#trendEnd', '2026-02-02');
    await click('[data-span="7"]');
    await click('#summaryTab');
    assert.equal(await page.inputValue('#period'), 'custom');
    await click('#openMonthlySummary');
    assert.match(await text('#monthlyDates'), /2026-02-01 through 2026-02-28/);
    assert.doesNotMatch(await text('#modeNote'), /2026-01-27/);
    await page.selectOption('#reviewMonth', '2026-01');
    await click('#back');
    assert.equal(await page.inputValue('#period'), 'custom');
    assert.match(await text('#modeNote'), /2026-01-27 through 2026-02-02/);
    await period('all');
    await click('#settingsTab');
    await click('.thresholds summary');
    await page.fill('#dayLimit', '100');
    await click('#limitForm [type=submit]');
    await click('#summaryTab');
    assert.ok(await page.isVisible('#overviewAlert'));
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await click('#overviewAlert');
    assert.match(await text('#limitAlert'), /at or above \$100/);
    await click('#back');
    // Force three overlapping diagnostic findings to outrank the largest request.
    await page.evaluate(() => {
      for (const call of allCalls) { call.session_start = true; call.model_switch = true; }
      render();
    });
    assert.equal(await page.locator('#findings [data-task]').count(), 0);
    await click('#largestTask');
    assert.match(await text('#detailTitle'), /Task 1/);
    await click('#close');
    await page.selectOption('#reportMode', 'subscription');
    assert.match(await text('#largestTask'), /tokens/);

    // A negotiated table can make a policy suggestion more expensive.
    // Exercise generated commands using the CLI parser, without invoking a shell.
    const root = path.join(__dirname, '..');
    const python = (...args) => execFileSync('python3', ['-B', '-S', ...args], {cwd:root, encoding:'utf8'});
    python('-c', [
      'import json,sys',
      'from pathlib import Path',
      'from ccmonitor.pricing import PriceBook',
      'from ccmonitor.__main__ import main',
      'root = Path(sys.argv[1])',
      'table = PriceBook().table()',
      'table["models"]["claude-sonnet-5-5"]["input"] = 9',
      '(root/"rates.json").write_text(json.dumps(table))',
      'sys.exit(main(["dashboard","--no-config","--from",str(root),"--pricing",str(root/"rates.json"),',
      '    "--hide-project-names","--include-requests","--mode","api",',
      '    "--available-model","claude-sonnet-5-5","--output",str(root/"repriced.html")]))'
    ].join('\n'), dir);
    await page.goto(pathToFileURL(path.join(dir, 'repriced.html')).href);
    assert.match(await text('#reportNotice'), /Rates differ.*PRICE_FILE/);
    assert.equal(await page.locator('#opps button').count(), 0);
    assert.match(await text('#metrics'), /Potential increase.*\$0\.50/s);
    await click('#priceIncreases');
    assert.equal(await page.inputValue('#queueVisibility'), 'increases');
    assert.match(await text('#rows'), /\$0\.50 increase/);
    await click('#back');
    await click('#trendsTab');
    await click('[data-pane="monthly"]');
    await page.selectOption('#reviewMonth', '2026-01');
    await click('#modelHelp summary');
    const preview = await text('#previewCommand');
    const summary = await text('#summaryCommand');
    for (const command of [preview, summary]) {
      assert.match(command, /--pricing 'PRICE_FILE'/);
      assert.match(command, /--expect-pricing [a-f0-9]{64}/);
      assert.match(command, /--expect-month [a-f0-9]{64}/);
      assert.ok(!command.includes(dir));
    }
    assert.match(summary, /--hide-project-names/);
    assert.match(summary, /--include-requests/);
    assert.match(summary, /--available-model='claude-sonnet-5-5'/);
    assert.match(summary, /--output 'REPORT_DIR\/monthly-2026-01.html'/);
    const result = python('-c', [
      'import shlex,sys',
      'from ccmonitor.__main__ import main',
      'args = shlex.split(sys.argv[1])[3:]',
      'args[args.index("REPORT_DIR")] = sys.argv[2]',
      'args[args.index("PRICE_FILE")] = sys.argv[3]',
      'sys.exit(main(args))'
    ].join('\n'), preview, dir, path.join(dir,'rates.json'));
    assert.deepEqual(JSON.parse(result), await page.evaluate(() => monthlyReviews['2026-01']));
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
    fs.rmSync(dir, {recursive:true, force:true});
  }
};
