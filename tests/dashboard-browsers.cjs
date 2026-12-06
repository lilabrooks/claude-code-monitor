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
    const detailsTab = page.locator('#detailsTab');
    const back = page.locator('#back');
    const period = page.locator('#period');
    const pane = name => page.locator('[data-pane="' + name + '"]');
    assert.equal(await summaryTab.getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#details').isVisible(), false);
    assert.equal(await period.inputValue(), 'all');
    assert.match(await text('#metrics'), /\$495\.14/);
    assert.match(await text('#metrics'), /\$385\.05/);
    assert.match(await text('#metrics'), /44,232,069/);
    assert.match(await text('#breakdown'), /14,194,793/);
    assert.ok(await page.locator('#opps button').count() <= 3);
    await saveView(page, engine, width, 'overview');

    const opportunity = page.locator('#opps button[data-month="2026-01"][data-kind="exploration"]');
    await opportunity.scrollIntoViewIfNeeded();
    const initialScroll = await page.evaluate(() => scrollY);
    await opportunity.click();
    assert.equal(await detailsTab.getAttribute('aria-pressed'), 'true');
    assert.equal(await pane('queue').getAttribute('aria-pressed'), 'true');
    assert.equal(await period.inputValue(), '2026-01');
    assert.equal(await page.locator('#cls').inputValue(), 'exploration');
    assert.equal(await page.locator('#queueSort').inputValue(), 'saveDesc');
    const sortBox = await page.locator('#queueSort').boundingBox();
    const clearBox = await page.locator('#clearQueueFilters').boundingBox();
    assert.ok(Math.abs(sortBox.y + sortBox.height - clearBox.y - clearBox.height) < 2,
      'Clear filters must align with the sort dropdown');
    assert.ok(clearBox.x >= sortBox.x + sortBox.width - 1);
    assert.match(await text('#queueOrigin'), /Summary/i);
    assert.equal(await page.locator('#rows .inspect').count(), 1);
    assert.match(await text('#rows .inspect'), /72 archived block exports/);
    assert.match(await text('#rows .actual-est'), /\$179\.23/);
    assert.match(await text('#rows .trial-est'), /\$23\.57/);
    await back.click();
    assert.equal(await summaryTab.getAttribute('aria-pressed'), 'true');
    assert.equal(await period.inputValue(), 'all');
    assert.equal(await opportunity.evaluate(el => el === document.activeElement), true);
    assert.ok(Math.abs(await page.evaluate(() => scrollY) - initialScroll) <= 2, 'Back lost Summary scroll');

    await period.selectOption('2026-02');
    assert.match(await text('#metrics'), /\$178\.04/);
    await click('#openMonthlySummary');
    assert.equal(await pane('monthly').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#reviewMonth').inputValue(), '2026-02');
    assert.equal(await page.locator('#narrativeCard').evaluate(el => el === document.activeElement), true);
    assert.equal(await page.locator('#summaryCommand').isVisible(), true);
    await back.click();
    assert.equal(await page.locator('#openMonthlySummary').evaluate(el => el === document.activeElement), true);
    assert.equal(await period.inputValue(), '2026-02');
    const february = page.locator('#opps button[data-month="2026-02"][data-kind="chore"]');
    await february.click();
    await click('#clearQueueFilters');
    assert.equal(await page.locator('#cls').inputValue(), '');
    assert.equal(await page.locator('#summary').isVisible(), false);
    await back.click();
    assert.equal(await period.inputValue(), '2026-02', 'clearing queue filters changed the saved Summary');
    assert.equal(await february.evaluate(el => el === document.activeElement), true);
    await period.selectOption('all');
    await detailsTab.click();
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
    await pane('monthly').click();
    assert.equal(await page.locator('#contextHistory').isVisible(), false);
    assert.equal(await page.locator('#monthlyReview').isVisible(), true);
    await pane('history').focus();
    await page.keyboard.press('Space');
    assert.equal(await page.locator('#monthlyReview').isVisible(), false);
    assert.equal(await pane('monthly').getAttribute('aria-pressed'), 'false');
    assert.equal(await page.locator('#contextHistory').isVisible(), true);
    assert.equal(await page.locator('#historyThread').inputValue(), String(worker.n));
    await pane('monthly').click();
    await page.selectOption('#reviewMonth', '2026-02');
    assert.match(await text('#monthlyDates'), /2026-02-01 through 2026-02-28 compared with 2026-01-01 through 2026-01-31/);
    assert.match(await text('#monthMetrics'), /Cache reads/);
    assert.match(await text('#monthDrivers'), /per task/);
    assert.match(await text('#monthDrivers'), /largest change/);
    assert.equal(await page.locator('#modelHelp').isVisible(), true);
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
    assert.match(await page.locator('#monthlyNarrative').innerText(), /two flagged chores/);
    assert.match(await page.locator('#reviewModel').innerText(), /synthetic-sonnet/);
    assert.equal(await page.locator('#modelHelp').isVisible(), false);
    await page.selectOption('#reviewMonth', '2026-01');
    assert.equal(await page.locator('#monthlyComment').isVisible(), false);
    assert.match(await page.locator('#previewCommand').innerText(), /--preview-month 2026-01/);
  } finally {
    await context.close();
  }
}

async function checkUnpricedSummary(browser) {
  const html = fs.readFileSync(file, 'utf8');
  const unpriced = replaceData(html, 'snapshot', tasks => {
    for (const task of tasks) {
      for (const prices of Object.values(task.pricesByDay)) prices.fill(null);
    }
  });
  const local = replaceData(unpriced, 'monthly-reviews', months => {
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
    assert.equal(await page.locator('#opps button').count(), 0);
    await page.locator('#detailsTab').click();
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
      await page.locator('#detailsTab').click();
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

async function main() {
  assert.ok(file, 'supply the path to the generated synthetic demo HTML');
  for (const name of engines.length ? engines : ['chromium', 'firefox', 'webkit']) {
    assert.ok(enginesByName[name], `unknown browser: ${name}`);
    const browser = await enginesByName[name].launch(name === 'chrome' ? { channel: 'chrome' } : {});
    try {
      await checkSavedNarrative(browser);
      await checkUnpricedSummary(browser);
      await checkHistoryCases(browser);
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
