// See CONTRIBUTING.md for driver installation and commands to test the README demo.
// Pass engine names after the HTML path to select a subset, or "chrome" for installed
// Google Chrome. Set CCM_SCREENSHOTS to an existing directory to save visual evidence.
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { pathToFileURL } = require('node:url');
const { chromium, firefox, webkit } = require('playwright-core');

const [file, ...engines] = process.argv.slice(2);
const enginesByName = { chromium, firefox, webkit, chrome: chromium };

async function saveView(page, engine, width, view) {
  if (process.env.CCM_SCREENSHOTS) {
    await page.screenshot({ path: path.join(process.env.CCM_SCREENSHOTS, `${engine}-${width}-${view}.png`) });
  }
}

async function checkViewport(browser, engine, width, height) {
  const context = await browser.newContext({ viewport: { width, height } });
  try {
    // Block external requests while allowing local file navigation in WebKit.
    await context.route(/^https?:\/\//i, route => route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => {
      if (/^(https?|wss?):/i.test(request.url())) errors.push(request.url());
    });
    await page.goto(pathToFileURL(path.resolve(file)).href);
    const text = selector => page.locator(selector).innerText();
    const click = selector => page.locator(selector).click();
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
    assert.ok(await fits(), 'overview extends beyond the viewport');
    const summaryTab = page.locator('#summaryTab');
    const recommendationsTab = page.locator('#recommendationsTab');
    const back = page.locator('#back');
    const period = page.locator('#period');
    const pane = name => page.locator('[data-pane="' + name + '"]');
    assert.deepEqual(await page.locator('.primary-nav button').allTextContents(),
      ['Overview', 'Tasks', 'Efficiency', 'Recommendations', 'Trends', 'Settings']);
    assert.equal(await page.locator('#findings button').count(), 3);
    assert.match(await text('#findings'), /Cache writes\s+\$440\.46/);
    assert.equal(await page.locator('.details-menu:visible').count(), 0);
    await click('#findings [data-diagnostic="writes"]');
    assert.equal(await page.getAttribute('#efficiencyTab', 'aria-pressed'), 'true');
    assert.equal(await page.locator('#eff-writes').evaluate(e => e.open), true);
    await back.click();
    assert.equal(await page.locator('#findings button:focus').count(), 1);
    await click('#findings [data-task="1"]');
    await page.locator('#topCalls .jump-call').first().click();
    assert.ok(await page.isVisible('#contextHistory'));
    assert.equal(await page.getAttribute('#efficiencyTab', 'aria-pressed'), 'true');
    await back.click();
    await click('#settingsTab');
    assert.ok(await fits(), 'settings extend beyond the viewport');
    assert.match(await text('#policyTable'), /Tier ceiling/);
    await click('.thresholds summary');
    await saveView(page, engine, width, 'settings');
    await click('#summaryTab');
    assert.equal(await summaryTab.getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#details').isVisible(), false);
    assert.equal(await period.inputValue(), 'all');
    assert.match(await text('#metrics'), /\$495\.14/);
    assert.match(await text('#metrics'), /\$385\.05/);
    assert.match(await text('#metrics'), /44,232,069/);
    assert.match(await text('#breakdown'), /14,194,793/);
    assert.ok(await page.locator('#opps button').count() <= 3);
    await saveView(page, engine, width, 'overview');
    await click('#openTrends');
    assert.ok(await fits(), 'project view extends beyond the viewport');
    assert.match(await text('#periodMetrics'), /\$495\.14/);
    assert.match(await text('#projectRows'), /44,232,069/);
    assert.match(await text('#projectRows [data-label="Potential savings"]'), /\$385\.05/);
    assert.equal(await text('#projectRows [data-project]'), 'orchard');
    await click('#project');
    assert.ok(await fits(), 'project picker extends beyond the viewport');
    assert.equal(await page.evaluate(()=>el('projectMenu').matches(':modal')),width<=720);
    if(width<=720){
      const footer = await page.locator('#projectDone').boundingBox();
      assert.ok(footer.y+footer.height<=height,'mobile Done button off screen');
    }
    assert.equal(await text('#projectOptions label'), 'orchard');
    await page.fill('#projectSearch', 'missing');
    assert.ok(await page.isVisible('#projectEmpty'));
    await page.press('#projectSearch', 'Escape');
    assert.equal(await page.getAttribute('#project', 'aria-expanded'), 'false');
    assert.match(await text('#sessionRows'), /44,068,550/);
    assert.match(await text('#sessionNote'), /three priced sessions/);
    await saveView(page, engine, width, 'projects');
    await click('#olderDays');
    assert.match(await text('#dayRows'), /2026-01-08/);
    await click('#newerDays');
    await click('[data-span="7"]');
    assert.match(await text('#trendDates'), /2026-02-14 to 2026-02-20 vs 2026-02-07 to 2026-02-13/);
    assert.match(await text('#taskAverages'), /73 calls · 3 active tasks/);
    assert.match(await text('#periodMetrics'), /3,411,505/);
    assert.ok(await fits());
    await click('[data-date="2026-02-18"]');
    assert.match(await text('#explorerCount'), /1 task/);
    assert.equal(await page.inputValue('#start'), '2026-02-18');
    await back.click();
    assert.equal(await period.inputValue(), 'all');
    await page.selectOption('#reportMode', 'subscription');
    assert.doesNotMatch(await text('#metrics'), /\$/);
    assert.doesNotMatch(await text('#findings'), /\$/);
    assert.match(await text('#modeNote'), /remaining allowance are unknown/);
    assert.match(await text('#oppsTitle'), /Highest usage tasks/);
    await click('#opps [data-task="1"]');
    assert.match(await text('#detailTitle'), /Task 1/);
    await click('#close');
    await page.selectOption('#reportMode', 'bedrock');
    assert.match(await text('#metrics'), /Regional profiles/);
    assert.match(await text('#metrics'), /without an endpoint label/);
    assert.match(await text('#modeNote'), /bundled rates/);
    await page.selectOption('#reportMode', 'api');

    const opportunity = page.locator('#opps button[data-month="2026-01"][data-kind="exploration"]');
    await opportunity.scrollIntoViewIfNeeded();
    const initialScroll = await page.evaluate(() => scrollY);
    await opportunity.click();
    assert.equal(await recommendationsTab.getAttribute('aria-pressed'), 'true');
    assert.equal(await pane('queue').getAttribute('aria-pressed'), 'true');
    assert.equal(await period.inputValue(), '2026-01');
    assert.equal(await page.locator('#cls').inputValue(), 'exploration');
    assert.equal(await page.locator('#queueSort').inputValue(), 'saveDesc');
    const sortBox = await page.locator('#queueSort').boundingBox();
    const clearBox = await page.locator('#clearQueueFilters').boundingBox();
    assert.ok(Math.abs(sortBox.y + sortBox.height - clearBox.y - clearBox.height) < 2,
      'Clear filters must align with the sort dropdown');
    assert.ok(clearBox.x >= sortBox.x + sortBox.width - 1);
    assert.match(await text('#queueOrigin'), /Overview/i);
    assert.equal(await page.locator('#rows .inspect').count(), 1);
    assert.match(await text('#rows .inspect'), /72 archived block exports/);
    assert.match(await text('#rows .actual-est'), /\$179\.23/);
    assert.match(await text('#rows .trial-est'), /\$23\.57/);
    await back.click();
    assert.equal(await summaryTab.getAttribute('aria-pressed'), 'true');
    assert.equal(await period.inputValue(), 'all');
    assert.equal(await opportunity.evaluate(el => el === document.activeElement), true);
    assert.ok(Math.abs(await page.evaluate(() => scrollY) - initialScroll) <= 2, 'Back lost Overview scroll');

    await period.selectOption('2026-02');
    assert.match(await text('#metrics'), /\$178\.04/);
    await click('#openMonthlySummary');
    assert.equal(await pane('monthly').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#reviewMonth').inputValue(), '2026-02');
    assert.equal(await page.locator('#narrativeCard').evaluate(el => el === document.activeElement), true);
    assert.match(await text('#localNarrative'), /Estimated cost was \$139\.05 lower/);
    assert.equal(await page.locator('#summaryCommand').isVisible(), false);
    await back.click();
    assert.equal(await page.locator('#openMonthlySummary').evaluate(el => el === document.activeElement), true);
    assert.equal(await period.inputValue(), '2026-02');
    const february = page.locator('#opps button[data-month="2026-02"][data-kind="chore"]');
    await february.click();
    await click('#clearQueueFilters');
    assert.equal(await page.locator('#cls').inputValue(), '');
    assert.equal(await page.locator('#summary').isVisible(), false);
    await back.click();
    assert.equal(await period.inputValue(), '2026-02', 'clearing queue filters changed the saved Overview');
    assert.equal(await february.evaluate(el => el === document.activeElement), true);
    await period.selectOption('all');
    await recommendationsTab.click();
    assert.equal(await pane('queue').getAttribute('aria-pressed'), 'true');
    const minHeight = width <= 720 ? 44 : 36;
    for (const select of await page.locator('.filters select:visible, #queueSort:visible').all()) {
      assert.ok((await select.boundingBox()).height >= minHeight, 'dropdown is too short');
    }
    const sourceHelp = page.locator('#labelGuide summary');
    assert.equal(await page.locator('#labelGuide dl').isVisible(), false);
    await sourceHelp.focus();
    await page.keyboard.press('Enter');
    assert.deepEqual(await page.locator('#labelGuide dt').allTextContents(), [
      'Direct', 'Inherited', 'Heuristic', 'Awaiting classification', 'Omitted', 'Unattributed',
    ]);
    assert.match(await text('#labelGuide dl'), /count toward usage totals and have no task label/);
    assert.ok(await fits(), 'label definitions extend beyond the viewport');
    await page.keyboard.press('Space');
    assert.equal(await page.locator('#labelGuide dl').isVisible(), false);
    await page.getByLabel('How the task was classified').selectOption('Heuristic');
    assert.match(await text('#queueSelection'), /Source · Heuristic/);
    await click('#clearQueueFilters');

    await click('#efficiencyTab');
    await pane('history').click();
    assert.equal(await pane('history').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#monthlyReview').isVisible(), false);
    const history = await page.locator('#context-history-data').evaluate(el => JSON.parse(el.textContent));
    const archive = history.threads.find(t => t.events.some(e => e.ts.startsWith('2026-01-08T08:03:00')));
    assert.ok(archive, 'missing archive main timeline');
    await page.selectOption('#historyThread', String(archive.n));
    const call = page.locator('#historyRows tr').first();
    assert.match(await call.innerText(), /First observed call/);
    for (const [label, tokens] of [['Prompt tokens', '117,376'], ['Uncached input', '3,304'],
      ['Cache reads', '36,626'], ['5-min writes', '25,815'], ['1-hour writes', '51,631']]) {
      assert.match(await call.locator('[data-label="' + label + '"]').innerText(), new RegExp(tokens));
    }
    assert.match(await text('#historyFacts'), /0 recorded compactions/);
    assert.match(await text('#historyRange'), /Events 1–20/);
    assert.equal(await page.locator('#historyRows tr').count(), 20);
    await click('#historyNext');
    assert.match(await text('#historyRange'), /Events 21–40/);
    await click('#historyPrevious');
    await page.locator('#historyJump').selectOption({ index: 2 });
    assert.match(await page.locator('#historyRows tr:focus').innerText(), /Task boundary/);
    const compacted = history.threads.find(t => t.events.some(e => e.kind === 'compaction'));
    assert.ok(compacted, 'missing compaction on demo main timeline');
    await page.selectOption('#historyThread', String(compacted.n));
    await page.selectOption('#historyJump', String(compacted.events.findIndex(e => e.kind === 'compaction')));
    assert.match(await page.locator('#historyRows tr:focus').innerText(), /Manual[\s\S]*62,000 tokens[\s\S]*24,000 tokens/);
    const worker = history.threads.find(t => t.label.toLowerCase().includes('worker'));
    assert.ok(worker, 'missing separate worker timeline');
    await page.selectOption('#historyThread', String(worker.n));
    assert.match(await text('#historyFacts'), /1 call · 0 recorded compactions/);
    assert.equal(await page.locator('#historyRows tr').count(), 1);
    assert.ok(await fits(), 'context history extends beyond the viewport');
    await saveView(page, engine, width, 'history');
    await click('#trendsTab');
    await pane('monthly').click();
    assert.equal(await page.locator('#contextHistory').isVisible(), false);
    assert.equal(await page.locator('#monthlyReview').isVisible(), true);
    await click('#efficiencyTab');
    await pane('history').focus();
    await page.keyboard.press('Space');
    assert.equal(await page.locator('#monthlyReview').isVisible(), false);
    assert.equal(await pane('monthly').getAttribute('aria-pressed'), 'false');
    assert.equal(await page.locator('#contextHistory').isVisible(), true);
    assert.equal(await page.locator('#historyThread').inputValue(), String(worker.n));
    await click('#trendsTab');
    await pane('monthly').click();
    await page.selectOption('#reviewMonth', '2026-02');
    assert.match(await text('#monthlyDates'), /2026-02-01 through 2026-02-28 compared with 2026-01-01 through 2026-01-31/);
    assert.match(await text('#monthMetrics'), /Cache reads/);
    assert.match(await text('#monthDrivers'), /per task/);
    assert.match(await text('#monthDrivers'), /largest change/);
    assert.equal(await page.locator('#modelHelp').isVisible(), true);
    await click('#modelHelp summary');
    assert.match(await text('#previewCommand'), /--preview-month 2026-02/);
    assert.match(await text('#summaryCommand'), /--summarize-month 2026-02 --summary-model MODEL_ID/);
    await saveView(page, engine, width, 'monthly');
    assert.ok(await fits(), 'monthly review extends beyond the viewport');
    await page.selectOption('#reviewMonth', '2026-01');
    assert.match(await text('#monthlyCoverage'), /no recorded calls/);
    assert.match(await text('#monthTrials'), /Exploration/);
    assert.ok(await page.locator('#monthTrials button').count() <= 3);
    await click('#monthTrials [data-review-type="exploration"]');
    assert.match(await text('#queueOrigin'), /From Monthly review.*January 2026.*Exploration/);
    assert.equal(await page.locator('#queueSort').inputValue(), 'saveDesc');
    assert.match(await text('#queueSelection'), /2026-01-01 to 2026-01-31 UTC/);
    assert.match(await text('#rows .inspect'), /72 archived block exports/);
    await click('#clearQueueFilters');
    await click('#tasksTab');
    await pane('types').click();
    assert.equal(await page.locator('#monthlyReview').isVisible(), false);

    await click('#all');
    assert.match(await text('#chart thead'), /Tokens incl\. cache reads/);
    await click('#tokenView');
    assert.match(await text('#typeColumns'), /Monthly trend/);
    await click('#costView');
    assert.match(await text('#typeColumns'), /Savings %/);
    await click('[data-expand="2026-01"]');
    await click('[data-month="2026-01"][data-month-type="exploration"]');
    assert.match(await text('#queueOrigin'), /January 2026.*Exploration/);
    assert.equal(await page.locator('#queueHeading').evaluate(el => el === document.activeElement), true);
    assert.equal(await page.locator('#rows .inspect').count(), 1);
    assert.match(await text('#rows .inspect'), /72 archived block exports/);
    assert.match(await text('#rows .actual-est'), /\$179\.23/);
    assert.match(await text('#rows .trial-est'), /\$23\.57/);
    assert.ok(await fits(), 'filtered queue extends beyond the viewport');
    await saveView(page, engine, width, 'queue');

    await click('#rows .inspect');
    assert.ok(await page.locator('#detail').isVisible());
    assert.match(await text('#detailBody'), /Why it was flagged/);
    const from = await page.locator('#start').inputValue();
    const through = await page.locator('#end').inputValue();
    assert.equal(await text('#detailDates'), from + ' through ' + through + ' UTC');
    assert.ok(await page.locator('#detail').evaluate(el => {
      const { left, right } = el.getBoundingClientRect();
      return left >= 0 && right <= window.innerWidth && el.scrollWidth <= el.clientWidth + 1;
    }), 'dialog content overflows horizontally');
    await saveView(page, engine, width, 'detail');
    await click('[data-task-view="comparePanel"]');
    assert.match(await text('#scenarioResults'), /Opus 5\.5\s+Same tier\s+\$47\.14/);
    assert.match(await text('#breakEven'), /660\.42%/);
    assert.match(await text('#scenarioTotal'), /\$23\.57/);
    await saveView(page, engine, width, 'comparison');
    const dialogFits = () => page.locator('#detail').evaluate(el => el.scrollWidth <= el.clientWidth + 1);
    assert.ok(await dialogFits(), 'comparison overflows horizontally');
    await page.selectOption('#scenarioModel', '');
    await page.selectOption('#scenarioEffort', 'low');
    assert.match(await text('#scenarioTotal'), /low effort.*\$179\.23.*No change/);
    await page.fill('#scenarioExtra', '100');
    assert.match(await text('#scenarioTotal'), /\$358\.46/);
    await click('[data-task-view="outcomePanel"]');
    assert.equal(await page.locator('#laterTask option').count(), 17);
    assert.equal(await page.locator('#laterTask').inputValue(), '');
    assert.ok(await page.isDisabled('#saveOutcome'));
    // All dates are available for the outcome, including February outside the active filter.
    const next = await page.locator('#laterTask option').filter({ hasText: 'Task 13 ·' }).getAttribute('value');
    await page.selectOption('#laterTask', next);
    assert.match(await text('#pairReport'), /\$179\.23\s+\$53\.21/);
    assert.ok(await dialogFits(), 'outcome form overflows horizontally');
    await saveView(page, engine, width, 'outcome');
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#detail').isVisible(), false);
    await click('#clearQueueFilters');
    assert.match(await text('#queueSelection'), /All dates · All task types · All label sources/);
    await page.selectOption('#queueSort', 'saveDesc');
    const savings = (await page.locator('#rows .save-cell').allTextContents()).map(cell => {
      return Number(cell.match(/\$([\d,.]+)/)[1].replaceAll(',', ''));
    });
    assert.ok(savings.length > 1);
    assert.deepEqual(savings, [...savings].sort((a, b) => b - a));

    await back.click();
    await click('#openTasks');
    assert.match(await text('#explorerCount'), /17 tasks.*\$495\.14/);
    assert.match(await text('#taskRange'), /1–10 of 17/);
    assert.ok(await fits(), 'task explorer extends beyond the viewport');
    await saveView(page, engine, width, 'tasks');
    await click('#nextTasks');
    assert.match(await text('#taskRange'), /11–17/);
    await click('#prevTasks');
    const options = await page.locator('#inspection-data').evaluate(el => JSON.parse(el.textContent));
    await page.fill('#taskSearch', 'overnight temperatures');
    assert.equal(await page.locator('#explorerRows .inspect').count(), options.requests ? 1 : 0);
    await page.fill('#taskSearch', '3');
    assert.equal(await page.locator('#explorerRows .inspect').count(), 1);
    await click('#explorerRows .inspect');
    assert.match(await text('#detailBody'), options.requests ? /overnight temperatures/ : /Request excerpt omitted/);
    await click('#close');
    await page.fill('#taskSearch', 'FROST ALARM SETTING');
    assert.match(await text('#explorerCount'), /1 task.*\$179\.23/);
    await click('#explorerRows .inspect');
    assert.match(await text('#detailBody'), /Cache writes.*\$159\.02/);
    assert.match(await text('#detail .cost-table'), /\$97\.61/);
    assert.match(await text('#detail .cost-table tfoot'), /10,272,628.*\$179\.23/);
    await page.selectOption('#callOrder', 'writes');
    assert.match(await page.locator('#topCalls li').first().innerText(), /111,311 writes/);
    await page.selectOption('#callOrder', 'writeCost');
    assert.match(await page.locator('#topCalls li').first().innerText(), /111,021 writes/);
    await page.locator('#topCalls .jump-call').first().click();
    assert.match(await text('#historyRows tr:focus'), /09:18:00/);
    assert.match(await text('#historyRange'), /21–40/);
    await click('#historyRows tr:focus .task-link');
    assert.match(await text('#detailTitle'), /Task 1 · Exploration/);
    await click('#close');
    await click('#tasksTab');
    await click('#clearQueueFilters');
    await click('#moreFilters summary');
    await page.selectOption('#taskThread', 'worker');
    assert.match(await text('#explorerCount'), /1 task /);
    await click('#explorerRows .inspect');
    assert.match(await text('#detailBody'), /2 calls · 1 from subagents/);
    assert.equal(await page.locator('#detailBody .trial-est').count(), 0);
    await click('#close');
    await period.selectOption('2026-01');
    assert.match(await text('#explorerCount'), /0 tasks/);
    await period.selectOption('2026-02');
    await click('#explorerRows .inspect');
    assert.match(await text('#detailBody'), /4,450/);
    await click('#topCalls .jump-call');
    assert.match(await page.locator('#historyThread option:checked').innerText(), /Worker/);
    await click('#tasksTab');
    await click('#clearQueueFilters');
    await page.selectOption('#taskFlag', 'no');
    await page.fill('#minCost', '10');
    await page.fill('#minCalls', '18');
    await page.fill('#minWrites', '1000000');
    await page.fill('#minReads', '800000');
    await page.selectOption('#taskEffort', 'high');
    await page.selectOption('#taskModel', 'claude-opus-5-5');
    await page.selectOption('#taskSession', 'Session 1');
    await click('#project');
    await click('#projectOptions input');
    await click('#projectDone');
    assert.match(await text('#explorerCount'), /1 task · \$12\.74/);
    await page.fill('#maxConfidence', '0.5');
    assert.match(await text('#explorerCount'), /0 tasks/);
    assert.ok(await fits(), 'task filters extend beyond the viewport');
    await click('#clearQueueFilters');
    await page.selectOption('#taskOrder', 'calls');
    assert.match(await page.locator('#explorerRows tr').first().innerText(), /80/);

    await back.click();
    await click('#openEfficiency');
    assert.match(await text('#efficiencyCosts'), /\$440\.46/);
    assert.match(await text('#eff-writes'), /306 possible rebuilds.*27,924,625/);
    assert.match(await text('#eff-workers summary'), /1 call/);
    assert.match(await text('#eff-starts summary'), /2 main threads/);
    assert.match(await text('#eff-compactions summary'), /1 recorded/);
    await saveView(page, engine, width, 'efficiency');
    assert.ok(await fits(), 'efficiency extends beyond the viewport');
    await period.selectOption('2026-01');
    assert.match(await text('#eff-workers summary'), /0 calls/);
    assert.match(await text('#eff-compactions summary'), /0 recorded/);
    await period.selectOption('2026-02');
    await click('#eff-compactions summary');
    await click('#eff-compactions .jump-call');
    assert.match(await text('#historyRows tr:focus'), /Compaction/);
    await pane('efficiency').click();
    await click('#eff-workers summary');
    await click('#eff-workers .task-link');
    assert.match(await text('#detailDates'), /2026-02-01 through 2026-02-28/);
    assert.match(await text('#detail .cost-table tfoot'), /4,450/);
    await click('[data-task-view="comparePanel"]');
    assert.ok(await page.isVisible('#noMain'));
    assert.ok(await page.isHidden('#compareOptions'));
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

function replaceData(source, id, change) {
  const tag = '<script id="' + id + '" type="application/json">';
  const start = source.indexOf(tag) + tag.length;
  assert.ok(start >= tag.length);
  const end = source.indexOf('</script>', start);
  const data = JSON.parse(source.slice(start, end));
  change(data);
  return source.slice(0, start) + JSON.stringify(data).replaceAll('<', '\\u003c') + source.slice(end);
}

async function checkSavedNarrative(browser) {
  const html = replaceData(fs.readFileSync(file, 'utf8'), 'monthly-reviews', months => {
    months['2026-02'].narrative = { model: 'synthetic-sonnet', text: 'Review the two flagged chores.' };
  });
  const context = await browser.newContext({ offline: true });
  try {
    const page = await context.newPage();
    await page.setContent(html);
    await page.locator('#openMonthlySummary').click();
    assert.equal(await page.locator('#reviewMonth').inputValue(), '2026-02');
    assert.equal(await page.locator('#monthlyComment').isVisible(), true);
    assert.match(await page.innerText('#localNarrative'), /Exploration changed most/);
    assert.match(await page.locator('#monthlyNarrative').innerText(), /two flagged chores/);
    assert.match(await page.locator('#reviewModel').innerText(), /synthetic-sonnet/);
    assert.equal(await page.locator('#modelHelp').isVisible(), false);
    await page.click('#project');
    await page.fill('#projectSearch', 'CHAr');
    await page.press('#projectSearch', 'Enter');
    await page.click('#projectDone');
    assert.equal(await page.locator('#monthlyComment').isVisible(), false);
    assert.equal(await page.locator('#modelHelp').isVisible(), false);
    assert.match(await page.innerText('#monthMetrics'), /\$178\.04/);
    await page.click('#allProjects');
    assert.equal(await page.locator('#monthlyComment').isVisible(), true);
    assert.match(await page.innerText('#monthlyNarrative'), /two flagged chores/);
    await page.selectOption('#reviewMonth', '2026-01');
    assert.equal(await page.locator('#monthlyComment').isVisible(), false);
    await page.click('#modelHelp summary');
    assert.match(await page.locator('#previewCommand').innerText(), /--preview-month 2026-01/);
  } finally {
    await context.close();
  }
}

async function checkPartialPricing(browser) {
  // A mixed task, then a fully priced task missing only the proposed model.
  const html = replaceData(fs.readFileSync(file, 'utf8'), 'snapshot', ([a,b]) => {
    a.pricesByDay['2026-01-08'] = [100e9, 15e9];
    a.gaps = {'2026-01-08': {recorded: {'opus-<unknown>': 2, 'model-b': 1},
      policy: {}, unmatched: 0, excludedCost: 0, excludedMain: 3}};
    b.pricesByDay['2026-01-15'] = [200e9, null];
    b.gaps = {'2026-01-15': {recorded: {}, policy: {'trial-model': 48},
      unmatched: 48, excludedCost: 200e9, excludedMain: 48}};
  });
  const context = await browser.newContext({offline: true, viewport: {width: 320, height: 640}});
  try {
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const text = s => page.innerText(s);
    await page.setContent(html);
    await page.selectOption('#period', '2026-01');
    assert.match(await text('#metrics'), /Estimated cost · Partial\s+\$316\.99/);
    assert.match(await text('#metrics'), /Potential savings · Partial\s+\$85\.00\s+72\.66% of matched cost/);
    const warning = await text('#overviewPricing');
    assert.match(warning, /3 of [\d,]+ calls excluded from cost and savings/);
    assert.match(warning, /opus-<unknown> \(2 calls\), model-b \(1 call\)/);
    assert.match(warning, /48 additional calls excluded from savings only.*trial-model \(48 calls\)/);
    assert.match(warning, /\$116\.99/);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.click('#tasksTab');
    assert.match(await text('#explorerCount'), /\$316\.99/);
    assert.doesNotMatch(await text('#taskPricing'), /trial-model/);
    await page.click('[data-pane="types"]');
    assert.match(await text('#cards'), /\$85\.00/);
    assert.match(await text('#typePricing'), /48 additional calls/);
    await page.selectOption('#cls', 'chore');
    assert.match(await text('#cards'), /\$200\.00/);
    assert.match(await text('#cards'), /Potential savings\s+Unavailable/);
    assert.doesNotMatch(await text('#typePricing'), /model-b/);
    await page.selectOption('#cls', 'exploration');
    await page.click('#recommendationsTab');
    assert.match(await text('#queuePricing'), /3 of 72 calls/);
    assert.doesNotMatch(await text('#queuePricing'), /trial-model/);
    await page.click('#rows .inspect');
    assert.match(await text('#detailBody'), /3 of 72 calls/);
    assert.match(await text('#detailBody'), /\$85\.00 at fixed usage/);
    await page.click('#close');
    await page.click('#summaryTab');
    await page.selectOption('#period', '2026-02');
    assert.equal(await text('#overviewPricing'), '');
    assert.doesNotMatch(await text('#metrics'), /Partial|Unavailable|NaN/);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

async function checkUnpricedSummary(browser) {
  const html = fs.readFileSync(file, 'utf8');
  const unpriced = replaceData(html, 'snapshot', tasks => {
    for (const task of tasks) {
      for (const prices of Object.values(task.pricesByDay)) prices.fill(null);
      for (const prices of Object.values(task.alternatives)) prices.fill(null);
    }
  });
  const withoutParts = replaceData(unpriced, 'context-history-data', history => {
    for (const thread of history.threads) {
      for (const e of thread.events) {
        if (e.kind === 'call') e.cost = e.parts = null;
      }
    }
  });
  const local = replaceData(withoutParts, 'monthly-reviews', months => {
    for (const { current, previous } of Object.values(months)) {
      for (const period of [current, previous]) {
        for (const bucket of [period.totals, ...Object.values(period.types)]) {
          bucket.cost = null;
          bucket.savings = bucket.flagged ? null : 0;
          bucket.unpriced = bucket.tasks;
          bucket.unpriced_trials = bucket.flagged;
        }
      }
    }
  });
  const context = await browser.newContext({ offline: true });
  try {
    const page = await context.newPage();
    await page.setContent(local);
    assert.match(await page.locator('#metrics').innerText(), /44,232,069/);
    assert.doesNotMatch(await page.locator('#metrics').innerText(), /\$0\.00|NaN|Infinity/);
    assert.match(await page.innerText('#overviewPricing'), /No priced calls\s+316 of 316 calls/);
    assert.equal(await page.locator('#opps button').count(), 0);
    await page.click('#tasksTab');
    await page.locator('#explorerRows .inspect').first().click();
    assert.match(await page.innerText('#detail .cost-table tfoot'), /Unavailable/);
    assert.doesNotMatch(await page.innerText('#detailBody'), /\$0\.00|NaN|Infinity/);
    await page.click('[data-task-view="comparePanel"]');
    assert.match(await page.innerText('#scenarioTotal'), /Unavailable/);
    assert.match(await page.innerText('#breakEven'), /unavailable/);
    assert.doesNotMatch(await page.innerText('#scenarioResults'), /\$0\.00|NaN|Infinity/);
    await page.click('#close');
    await page.click('#trendsTab');
    assert.match(await page.innerText('#periodMetrics'), /Unavailable/);
    assert.match(await page.innerText('#coverageNote'), /Missing rates/);
    assert.doesNotMatch(await page.innerText('#trends'), /\$0\.00|NaN|Infinity/);
    await page.click('#efficiencyTab');
    assert.match(await page.innerText('#efficiencyCosts'), /44,232,069.*Unavailable/);
    await page.locator('#back').click();
    assert.equal(await page.locator('#summaryTab').getAttribute('aria-pressed'), 'true');
  } finally {
    await context.close();
  }
}

async function checkHistoryCases(browser) {
  // Cover missing counter metadata, legacy reports and an empty scan independently of the demo.
  const html = fs.readFileSync(file, 'utf8');
  const context = await browser.newContext({ offline: true });
  try {
    const show = async data => {
      const page = await context.newPage();
      const start = '<script id="context-history-data" type="application/json">';
      const first = html.indexOf(start) + start.length;
      assert.ok(first >= start.length);
      const end = html.indexOf('</script>', first);
      await page.setContent(html.slice(0, first) + JSON.stringify(data) + html.slice(end));
      await page.click('#efficiencyTab');
      await page.locator('[data-pane="history"]').click();
      return page;
    };
    const page = await show({ available: true, threads: [{ n: 1, label: 'Local main', events: [
      { kind: 'call', ts: '2026-01-01T00:00:00Z', task: null, context: 55,
        input: 20, cache_read: 30, cache_write_5m: 5, cache_write_1h: 0, write_ttl_known: false },
      { kind: 'compaction', ts: '2026-01-01T00:01:00Z', trigger: 'manual', before: 55, after: null },
      { kind: 'compaction', ts: '2026-01-01T00:02:00Z', trigger: 'auto', before: 45, after: 20 },
    ] }] });
    assert.match(await page.locator('#historyFacts').innerText(), /1 call · 2 recorded compactions · Peak prompt 55/);
    const first = page.locator('#historyRows tr').first();
    assert.match(await first.innerText(), /Unattributed/);
    assert.match(await first.innerText(), /Duration unknown/);
    await page.locator('#historyJump').selectOption('1');
    assert.match(await page.locator('tr:focus').innerText(), /Manual[\s\S]*Before: 55 tokens · After: unrecorded/);
    assert.match(await page.locator('#historyRows tr').last().innerText(), /Auto[\s\S]*After: 20 tokens/);
    await page.close();
    const legacy = await show({ available: false, threads: [] });
    assert.match(await legacy.locator('#historyStatus').innerText(), /Run the local scan again/);
    assert.equal(await legacy.locator('#historyContent').isVisible(), false);
    await legacy.close();
    const empty = await show({ available: true, threads: [] });
    assert.match(await empty.locator('#historyStatus').innerText(), /No calls or compactions/);
  } finally {
    await context.close();
  }
}

async function checkInvestigations(browser) {
  const source = fs.readFileSync(file, 'utf8');
  const html = replaceData(source, 'context-history-data', history => {
    const thread = history.threads.find(t => t.events.some(e => e.kind === 'compaction'));
    const before = thread.events.find(e => e.kind === 'call' && e.ts.startsWith('2026-01-31'));
    const marker = thread.events.find(e => e.kind === 'compaction');
    const start = Date.parse(before.ts) - 1000;
    thread.results = [[new Date(start).toISOString(), 12000]];
    thread.errors = [marker.ts];
    before.max_tokens_stop = true;
  });
  const context = await browser.newContext({ offline: true });
  try {
    const page = await context.newPage();
    await page.setContent(html);
    await page.click('#openEfficiency');
    await page.click('#eff-results summary');
    assert.match(await page.innerText('#eff-results'), /12,000 tokens × 2 later calls/);
    assert.equal(await page.locator('#eff-results .task-link').count(), 0);
    assert.match(await page.innerText('#eff-errors summary'), /1 logged/);
    assert.match(await page.innerText('#eff-stops summary'), /1 call/);
    await page.click('#eff-results .jump-call');
    assert.match(await page.innerText('#historyRows tr:focus'), /2026-01-31/);
    await page.selectOption('#period', '2026-02');
    await page.click('#efficiencyTab');
    assert.match(await page.innerText('#eff-results summary'), /0 results/);
    assert.match(await page.innerText('#eff-stops summary'), /0 calls/);
    await page.click('#tasksTab');
    await page.fill('#start', '2026-01-20');
    await page.fill('#end', '2026-01-25');
    await page.locator('#end').dispatchEvent('change');
    assert.match(await page.innerText('#explorerCount'), /2 tasks · \$16\.95/);
    await page.click('#recommendationsTab');
    assert.match(await page.innerText('#rows'), /No review candidates/);
    await page.click('#efficiencyTab');
    assert.match(await page.innerText('#efficiencyCosts'), /\$15\.39/);
    await page.locator('#eff-writes .task-link').first().click();
    assert.equal(await page.locator('#detail .trial-est').count(), 0);
    assert.match(await page.innerText('#detailDates'), /2026-01-20 through 2026-01-25/);
  } finally {
    await context.close();
  }
}

async function checkReviews(browser, engine) {
  const context = await browser.newContext();
  const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'ccmonitor-reviews-'));
  try {
    await context.route(/^https?:\/\//i, route => route.abort());
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.setDefaultTimeout(5000);
    const html = fs.readFileSync(file, 'utf8');
    const copy = path.join(dir, 'dashboard.html');
    fs.writeFileSync(copy, html);
    await page.goto(pathToFileURL(copy).href);
    const click = selector => page.click(selector);
    const text = selector => page.innerText(selector);
    const choose = (selector, value) => page.selectOption('#' + selector, value);
    const save = async action => {
      await choose('decision', action);
      if (action === 'incorrect') await choose('correction', 'analysis');
      await click('#decisionForm [type="submit"]');
      assert.match(await text('#reviewStatus'), /Decision saved/);
    };
    // The Jan 31 main call costs $0.03356. Only its worker ran on Feb 1.
    await click('#openTasks');
    await page.fill('#taskSearch', '5');
    await click('#explorerRows .inspect');
    await click('[data-task-view="comparePanel"]');
    await choose('scenarioModel', 'claude-opus-5-5');
    await page.fill('#scenarioExtra', '10000');
    assert.match(await text('#scenarioTotal'), /\$3\.39/);
    await click('[data-task-view="outcomePanel"]');
    assert.equal(await page.locator('#laterTask option').count(), 13);
    await click('#close');
    await click('#back');
    await click('#recommendationsTab');
    await click('#rows [data-task="1"]');
    await click('[data-task-view="comparePanel"]');
    await choose('scenarioModel', 'claude-opus-5-5');
    await page.fill('#scenarioExtra', '25');
    assert.match(await text('#scenarioTotal'), /\$58\.93/);
    await save('try');
    await click('#close');
    await choose('queueVisibility', 'pending');
    assert.equal(await page.locator('#rows [data-task="1"]').count(), 0);
    await click('[data-pane="reviews"]');
    await choose('reviewFilter', 'planned');
    assert.match(await text('#savedReviews'), /Opus 5\.5.*high effort.*25%/);
    await click('#savedReviews [data-outcome]');
    assert.match(await text('#savedPlan'), /Opus 5\.5/);
    const later = page.locator('#laterTask option');
    await choose('laterTask', await later.filter({hasText:'Task 2 ·'}).getAttribute('value'));
    assert.match(await text('#pairReport'), /Later settings differ/);
    await page.fill('#trialRetries', '22');
    await choose('laterTask', await later.filter({hasText:'Task 13 ·'}).getAttribute('value'));
    assert.equal(await page.inputValue('#trialRetries'), '');
    assert.doesNotMatch(await text('#pairReport'), /Later settings differ/);
    await page.fill('#trialRetries', '1');
    await page.fill('#trialCorrections', '0');
    await click('[data-task-view="detailBody"]');
    await click('[data-task-view="outcomePanel"]');
    assert.equal(await page.inputValue('#trialRetries'), '1');
    await choose('trialEscalation', 'No');
    await choose('trialQuality', 'Good');
    await choose('trialAccepted', 'Yes');
    await click('#saveOutcome');
    assert.match(await text('#reviewStatus'), /Outcome saved/);
    await click('#close');
    assert.match(await text('#savedReviews'), /No saved reviews match/);
    await choose('reviewFilter', 'outcome');
    assert.match(await text('#savedReviews'), /72 → 80 calls/);
    assert.match(await text('#savedReviews'), /\$126\.02 less/);
    assert.match(await text('#savedReviews'), /Good.*Yes.*1 retry.*0 corrections/);
    await saveView(page, engine, 1280, 'reviews');
    const downloading = page.waitForEvent('download');
    await click('#exportReviews');
    const backup = JSON.parse(fs.readFileSync(await (await downloading).path(), 'utf8'));
    assert.equal(backup.records.length, 1);
    assert.doesNotMatch(JSON.stringify(backup), /archive-season|orchard|frost alarm|179\.23/i);
    assert.equal(await text('#storageWarning'), '');
    await click('#trendsTab');
    await click('[data-pane="outcomes"]');
    assert.match(await text('#outcomeGroups'), /February 2026.*1 pair.*1 marked acceptable/);
    await click('[data-pair]');
    assert.equal(await page.inputValue('#trialRetries'), '1');
    await click('#close');
    await click('#settingsTab');
    await click('.thresholds summary');
    await page.fill('#dayLimit', '150');
    await click('#limitForm [type=submit]');
    await choose('reportMode', 'subscription');
    // Rebuild at the same file URL, reassigning task numbers in both data sources.
    const changed = replaceData(html, 'snapshot', tasks => { for (const t of tasks) t.n += 20; });
    fs.writeFileSync(copy, replaceData(changed, 'context-history-data', history => {
      for (const thread of history.threads) for (const e of thread.events) if (e.task) e.task += 20;
    }));
    await page.reload();
    assert.equal(await page.inputValue('#reportMode'), 'subscription');
    await click('#trendsTab');
    assert.match(await text('#limitAlert'), /1 day at or above \$150\.00/);
    await click('#recommendationsTab');
    await click('[data-pane="reviews"]');
    assert.match(await text('#savedReviews'), /Task 21 → Task 33/);
    await click('#savedReviews .task-link');
    assert.equal(await page.inputValue('#scenarioExtra'), '25');
    await save('keep');
    await save('incorrect');
    await click('#close');
    assert.match(await text('#savedReviews'), /Preferred type · Analysis/);
    await click('#savedReviews .task-link');
    await save('dismiss');
    await click('#close');
    await click('#recommendationsTab');
    assert.equal(await page.locator('#rows [data-task="21"]').count(), 0);
    assert.match(await text('#num'), /1 hidden by review filter/);
    await choose('queueVisibility', 'all');
    await click('#rows [data-task="21"]');
    await click('[data-task-view="outcomePanel"]');
    assert.match(await text('#savedPlan'), /Opus 5\.5/);
    assert.equal(await page.inputValue('#trialRetries'), '1');
    await click('#clearOutcome');
    await click('[data-task-view="comparePanel"]');
    await click('#clearDecision');
    await click('#close');
    await choose('queueVisibility', 'active');
    assert.equal(await page.locator('#rows [data-task="21"]').count(), 1);
    await click('[data-pane="reviews"]');
    const restore = async (data, message) => {
      await page.setInputFiles('#reviewFile', {
        name: 'reviews.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(data)),
      });
      await page.waitForFunction(fragment => document.querySelector('#backupStatus').textContent.includes(fragment), message);
    };
    await restore({...backup, scope:'different'}, 'Cannot import');
    await restore(backup, 'Imported 1 review');
    await restore(backup, 'Imported 0 reviews');
    await restore({...backup, records:[{...backup.records[0], decision:'<script>'}]}, 'Cannot import');
    assert.match(await text('#savedReviews'), /Task 21 → Task 33/);
    // When storage is denied the dashboard still works, with an explicit warning.
    await page.addInitScript(() => Object.defineProperty(window, 'localStorage', {get(){throw Error('Denied')}}));
    await page.reload();
    await click('#recommendationsTab');
    await click('[data-pane="reviews"]');
    assert.match(await text('#storageWarning'), /only in this tab/);
    await restore(backup, 'Imported 1 review');
    assert.match(await text('#savedReviews'), /Task 21 → Task 33/);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
    fs.rmSync(dir, {recursive:true, force:true});
  }
}

async function checkProjectSelection(browser) {
  // One task, four projects, same day. The cheaper scope differs between
  // main projects. The combined trial must use one scope across both.
  const day = '2026-01-08';
  const projects = ['api (Project 1)', 'api (Project 2)', 'Worker', 'Other'];
  const amounts = [[10, 3, 7], [15, 12, 7], [1, 1, 1], [8, 4, 4]];
  const gap = {recorded:{'unknown-model':1}, policy:{}, unmatched:0, excludedCost:0, excludedMain:1};
  const part = (n, prices, missing, worker) => ({
    days:{[day]:[n,1000*n,0,0,0,0]}, pricesByDay:{[day]:prices.map(v=>v*1e9)},
    mainByDay:worker?{}:{[day]:n}, gaps:missing?{[day]:gap}:{}, alternatives:{},
    whole:false, flag:!worker
  });
  const source = fs.readFileSync(file, 'utf8');
  const split = replaceData(source, 'inspection-data', data => {
    data.projects = Object.fromEntries(projects.map((name,i) =>
      [name,{parts:{1:part(i===1?2:1,amounts[i],i===1,i===2)}}]));
  });
  const snapshot = replaceData(split, 'snapshot', tasks => {
    tasks.length = 1;
    Object.assign(tasks[0],part(5,[34,20,19],true,false),{
      mainByDay:{[day]:4}, whole:true, trials:[['small','Sonnet','high'],['large','Opus','high']]
    });
  });
  const html = replaceData(snapshot, 'context-history-data', history => {
    const thread = history.threads[0], template = thread.events.find(e => e.kind==='call');
    history.threads = [thread];
    thread.events = [0,1,1,2,3].map((i,index) => {
      const cost = index===2?null:amounts[i][0]*1e9;
      return {...template,project:projects[i],task:1,worker:i===2,context:1000,input:1000,
        cache_read:0,cache_write_5m:0,cache_write_1h:0,output:0,model:cost?template.model:'unknown-model',
        cost,parts:cost?[cost,0,0,0,0]:null};
    });
  });
  const context = await browser.newContext({offline:true});
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', e=>errors.push(e.message));
    await page.setContent(html);
    const click = selector=>page.click(selector);
    const text = selector=>page.innerText(selector);
    const search = query=>page.fill('#projectSearch',query);
    await click('#project');
    assert.ok(await page.isHidden('#projectActivity'));
    await page.selectOption('#projectStatus','unverified');
    assert.equal(await text('#projectMatches'),'4 projects · 4 directories');
    await search(' API ');
    assert.equal(await text('#projectMatches'),'2 projects · 2 directories');
    await click('#addProjects');
    assert.equal(await text('#projectCount'),'2 selected');
    assert.match(await text('#metrics'),/\$25\.00[\s\S]*\$10\.00–\$11\.00/);
    await search('worker');
    await page.press('#projectSearch','ArrowDown');
    await page.keyboard.press('Space');
    assert.equal(await text('#projectCount'),'3 selected · 2 hidden');
    await search('none');
    assert.ok(await page.isDisabled('#addProjects'));
    assert.equal(await text('#projectCount'),'3 selected · 3 hidden');
    await page.press('#projectSearch','Enter');
    await click('#resetProjectFilters');
    assert.equal(await text('#projectCount'),'3 selected');
    assert.equal(await page.inputValue('#projectStatus'),'all');
    await click('#projectDone');
    assert.equal(await text('#project'),'3 projects');
    assert.equal(await page.locator('#projectScope .project-chip').count(),3);
    assert.match(await text('#metrics'),/\$26\.00[\s\S]*\$10\.00–\$11\.00[\s\S]*4,000 incl/);
    assert.match(await text('#overviewPricing'),/1 of 4 calls excluded.*unknown-model/);
    await click('#openMonthlySummary');
    assert.match(await text('#localNarrative'),/4 calls across 1 active task/);
    assert.match(await text('#monthMetrics'),/\$26\.00[\s\S]*\$10\.00/);
    assert.match(await text('#monthPricing'),/1 of 4 calls excluded/);
    await click('#tasksTab');
    assert.match(await text('#explorerCount'),/1 task · \$26\.00/);
    await click('#trendsTab');
    assert.match(await text('#taskAverages'),/4 calls · 1 active task/);
    assert.equal(await page.locator('#projectRows tr').count(),3);
    assert.doesNotMatch(await text('#projectRows'),/Other/);
    await page.getByRole('button',{name:'Remove api (Project 2)'}).click();
    await click('#summaryTab');
    assert.match(await text('#metrics'),/\$11\.00[\s\S]*\$3\.00–\$7\.00/);
    assert.equal(await text('#overviewPricing'),'');
    await click('#project');
    assert.equal(await page.locator('#projectOptions :checked').count(),2);
    await click('#clearProjects');
    await click('#pageTitle');
    assert.ok(await page.isHidden('#projectMenu'));
    assert.equal(await text('#project'),'All projects');
    assert.match(await text('#metrics'),/\$34\.00[\s\S]*\$14\.00–\$15\.00/);
    assert.deepEqual(errors,[]);
  } finally {
    await context.close();
  }
}

async function checkTrends(browser) {
  const context = await browser.newContext({ offline: true });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const source = fs.readFileSync(file, 'utf8');
    const copy = replaceData(source, 'inspection-data', data => {
      data.reporting.generated = '2026-02-20T16:00:00Z';
      // Move the Feb 1 worker of Task 5 to a second project, preserving its task ID.
      const day = '2026-02-01';
      const split = {days:{[day]:[1,200,1000,0,3100,150]}, pricesByDay:{[day]:[251000]},
        mainByDay:{}, gaps:{}, alternatives:{}, whole:false, flag:false};
      data.projects['Project 2 · <span>Lab</span>'] = {parts:{5:split}};
    });
    const html = replaceData(copy, 'context-history-data', history => {
      for (const thread of history.threads) {
        for (const e of thread.events) {
          if (e.kind === 'call' && e.worker) e.project = 'Project 2 · <span>Lab</span>';
          if (e.kind === 'call' && e.task === 1) e.endpoint = 'regional';
        }
      }
      // Three sessions with different spend, preserving recorded usage and owners.
      const original = history.threads.find(t => t.events.some(e => e.task === 3));
      const events = original.events.filter(e => e.task === 3);
      original.events = original.events.filter(e => e.task !== 3);
      history.threads.push({...original, n:100, label:'Session 3 · Main', events});
    });
    await page.setContent(html);
    const click = selector => page.click(selector);
    const text = selector => page.innerText(selector);
    await page.selectOption('#reportMode', 'bedrock');
    assert.match(await text('#metrics'), /Regional profiles\s+\$179\.23\s+72 identified calls/);
    await page.selectOption('#reportMode', 'api');
    await page.selectOption('#period', 'today');
    assert.match(await text('#metrics'), /1,612,088/);
    const today = await text('#metrics');
    await click('#project');
    await page.check('#projectActive');
    assert.equal(await text('#projectMatches'),'1 project · 1 directory');
    await page.selectOption('#projectStatus','unverified');
    await page.fill('#projectSearch','Lab');
    assert.ok(await page.isDisabled('#addProjects'));
    assert.equal(await text('#metrics'),today);
    await click('#resetProjectFilters');
    await click('#projectDone');
    // Review month has its own UTC window, independent of the overview dates.
    await click('#openMonthlySummary');
    await page.selectOption('#reviewMonth','2026-01');
    await click('#project');
    await page.check('#projectActive');
    assert.equal(await text('#projectActivityLabel'),'Calls in January 2026');
    assert.equal(await text('#projectMatches'),'1 project · 1 directory');
    await click('#projectDone');
    await page.selectOption('#reviewMonth','2026-02');
    await click('#project');
    assert.equal(await text('#projectMatches'),'2 projects · 2 directories');
    await click('#projectDone');
    await click('#summaryTab');
    await page.selectOption('#period', 'week');
    assert.match(await text('#metrics'), /10,234,514/);
    assert.match(await text('#driver'), /Estimated cost · Up .*2026-02-07 through 2026-02-13/);
    await page.selectOption('#period', 'rolling');
    await click('#openTrends');
    assert.match(await text('#trendDates'), /2026-01-22 to 2026-02-20 vs 2025-12-23 to 2026-01-21/);
    assert.match(await text('#trendDates'), /16:00 UTC/);
    await page.selectOption('#period', 'all');
    assert.equal(await page.locator('#projectRows tr').count(), 2);
    assert.match(await text('#projectRows'), /<span>Lab<\/span>/);
    assert.equal(await page.locator('#projectRows span').count(), 0);
    assert.match(await text('#sessionRows'), /High cost/);
    await click('#configureLimits');
    await page.fill('#dayLimit', '150');
    await page.fill('#sessionLimit', '450');
    await click('#limitForm [type=submit]');
    await click('#checkAlerts');
    assert.match(await text('#limitAlert'), /1 day at or above \$150\.00 · 1 session at or above \$450\.00/);
    assert.match(await text('#sessionRows'), /Session limit/);
    await click('#configureLimits');
    await click('#resetLimits');
    await click('#checkAlerts');
    assert.ok(await page.isHidden('#limitAlert'));
    await click('#projectRows [data-project^="Project 2"]');
    assert.match(await text('#taskAverages'), /1 call · 1 active task/);
    // Reopening with one selected project must still find the other project's calls.
    await page.selectOption('#period','2026-02');
    await click('#project');
    await page.check('#projectActive');
    assert.equal(await text('#projectMatches'),'2 projects · 2 directories');
    await page.selectOption('#projectStatus','unverified');
    await page.fill('#projectSearch','Lab');
    assert.equal(await text('#projectMatches'),'1 project · 1 directory');
    assert.ok(await page.isDisabled('#addProjects'));
    await click('#resetProjectFilters');
    await click('#projectDone');
    await page.selectOption('#period','all');
    assert.match(await text('#periodMetrics'), /4,450/);
    assert.equal(await page.locator('#projectRows tr').count(), 1);
    assert.equal(await page.locator('#projectScope span').count(), 0);
    await click('#summaryTab');
    assert.match(await text('#metrics'), /4,450 incl. cache reads/);
    assert.equal(await page.locator('#opps button').count(), 0);
    await click('#efficiencyTab');
    assert.match(await text('#efficiencyCosts'), /4,450/);
    await click('[data-pane="history"]');
    assert.match(await text('#historyFacts'), /1 call · 0 recorded/);
    await click('#trendsTab');
    await click('#sessionRows .task-link');
    assert.match(await text('#project'), /Project 2/);
    assert.ok(await page.inputValue('#taskSession'));
    assert.match(await text('#explorerCount'), /1 task/);
    await click('#explorerRows .inspect');
    assert.match(await text('#detailBody'), /1 call · 1 from subagents/);
    assert.doesNotMatch(await text('#detailBody'), /orchard · Session/);
    await click('[data-task-view="comparePanel"]');
    await click('#toggleComplete');
    await click('#close');
    await click('#trendsTab');
    await page.selectOption('#reportMode', 'task');
    assert.match(await text('#taskAverages'), /0 now/);
    await click('#allProjects');
    assert.equal(await text('#project'), 'All projects');
    assert.match(await text('#periodMetrics'), /18,800/);
    assert.match(await text('#taskAverages'), /1 now/);
    await page.selectOption('#period', '2026-02');
    assert.match(await text('#taskAverages'), /0 now/);
    assert.equal(await page.inputValue('#trendEnd'), '2026-02-20');
    await click('[data-span="7"]');
    assert.match(await text('#trendDates'), /2026-02-14 to 2026-02-20/);
    await click('#back');
    assert.match(await text('#metrics'), /18,800/);
    await page.selectOption('#period', 'week');
    assert.doesNotMatch(await text('#metrics'), /18,800/);
    const partial = await context.newPage();
    await partial.setContent(replaceData(html, 'inspection-data', data => {
      data.reporting.since = '2026-02-07T00:05:00Z';
    }));
    await partial.selectOption('#period', 'week');
    await partial.click('#openTrends');
    assert.match(await partial.innerText('#coverageNote'), /Partial or unknown/);
    assert.doesNotMatch(await partial.innerText('#periodMetrics'), /Up |Down /);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

async function checkNavigation(browser) {
  const context = await browser.newContext({ offline: true });
  try {
    const page = await context.newPage();
    const errors = [];
    page.setDefaultTimeout(5000);
    page.on('pageerror', error => errors.push(error.message));
    const html = fs.readFileSync(file, 'utf8');
    await page.setContent(html);
    const click = selector => page.click(selector);
    const text = selector => page.innerText(selector);
    await click('#settingsTab');
    await page.selectOption('#policyClass', 'exploration');
    assert.match(await text('#policyTable'), /Large\s+mid\s+high/);
    await page.fill('#queueConfidence', '0.99');
    await page.dispatchEvent('#queueConfidence', 'change');
    await page.selectOption('#queueDefault', 'pending');
    await page.fill('#reportDir', "/tmp/Lee's reports");
    await page.fill('#ratePath', '/private/special price.json');
    await page.fill('#comparisonModels', "custom\ncustom\nabc'$(exit)");
    await page.check('#embedRequests');
    assert.ok(await page.isChecked('#embedNames'));
    assert.doesNotMatch(await text('#buildCommand'), /--hide-project-names/);
    await page.uncheck('#embedNames');
    await page.selectOption('#reportMode', 'task');
    const command = await text('#buildCommand');
    assert.ok(command.includes("--from '/tmp/Lee'\\''s reports'"));
    assert.ok(command.includes("--pricing '/private/special price.json'"));
    assert.ok(command.includes("--available-model='abc'\\''$(exit)'"));
    assert.equal(command.split("--available-model='custom'").length, 2);
    assert.match(command, /--mode task.*--include-requests/);
    assert.doesNotMatch(command, /--include-project-names/);
    assert.match(command, /--hide-project-names/);
    await click('#recommendationsTab');
    assert.equal(await page.inputValue('#queueVisibility'), 'pending');
    assert.match(await text('#queueSelection'), /Confidence ≥ 0.99/);
    assert.equal(await page.locator('#rows .inspect').count(), 5);
    await click('#trendsTab');
    await click('[data-pane="outcomes"]');
    assert.match(await text('#outcomeScope'), /No linked pairs/);
    await click('#manageTrials');
    assert.ok(await page.isVisible('#myReviews'));
    assert.equal(await page.getAttribute('#recommendationsTab', 'aria-pressed'), 'true');
    await click('#tasksTab');
    await page.fill('#start', '2026-01-20');
    await page.fill('#end', '2026-01-25');
    await page.dispatchEvent('#end', 'change');
    await page.selectOption('#reportMode', 'api');
    await click('#summaryTab');
    assert.match(await text('#opps'), /No priced policy trials/);
    assert.match(await text('#metrics'), /\$16\.95/);
    assert.match(await text('#driver'), /2026-01-14 through 2026-01-19/);
    assert.equal(await page.locator('#findings button').count(), 3);
    await click('#findings [data-task]');
    assert.match(await text('#detailDates'), /2026-01-20 through 2026-01-25/);
    await click('#close');
    await click('#openTasks');
    assert.match(await text('#explorerCount'), /2 tasks/);
    await click('#clearQueueFilters');
    await click('#back');
    assert.equal(await page.inputValue('#period'), 'custom');
    assert.match(await text('#metrics'), /\$16\.95/);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

async function main() {
  assert.ok(file, 'supply the path to the generated synthetic demo HTML');
  for (const name of engines.length ? engines : ['chromium', 'firefox', 'webkit']) {
    assert.ok(enginesByName[name], `unknown browser: ${name}`);
    const browser = await enginesByName[name].launch(name === 'chrome' ? { channel: 'chrome' } : {});
    try {
      await checkSavedNarrative(browser);
      await checkProjectSelection(browser);
      await checkUnpricedSummary(browser);
      await checkPartialPricing(browser);
      await checkHistoryCases(browser);
      await checkInvestigations(browser);
      await checkReviews(browser, name);
      await checkTrends(browser);
      await checkNavigation(browser);
      await require('./dashboard-projects.cjs')(browser, file);
      await require('./dashboard-repositories.cjs')(browser);
      await require('./dashboard-reviews.cjs')(browser, file);
      await require('./dashboard-scope.cjs')(browser, file);
      for (const [width, height] of [[1440, 900], [820, 1024], [390, 844], [320, 640]]) {
        await checkViewport(browser, name, width, height);
        console.log(`${name} ${browser.version()} passed at ${width}×${height}`);
      }
    } finally {
      await browser.close();
    }
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
