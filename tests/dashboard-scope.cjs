// Follow a task across projects and UTC months from transcript to offline download.
const assert = require('node:assert/strict');
const {openSection} = require('./dashboard-appearance.cjs');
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
      if(await page.isChecked('#pickerAll'))await click('#clearProjects');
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
    // No wider date range can restore alpha's main call while only beta is selected.
    await project('beta');
    assert.equal(await text('#previewRows .model-used'), 'Sonnet 5.6');
    await click('#previewRows [data-task="1"]');
    assert.equal(await text('#detailTitle'), 'beta · Task 1 · Exploration');
    assert.match(await text('.worker-detail > div:first-child'), /Subagent in beta\s+Sonnet 5\.6\s+high effort\s+<\$0\.01/);
    assert.match(await text('.worker-detail > div:last-child'), /Whole task · main model\s+Opus 5\.6/);
    assert.equal(await page.locator('.worker-detail > div:last-child .cost-est').count(), 0);
    await click('[data-task-view="comparePanel"]');
    assert.equal(await text('#noMain button'), 'Show all projects');
    assert.match(await text('#decisionScope'), /whole task across alpha and beta/);
    await page.selectOption('#decision', 'incorrect');
    await page.selectOption('#correction', 'implementation');
    await page.press('#noMain button', 'Enter');
    assert.equal(await text('#project'), 'All projects');
    assert.equal(await text('#detailTitle'), 'alpha +1 more · Task 1 · Exploration');
    assert.ok(await page.getByRole('dialog', {name:'alpha · beta · Task 1 · Exploration', exact:true}).isVisible());
    assert.equal(await page.inputValue('#period'), 'all');
    assert.match(await text('#scenarioDates'), /2 calls/);
    assert.ok(await page.isVisible('#scenarioModel:focus'));
    assert.equal(await page.inputValue('#decision'), 'incorrect');
    assert.equal(await page.inputValue('#correction'), 'implementation');
    await click('#close');

    // Both filters must change when the only main call is in alpha in January.
    await project('beta');
    await period('2026-02');
    await click('#previewRows [data-task="1"]');
    await click('[data-task-view="comparePanel"]');
    assert.equal(await text('#noMain button'), 'Show all projects and dates');
    await click('#noMain button');
    assert.match(await text('#scenarioDates'), /2 calls/);
    assert.equal(await page.inputValue('#decision'), '');
    await click('#close');

    // Gamma has one unpriced call without a task owner. Its tokens still count.
    await project('gamma');
    await page.selectOption('#reportMode', 'subscription');
    assert.match(await text('#metrics'), /13\s+0 tasks · 1 call\s+Potential API savings\s+Unavailable/);
    assert.match(await text('#overviewPricing'), /0 of 1 call priced/);
    assert.ok(await page.isHidden('#topUsageTask'));
    assert.match(await text('#reviewPending'), /Explore tasks/);
    await click('#reviewPending');
    assert.equal(await text('#explorerCount'), '0 tasks + unattributed calls · 13 tokens');
    assert.equal(await text('#explorerRows .inspect'), 'Unattributed calls');
    await click('#explorerRows .inspect');
    assert.equal(await text('#detailTitle'), 'gamma · Unattributed calls');
    assert.ok(await page.isVisible('#detailBody'));
    assert.ok(await page.isHidden('#taskTabs'));
    assert.ok(await page.isHidden('#decision'));
    await click('#close');
    await click('#back');
    await click('#allProjects');
    await page.selectOption('#reportMode', 'api');

    await openSection(page, '#settingsTab');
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
    await openSection(page, '#summaryTab');
    assert.match(await text('#overviewAlert'), /1 uncertain/);
    await click('#overviewAlert');
    assert.match(await text('#limitAlert'), /1 uncertain/);
    await click('#back');
    await project('alpha');
    assert.ok(await page.isHidden('#overviewAlert'));
    assert.equal(await text('#previewRows .task-savings'), '$0.20');
    assert.equal(await text('#previewRows .model-used'), 'Opus 5.6');
    assert.equal(await text('#previewRows .model-recommended'), 'Sonnet 5.5');
    await project('beta');
    await period('2026-02');
    assert.ok(await page.isVisible('#previewRows .project-name'));
    assert.equal(await page.locator('#opps button').count(), 0);
    await openSection(page, '#recommendationsTab');
    assert.equal(await page.locator('#rows .inspect').count(), 0);
    await openSection(page, '#tasksTab');
    assert.equal(await text('#explorerRows .model-used'), 'Sonnet 5.6');
    assert.equal(await text('#explorerRows .model-recommended'), 'Subagent only');
    await click('#explorerRows .inspect');
    await click('#taskMetadata summary');
    await click('#taskCosts summary');
    assert.match(await text('#detailBody'), /Worker calls only/);
    assert.doesNotMatch(await text('#detailBody'), /Policy trial/);
    assert.match(await text('#detailBody'), /Duration unverified for 3 write tokens/);
    assert.match(await text('#detailBody'), /5-min cache writes\s+2\s/);
    assert.match(await text('#detailBody'), /1-hour cache writes\s+11\s/);
    // With alpha already included, retain the two-project filter.
    await click('[data-task-view="comparePanel"]');
    assert.equal(await text('#noMain button'), 'Show all dates');
    await click('#noMain button');
    assert.match(await text('#scenarioDates'), /2 calls/);
    assert.match(await text('#project'), /2 projects/);
    await click('#close');
    await period('2026-02');
    await openSection(page, '#trendsTab');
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
    assert.match(await text('#decisionScope'), /whole task across alpha and beta/);
    await click('#decisionForm [type=submit]');
    await click('#close');
    await click('#back');
    assert.equal(await page.inputValue('#period'), '2026-02');
    await period('all');
    assert.equal(await page.locator('#opps button').count(), 0);
    assert.match(await text('#metrics'), /\$0\.20/);
    await click('#allProjects');
    assert.match(await text('#estimateBasis'), /No pending savings on matched calls · 1 reviewed task/);
    await project('gamma');
    assert.match(await text('#metrics'), /Unavailable/);
    assert.doesNotMatch(await text('#estimateBasis'), /pending|reviewed/);
    await click('#allProjects');
    await openSection(page, '#trendsTab');
    await click('[data-pane="monthly"]');
    await page.selectOption('#reviewMonth', '2026-01');
    assert.equal(await page.locator('#monthTrials button').count(), 0);
    await openSection(page, '#recommendationsTab');
    await page.selectOption('#queueVisibility', 'dismissed');
    assert.equal(await page.locator('#rows .inspect').count(), 1);

    // The report period must survive opening and changing a calendar review.
    await page.goto(pathToFileURL(path.resolve(file)).href);
    assert.ok(await page.isHidden('#overviewAlert'));
    // Returning from a worker-only month must retain an outcome being drafted.
    await period('2026-02');
    await openSection(page, '#tasksTab');
    await page.fill('#taskSearch', '5');
    await click('#explorerRows [data-task="5"]');
    await click('[data-task-view="outcomePanel"]');
    const [later] = await page.selectOption('#laterTask', {index:1});
    await page.fill('#trialRetries', '2');
    await click('[data-task-view="comparePanel"]');
    await click('#noMain button');
    assert.equal(await page.inputValue('#period'), 'all');
    await click('[data-task-view="outcomePanel"]');
    assert.equal(await page.inputValue('#laterTask'), later);
    assert.equal(await page.inputValue('#trialRetries'), '2');
    await click('#close');
    await openSection(page, '#summaryTab');

    await openSection(page, '#trendsTab');
    await page.fill('#trendEnd', '2026-02-02');
    await click('[data-span="7"]');
    await openSection(page, '#summaryTab');
    assert.equal(await page.inputValue('#period'), 'custom');
    await click('#activityTitle');
    await click('#openMonthlySummary');
    assert.match(await text('#monthlyDates'), /2026-02-01 through 2026-02-28/);
    assert.doesNotMatch(await text('#modeNote'), /2026-01-27/);
    await page.selectOption('#reviewMonth', '2026-01');
    await click('#back');
    assert.equal(await page.inputValue('#period'), 'custom');
    assert.match(await text('#scopeDates'), /2026-01-27 – 2026-02-02/);
    await period('all');
    await openSection(page, '#settingsTab');
    await click('.thresholds summary');
    await page.fill('#dayLimit', '100');
    await click('#limitForm [type=submit]');
    await openSection(page, '#summaryTab');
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
    await click('#insightPanel > summary');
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
    assert.match(await text('#overviewPricing summary'), /Rates differ/);
    assert.doesNotMatch(await text('#overviewPricing'), /PRICE_FILE/);
    await click('#overviewPricing summary');
    assert.match(await text('#overviewPricing'), /Rates differ.*PRICE_FILE/);
    assert.equal(await page.locator('#opps button').count(), 0);
    assert.match(await text('#metrics'), /Potential increase.*\$0\.50/s);
    await page.selectOption('#reportMode', 'subscription');
    assert.match(await text('#metrics'), /Potential API increase.*\$0\.50/s);
    assert.ok(await page.isVisible('#priceIncreases'));
    await page.locator('#previewRows .project-line').filter({hasText:'$0.50 increase'}).click();
    assert.equal(await text('#previewRows .task-savings'), '$0.50 increase');
    await click('#allProjects');
    await page.selectOption('#reportMode', 'api');
    await click('#priceIncreases');
    assert.equal(await page.inputValue('#queueVisibility'), 'increases');
    assert.match(await text('#rows'), /\$0\.50 increase/);
    await click('#rows .inspect');
    await click('[data-task-view="comparePanel"]');
    assert.match(await text('#decisionScope'), /whole task across Project \d+ and Project \d+/);
    assert.doesNotMatch(await text('#decisionScope'), /alpha|beta|gamma/);
    await click('#close');
    await click('#back');
    await openSection(page, '#trendsTab');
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

    // An effort suggestion is worth $0.64, split equally across two projects
    // and months. The third project did only worker calls.
    const effort = path.join(dir, 'effort');
    python('-c', 'import sys; from tests.test_effort import generate, Path; generate(Path(sys.argv[1]))', effort);
    await page.goto(pathToFileURL(path.join(effort, 'dashboard.html')).href);
    const originalMetrics = await text('#metrics');
    assert.match(originalMetrics, /Potential API savings\s+\$0\.64\s+11% of \$6\.00 at API rates/);
    assert.doesNotMatch(await text('#estimateBasis'), /pending|reviewed/);
    assert.match(await text('#reviewEffort'), /\$0\.64 from lower effort/);
    assert.deepEqual((await page.locator('#previewRows .project-saving').allTextContents()).slice(0,2),
      ['$0.32','$0.32']);
    await page.locator('#previewRows .project-name').filter({hasText:'repo'}).click();
    await click('#previewRows [data-task="1"]');
    await click('[data-task-view="comparePanel"]');
    assert.match(await text('#historyEstimate'), /Effort savings unavailable.*5 earlier sessions/);
    await click('#close');
    await click('#allProjects');
    await click('#reviewEffort');
    assert.equal(await page.inputValue('#queueVisibility'), 'estimatedEffort');
    assert.equal(await page.locator('#rows [data-task]').count(), 1);
    assert.match(await text('#rows .save-cell'), /\$0\.64\s*Incl\. effort/);
    await click('#rows [data-task]');
    const evidence = await text('#detailBody .effort-explanation');
    assert.match(evidence, /Model pricing · \$0\.00\s+Lower effort · \$0\.64 for about 32,000 fewer output tokens/);
    assert.match(evidence, /5 sessions at max effort and 5 sessions at high effort/);
    await click('[data-task-view="comparePanel"]');
    assert.match(await text('#scenarioTotal'), /Fixed usage · \$1\.20 · No change/);
    assert.match(await text('#historyEstimate'), /Based on history · \$0\.56 · \$0\.64 less[\s\S]*32,000 fewer output tokens/);
    assert.ok(await page.locator('#historyEstimate').evaluate(node =>
      node.getBoundingClientRect().bottom <= document.querySelector('#scenarioResults table').getBoundingClientRect().top + 1
    ), 'the history estimate should be beside the scenario, before the table');
    // Editing a single assumption must not transfer the earlier estimate to
    // the new trial or change the price calculated at recorded usage.
    const originalOnly = /Original recommendation only · Opus 5\.5 · high effort · \$0\.56 · \$0\.64 less/;
    await page.selectOption('#scenarioEffort', 'medium');
    assert.match(await text('#historyEstimate'), originalOnly);
    await page.selectOption('#scenarioEffort', 'high');
    await page.selectOption('#scenarioModel', 'claude-sonnet-5-5');
    assert.match(await text('#scenarioTotal'), /Sonnet 5\.5.*\$0\.80 · \$0\.40 less/);
    assert.match(await text('#historyEstimate'), originalOnly);
    await page.selectOption('#scenarioModel', 'claude-opus-5-5');
    await page.fill('#scenarioExtra', '100');
    assert.match(await text('#scenarioTotal'), /100% extra usage · \$2\.00/);
    assert.match(await text('#historyEstimate'), originalOnly);
    await page.fill('#scenarioExtra', '0');
    assert.match(await text('#historyEstimate'), /Based on history/);
    await click('#close');
    await click('#back');
    assert.ok(await page.isVisible('#reviewEffort:focus'));
    await period('2026-02');
    assert.match(await text('#metrics'), /\$0\.32/);
    await period('all');
    await page.locator('#previewRows .project-name').filter({hasText:'alpha'}).click();
    assert.match(await text('#previewRows .task-savings'), /\$0\.32\s*Incl\. effort/);
    await click('#viewProjectTasks');
    assert.match(await text('#explorerRows .task-savings'), /\$0\.32\s*Incl\. effort/);
    await click('#explorerRows [data-task]');
    assert.match(await text('#detailBody .effort-explanation'), /16,000 fewer output tokens/);
    await click('[data-task-view="comparePanel"]');
    assert.match(await text('#scenarioTotal'), /Fixed usage · \$0\.40 · No change/);
    assert.match(await text('#historyEstimate'), /\$0\.08 · \$0\.32 less[\s\S]*16,000 fewer output tokens/);
    await click('#close');
    await click('#back');
    await project('beta');
    assert.match(await text('#metrics'), /\$0\.64/);
    await click('#allProjects');
    await project('worker');
    assert.equal(await text('#previewRows .task-savings'), '$0.00');
    assert.ok(await page.isHidden('#reviewEffort'));

    // A decision applies to the original task even when the estimate is scoped.
    // Reopen the report to verify the saved result from the other project.
    await click('#allProjects');
    await project('alpha');
    await click('#previewRows [data-task="11"]');
    await click('[data-task-view="comparePanel"]');
    await page.selectOption('#decision', 'dismiss');
    const scope = await text('#decisionScope');
    for (const name of ['alpha','beta','worker']) assert.ok(scope.includes(name));
    assert.match(await page.getAttribute('#decision','aria-describedby'), /decisionScope/);
    await click('#decisionForm [type=submit]');
    await click('#close');
    await page.reload();
    await project('beta');
    assert.match(await text('#estimateBasis'), /No pending savings · 1 reviewed task/);
    assert.match(await text('#reviewPending'), /Explore tasks/);
    assert.equal(await text('#previewRows .review-badge'), 'Dismissed');
    assert.match(await text('#previewRows .task-savings'), /\$0\.32/);
    await click('#reviewEffort');
    assert.equal(await text('#num'), '1 match · No active flags');
    assert.match(await text('#queueTask11'), /beta · Task 11 · Implementation/);
    await click('#rows [data-task="11"]');
    await click('[data-task-view="comparePanel"]');
    await click('#clearDecision');
    await click('#close');
    await click('#back');
    assert.match(await text('#reviewPending'), /Review 1 task/);
    assert.doesNotMatch(await text('#estimateBasis'), /pending|reviewed/);
    assert.equal(await page.locator('#previewRows .review-badge').count(), 0);
    assert.match(await text('#previewRows .task-savings'), /\$0\.32/);

    // Dismissing the last pending saving leaves five flags with too little history.
    await click('#allProjects');
    await click('#reviewPending');
    assert.equal(await text('#num'), '6 active flags · 1 with pending savings');
    await click('#rows [data-task="11"]');
    await click('[data-task-view="comparePanel"]');
    await page.selectOption('#decision', 'dismiss');
    await click('#decisionForm [type=submit]');
    await click('#close');
    await page.waitForSelector('#queueHeading:focus');
    assert.equal(await text('#num'), '5 active flags · 0 with pending savings');
    assert.equal(await text('#page'), '0 results');
    await click('#showActive');
    assert.ok(await page.locator('#rows .inspect').first().evaluate(node => node === document.activeElement));
    assert.deepEqual(await page.locator('#rows .save-cell .effort-status').allTextContents(),
      Array(5).fill('Limited history'));
    await click('#back');
    assert.equal(await text('#metrics'), originalMetrics);
    assert.match(await text('#estimateBasis'), /No pending savings · 1 reviewed task/);
    await page.reload();
    assert.equal(await text('#metrics'), originalMetrics);
    assert.match(await text('#estimateBasis'), /No pending savings · 1 reviewed task[\s\S]*subscription bill or quota/);
    assert.match(await text('#reviewPending'), /Explore tasks/);
    await page.press('#overviewReviews', 'Enter');
    assert.ok(await page.isVisible('#reviewFilter:focus'));
    assert.equal(await text('#savedReviews .review-badge'), 'Dismissed');
    await page.selectOption('#reviewFilter', 'keep');
    await click('#back');
    assert.ok(await page.isVisible('#overviewReviews:focus'));
    await click('#overviewReviews');
    assert.equal(await page.inputValue('#reviewFilter'), '');
    await click('#savedReviews [data-review="11"]');
    await click('#clearDecision');
    await click('#close');
    await click('#back');
    assert.ok(await page.isVisible('#pageTitle:focus'));
    assert.equal(await text('#metrics'), originalMetrics);
    assert.doesNotMatch(await text('#estimateBasis'), /pending|reviewed/);
    assert.match(await text('#reviewPending'), /Review 1 task/);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
    fs.rmSync(dir, {recursive:true, force:true});
  }
};
