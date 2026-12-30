// Exercise actual generated HTML, including the position of results after a redraw.
// The sample report has six pending suggestions, too few to turn a review page.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {openSection} = require('./dashboard-appearance.cjs');

async function visibleResult(page, result, focused = false) {
  const box = await result.boundingBox();
  const header = await page.locator('#titlebar').boundingBox();
  assert.ok(box && box.y >= header.y + header.height - 1 && box.y + box.height <= page.viewportSize().height + 1,
    'result is outside the viewport or behind the title bar');
  if (focused) assert.ok(await result.evaluate(node => node === document.activeElement));
}

async function dismiss(page, result) {
  await result.click();
  await page.click('[data-task-view="comparePanel"]');
  await page.selectOption('#decision', 'dismiss');
  await page.click('#decisionForm [type=submit]');
  await page.click('#close');
  await page.waitForSelector('#rows .inspect:focus');
}

async function checkReports(browser, dir, width, height, colorScheme) {
  const context = await browser.newContext({viewport:{width,height}, colorScheme});
  try {
    await context.route(/^https?:/i, route => route.abort());
    const page = await context.newPage();
    const errors = [];
    page.setDefaultTimeout(5000);
    page.on('pageerror', e => errors.push(e.message));
    const open = n => page.goto(pathToFileURL(path.join(dir, String(n), 'dashboard.html')).href);
    const text = s => page.innerText(s);
    const click = s => page.click(s);
    const requests = page.locator('#rows .inspect');
    const tasks = page.locator('#explorerRows .inspect');

    const brief = name => page.goto(pathToFileURL(path.join(dir, 'summaries', name+'.html')).href);
    await brief('midmonth');
    assert.match(await text('#briefTrend'), /Feb 1–15 vs Jan 1–15 \(scan day incomplete\).*tokens fell 11%/);
    assert.equal(await page.locator('.brief-project').count(), 0);
    assert.doesNotMatch(await text('#briefAction'), /ask for|list of sources/);
    assert.match(await text('#briefAction'), /Task \d+ .*savings/s);
    await brief('leaders');
    assert.match(await text('#briefTrend'), /tokens rose 13%/);
    assert.match(await text('#briefUsage'), /orchard led with 64\.8% of tokens.*exploration \(49%\)/);
    assert.match(await text('#briefUsage .task-link'), /Task 13 .*49%/);
    assert.match(await text('#briefAction'), /Task 16 .*in cider.*For this task only.*Opus 4\.1.*Sonnet 5\.5/s);
    assert.equal(await page.locator('#previewRows .project-name').first().innerText(), 'cider');
    for (const mode of ['api', 'bedrock']) {
      await page.selectOption('#reportMode', mode);
      assert.match(await text('#briefUsage'), /cider led with 63\.2% of estimated cost/);
      assert.match(await text('#briefUsage .task-link'), /Highest cost .*Task 16/);
    }
    await page.selectOption('#reportMode', 'task');
    assert.equal(await text('.brief-project'), 'orchard');
    // Unknown assignment, ties and partial pricing must not invent a cost leader.
    const outcomes = await page.evaluate(() => {
      const events = allCalls.filter(e => inPeriod(e.ts));
      const rows = rankedProjects(events);
      const usage = [events.length,23479903,0,0,0,0];
      const project = () => briefProject(rows, false, usage, null)?.textContent ?? null;
      const original = project();
      const [first, second] = rows;
      second.rank.tokens = first.rank.tokens;
      const tie = project();
      second.rank.tokens = 1;
      usage[0]++;
      const unknown = project();
      usage[0]--;
      for (const row of rows) row.rank = eventSpend(row.events);
      return {original,tie,unknown,withoutTokenRank:project()};
    });
    assert.match(outcomes.original, /orchard led with 64\.8%/);
    assert.equal(outcomes.tie, null);
    assert.equal(outcomes.unknown, null);
    assert.equal(outcomes.withoutTokenRank, outcomes.original);
    await brief('split');
    assert.doesNotMatch(await text('#previewRows'), /orchard/);
    assert.equal(await text('.brief-project'), 'orchard');
    await page.press('.brief-project','Enter');
    assert.equal(await page.inputValue('#period'), '2026-02');
    assert.equal(await text('#projectValue'), 'orchard');
    assert.equal(await text('#briefName'), 'Local summary');
    assert.equal(await page.locator('.brief-project').count(), 0);
    assert.match(await text('#briefUsage'), /Task 13 .*76%/);
    await click('#allProjects');
    assert.equal(await text('#briefName'), 'AI summary');
    await click('#briefUsage .task-link');
    assert.match(await text('#detailTitle'), /Task 13/);
    await click('#close');
    assert.match(await text('#briefAction'), /\+2 more/);
    await click('#briefDetails');
    assert.match(await text('#detailTitle'), /Task 16/);
    assert.match(await page.getAttribute('#detailTitle','aria-label'), /cider .*press .*harvest/);
    await click('#close');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

    await open(1);
    await click('#toggleBrief');
    assert.match(await text('#briefAction'), /No pending savings/);
    assert.equal(await page.locator('#briefAction a, #briefAction button').count(), 0);
    await click('#toggleBrief');
    assert.match(await text('#metrics'), /211[\s\S]*\$0\.00/);
    assert.match(await text('#metrics'), /0% of <\$0\.01 at API rates/);
    assert.match(await text('#reviewPending'), /Explore tasks/);
    await click('#reviewPending');
    assert.equal(await tasks.count(), 1);
    assert.match(await text('#explorerRows'), /No suggestion[\s\S]*Unflagged/);
    await openSection(page, '#trendsTab');
    assert.doesNotMatch(await text('#periodMetrics'), /Change unavailable/);
    await click('[data-pane="outcomes"]');
    assert.ok(await page.isHidden('#outcomeMetrics'));
    await click('#manageTrials');
    assert.ok(await page.isVisible('#explorerRows .inspect'));

    // Identical requests and service suffixes leave only the region to tell
    // the projects apart. Parent innerText also includes the clipped name.
    await open(6);
    const regional = code => 'payments-' + code + '-prod-reconciliation-service';
    const regions = ['us','eu','ap','au','uk','jp'];
    const checkRegions = async (selector, expected) => {
      const labels = page.locator(selector + ' .long-name');
      const rendered = labels.locator(width <= 820 ? '[aria-hidden="true"]:visible' : '.full-name:visible');
      assert.deepEqual((await rendered.allInnerTexts()).map(label => label.match(/^payments-(\w\w)/)?.[1]), expected);
      assert.deepEqual(await labels.locator('.full-name').allTextContents(), expected.map(regional));
    };
    await checkRegions('#previewRows', regions.slice(0,3));
    await click('#viewProjects');
    await checkRegions('#catalogRows', regions);
    await click('#back');
    await click('#project');
    await page.getByRole('checkbox',{name:regional('jp'),exact:true}).uncheck();
    await click('#projectDone');
    assert.equal(await text('#projectValue'), '5 projects');
    assert.match(await text('#metrics'), /200K[\s\S]*5 calls[\s\S]*\$0\.40/);
    await checkRegions('#projectScope', ['ap','au','eu','uk']);
    await page.getByRole('button',{name:'+1 more',exact:true}).click();
    const checkedNames = () => page.locator('#projectOptions :checked').evaluateAll(boxes => boxes.map(b => b.value).sort());
    assert.deepEqual(await checkedNames(), regions.slice(0,5).map(regional).sort());
    await click('#projectCancel');
    await click('#reviewPending');
    await checkRegions('#rows .queue-identity', regions.slice(0,5));
    assert.match(await text('#rows .queue-identity'), /Task 6 · Exploration/);
    for (const [i,code] of regions.slice(0,2).entries()) {
      await requests.nth(i).click();
      await checkRegions('#detailTitle', [code]);
      assert.ok((await text('#detailTitle')).includes('Task ' + (6-i) + ' · Exploration'));
      await click('#close');
    }
    await click('#back');
    await page.getByRole('button',{name:'Remove '+regional('eu'),exact:true}).click();
    assert.equal(await text('#projectValue'), '4 projects');
    assert.match(await text('#metrics'), /150K[\s\S]*4 calls[\s\S]*\$0\.30/);
    await click('#project');
    assert.deepEqual(await checkedNames(), ['ap','au','uk','us'].map(regional));
    await click('#projectCancel');

    await open(11);
    const fullNames = await page.locator('#previewRows .full-name').allTextContents();
    await click('#toggleBrief');
    assert.equal(await page.locator('.brief-project .long-name').getAttribute('title'), fullNames[0]);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await click('#toggleBrief');
    assert.equal(fullNames.length, 3);
    assert.equal(new Set(fullNames).size, 3);
    const names = page.locator('#previewRows .project-name');
    for (const [i, full] of fullNames.entries()) {
      const name = names.nth(i);
      assert.ok((await name.innerText()).endsWith(full.slice(-8)));
      assert.equal(await name.locator('.long-name').getAttribute('title'), full);
      assert.ok((await name.boundingBox()).height < 80, 'project name buries the next project');
    }
    await visibleResult(page, page.locator('#viewProjects'));
    await click('#project');
    assert.ok(await page.isHidden('#contextTip'));
    assert.ok(await page.isChecked('#pickerAll'));
    assert.equal(await page.locator('#projectOptions :checked').count(), 4);
    await click('#clearProjects');
    await page.getByRole('checkbox', {name:fullNames[0], exact:true}).check();
    await page.selectOption('#projectMode','directory');
    await page.keyboard.press('Escape');
    await page.waitForSelector('#projectMenu',{state:'hidden'});
    assert.equal(await text('#projectValue'),'All projects');
    assert.equal(await page.inputValue('#projectMode'),'repository');
    await click('#viewProjects');
    await page.uncheck('#catalogAll');
    for (const name of fullNames.slice(0,2)) await page.getByRole('checkbox',{name,exact:true}).check();
    await click('#applySelection');
    assert.equal(await text('#projectValue'),'2 projects');
    await click('#project');
    assert.equal(await page.locator('#projectOptions :checked').count(), 2);
    await click('#pickerAll');
    await click('#projectCancel');
    assert.equal(await text('#projectValue'),'2 projects');
    await click('#allProjects');
    await click('#reviewPending');
    const identity = page.locator('#rows .queue-identity').first();
    assert.match(await identity.innerText(), /summary-west · Task 11 · Exploration/);
    assert.equal(await identity.locator('.long-name').getAttribute('title'), fullNames[0]);
    assert.ok(await identity.evaluate(e => e.scrollWidth <= e.clientWidth + 1));
    await click('#next');
    assert.equal(await text('#page'), '11–11 of 11');
    await visibleResult(page, requests.first(), true);
    await dismiss(page, requests.first());
    assert.equal(await text('#page'), '1–10 of 10');
    await visibleResult(page, requests.last(), true);
    await click('#back');
    assert.match(await text('#metrics'), /660K[\s\S]*\$1\.32/);
    assert.match(await text('#reviewPending'), /10 tasks/);

    await open(20);
    const totals = await text('#metrics');
    assert.match(totals, /630K[\s\S]*\$1\.26/);
    await openSection(page, '#tasksTab');
    await visibleResult(page, tasks.first());
    await visibleResult(page, page.locator('#explorerRows .task-savings').first());
    await visibleResult(page, page.locator('#explorerRows .effort-recommended').first());
    if (width >= 1280) {
      await click('[aria-controls="explorerTable"]');
      const status = page.locator('#explorerRows [data-label="Review"]').first();
      assert.ok(await status.evaluate(cell => cell.getBoundingClientRect().right <=
        cell.closest('.tablewrap').getBoundingClientRect().right + 1), 'review status requires horizontal scrolling');
      await click('[aria-controls="explorerTable"]');
    }
    await click('#nextTasks');
    assert.equal(await text('#taskRange'), '11–20 of 20');
    await visibleResult(page, tasks.first(), true);
    await click('#prevTasks');
    await visibleResult(page, tasks.first(), true);
    await click('#dateFilterLabel');
    const mobile = width <= 720;
    const matches = mobile ? '#showFilterResults' : '#filterResults';
    assert.equal(await page.isVisible('#showFilterResults'), mobile);
    await page.fill('#taskSearch','no matching request');
    assert.match(await text(matches), /0 results/);
    await visibleResult(page, page.locator(matches));
    if (mobile) assert.ok(await page.isDisabled(matches));
    await click('#clearQueueFilters');
    assert.match(await text(matches), /20 results/);
    await page.selectOption('#taskThread','main');
    await page.fill('#minCalls','1');
    assert.equal(await text('#filterCaption'), 'Filters (2)');
    assert.match(await text(matches), /20 results/);
    if (mobile) {
      await page.fill('#taskSearch','20');
      assert.equal(await text(matches), 'Show 1 result');
      const [summary,show,clear] = await Promise.all(['#dateFilterLabel',matches,'#clearQueueFilters']
        .map(s => page.locator(s).boundingBox()));
      assert.ok(summary.x + summary.width <= show.x && show.x + show.width <= clear.x);
      await page.press(matches, 'Enter');
      assert.ok(await page.isHidden(matches));
      await visibleResult(page, page.locator('#explorerHeading'), true);
      await visibleResult(page, tasks.first());
      assert.equal(await tasks.count(), 1);
      assert.equal(await page.inputValue('#taskThread'), 'main');
      assert.equal(await page.inputValue('#minCalls'), '1');
      await click('#dateFilterLabel');
    }
    await click('#clearQueueFilters');
    assert.equal(await text('#filterCaption'), 'Filters');
    assert.match(await text(matches), /20 results/);
    if (mobile) {
      await click(matches);
      await visibleResult(page, tasks.first());
      await click('#dateFilterLabel');
    }
    await click('#dateFilterLabel');
    assert.equal(await text('#dateFilterLabel'), 'Filters');
    await openSection(page, '#recommendationsTab');
    assert.ok(await page.isHidden('#showFilterResults'));
    assert.equal(await page.inputValue('#queueVisibility'),'opportunities');
    await visibleResult(page, requests.first());
    await visibleResult(page, page.locator('#rows .save-cell').first());
    await click('#next');
    assert.equal(await text('#page'), '11–20 of 20');
    await visibleResult(page, requests.first(), true);
    await click('#prev');
    await visibleResult(page, requests.first(), true);
    await click('#next');
    const nextName = await requests.last().innerText();
    await dismiss(page, requests.nth(8));
    assert.equal(await text('#page'), '11–19 of 19');
    assert.equal(await requests.nth(8).innerText(), nextName);
    await visibleResult(page, requests.nth(8), true);
    await click('#back');
    assert.equal(await text('#metrics'), totals);
    assert.match(await text('#reviewPending'), /19 tasks/);
    await openSection(page, '#trendsTab');
    await click('[data-pane="outcomes"]');
    assert.match(await text('#manageTrials'), /Open my reviews/);
    await click('#manageTrials');
    assert.equal(await page.locator('#savedReviews article').count(), 1);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

module.exports = async function checkDatasets(browser) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ccmonitor-ux-'));
  try {
    execFileSync('python3', ['-B', '-S', '-c', [
      'import sys',
      'from tests.test_dashboard_datasets import generate, Path',
      'from tests.test_overview_summary import generate_briefs',
      'generate_briefs(Path(sys.argv[1]) / "summaries")',
      'for count in (1, 6, 11, 20):',
      '    if generate(Path(sys.argv[1]) / str(count), count): raise RuntimeError(count)'
    ].join('\n'), dir], {cwd:path.join(__dirname, '..')});
    await checkReports(browser, dir, 1280, 800, 'light');
    await checkReports(browser, dir, 360, 800, 'dark');
  } finally {
    fs.rmSync(dir,{recursive:true,force:true});
  }
};
