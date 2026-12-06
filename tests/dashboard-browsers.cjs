// Optional browser QA. Generate the README demo first, then run from the checkout:
//   node tests/dashboard-browsers.cjs out/demo/dashboard.html
// Requires playwright-core and its matching Chromium, Firefox and WebKit browsers.
// Pass engine names after the HTML path to select a subset, or "chrome" for installed
// Google Chrome. Set CCM_SCREENSHOTS to an existing directory to save visual evidence.
const assert = require('node:assert/strict');
const path = require('node:path');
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
    const minHeight = width <= 720 ? 44 : 36;
    for (const select of await page.locator('.filters select, #queueSort').all()) {
      assert.ok((await select.boundingBox()).height >= minHeight, 'dropdown is too short');
    }
    assert.match(await text('#cards'), /\$495\.14/);
    assert.match(await text('#cards'), /\$385\.05/);
    assert.match(await text('#cards'), /44,232,069/);
    await saveView(page, engine, width, 'overview');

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

async function main() {
  assert.ok(file, 'supply the path to the generated synthetic demo HTML');
  for (const name of engines.length ? engines : ['chromium', 'firefox', 'webkit']) {
    assert.ok(enginesByName[name], `unknown browser: ${name}`);
    const browser = await enginesByName[name].launch(name === 'chrome' ? { channel: 'chrome' } : {});
    try {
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
