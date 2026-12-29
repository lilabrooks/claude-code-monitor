// Exercise the same navigation controls on the desktop and in the modal drawer.
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

async function openSection(page, selector) {
  if (!await page.isVisible(selector)) await page.click('#navToggle');
  await page.click(selector);
}

async function saveFailure(page, view) {
  if (!process.env.CCM_FAILURE_SCREENSHOTS || !page || page.isClosed()) return;
  try {
    const engine = page.context().browser().browserType().name();
    const filename = engine + '-' + page.viewportSize().width + '-' + view + '.png';
    await page.screenshot({path:path.join(process.env.CCM_FAILURE_SCREENSHOTS,filename), timeout:3000});
  } catch (error) {
    console.warn('Could not capture failure screenshot:', error.message);
  }
}

async function checkAppearance(browser, file) {
  const context = await browser.newContext({viewport:{width:1280,height:820}, colorScheme:'light'});
  let page;
  try {
    await context.route(/^https?:/i, route => route.abort());
    page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(pathToFileURL(path.resolve(file)).href);
    const click = selector => page.click(selector);
    const background = selector => page.locator(selector).first().evaluate(el => getComputedStyle(el).backgroundColor);
    const expectDark = async (selector, dark) => {
      const color = await background(selector);
      assert.equal(color.startsWith('rgb('),true,selector+' has transparent background '+color);
      assert.equal(Number(color.match(/[0-9]+/)[0]) < 128,dark,selector+' '+color);
    };
    const expanded = () => page.getAttribute('#navToggle','aria-expanded');
    const width = () => page.locator('main').evaluate(el => el.getBoundingClientRect().width);
    const initial = await width();
    const totals = await page.innerText('#metrics');
    assert.equal(await expanded(),'true');
    assert.ok(await page.isVisible('#sidebar'));
    await click('#navToggle');
    assert.equal(await expanded(),'false');
    assert.ok(await page.isHidden('#sidebar'));
    assert.ok(await width() > initial);
    await click('#navToggle');
    assert.equal(await page.inputValue('#appearance'),'system');
    await expectDark('.hero',false);
    await page.hover('#metrics .headline:last-child .help');
    await page.waitForSelector('#contextTip');
    assert.match(await page.innerText('#contextTip'), /subscription bill or quota/);
    // Move directly from one help icon to another without clicking.
    await page.hover('#metrics .headline:first-child .help');
    await page.waitForSelector('#metrics .headline:first-child [aria-describedby="contextTip"]');
    assert.match(await page.innerText('#contextTip'), /input, output and cached tokens/);
    await page.keyboard.press('Escape');
    await page.waitForSelector('#contextTip',{state:'hidden'});
    await page.emulateMedia({colorScheme:'dark'});
    await page.waitForFunction(() => matchMedia('(prefers-color-scheme:dark)').matches);
    for (const el of ['html','#titlebar','#sidebar','.hero','#period','#projectPreview']) await expectDark(el,true);
    await click('#appearanceButton');
    await click('#appearancePanel [value=light]');
    await page.keyboard.press('Escape');
    assert.equal(await page.inputValue('#appearance'),'light');
    await expectDark('.hero',false);
    await page.reload();
    await expectDark('.hero',false);
    assert.ok(await page.isChecked('#appearancePanel [value=light]'));
    await openSection(page,'#settingsTab');
    await page.selectOption('#appearance','dark');
    await page.emulateMedia({colorScheme:'light'});
    await expectDark('#settings .panel',true);
    await page.reload();
    await expectDark('.hero',true);
    assert.equal(await page.innerText('#metrics'),totals);
    await click('#project');
    await expectDark('#projectMenu',true);
    await page.keyboard.press('Escape');
    await click('#reviewPending');
    const taskName = await page.innerText('#rows .queue-identity');
    await click('#rows .inspect');
    await expectDark('#detail',true);
    await click('[data-task-view="comparePanel"]');
    const checkTaskHeader = async () => {
      const dialog = page.getByRole('dialog',{name:taskName,exact:true});
      assert.equal(await page.innerText('#detailTitle'),taskName);
      assert.ok(await dialog.evaluate(node => {
        node.scrollTop = node.scrollHeight;
        const bounds = selector => node.querySelector(selector).getBoundingClientRect();
        const bar = bounds('.titlebar'), title = bounds('#detailTitle'), close = bounds('#close');
        return node.scrollTop > 0 && Math.abs(bar.top - node.getBoundingClientRect().top - node.clientTop) < 1 &&
          title.right <= close.left && title.top >= bar.top && title.bottom <= bar.bottom &&
          close.right <= node.getBoundingClientRect().right;
      }), 'the task heading and Close must stay together at the top while scrolling');
    };
    await checkTaskHeader();
    await page.setViewportSize({width:390,height:700});
    await page.waitForSelector('#navToggle[aria-expanded=false]');
    await checkTaskHeader();
    await click('#close');
    await click('#navToggle');
    assert.equal(await expanded(),'true');
    assert.ok(await page.isVisible('#navDrawer:modal'));
    assert.ok(await page.isVisible('#recommendationsTab:focus'));
    await page.keyboard.press('Escape');
    await page.waitForSelector('#navDrawer:modal',{state:'hidden'});
    await page.waitForSelector('#navToggle[aria-expanded=false]');
    await openSection(page,'#trendsTab');
    assert.ok(await page.isHidden('#navDrawer'));
    assert.equal(await page.innerText('#pageTitle'),'Trends');
    await click('#navToggle');
    await page.setViewportSize({width:1024,height:780});
    await page.waitForSelector('body > #sidebar');
    assert.equal(await page.locator('.primary-nav').count(),1);
    assert.ok(await page.isVisible('#trendsTab[aria-pressed=true]'));
    await click('#appearanceButton');
    await click('#appearancePanel [value=system]');
    await expectDark('#trends',false);
    await page.addInitScript(() => Object.defineProperty(window,'localStorage',{get(){throw Error('Denied')}}));
    await page.reload();
    await click('#appearanceButton');
    await click('#appearancePanel [value=dark]');
    assert.match(await page.innerText('#appearanceStatus'),/this tab only/);
    await expectDark('.hero',true);
    assert.deepEqual(errors,[]);
  } catch (error) {
    await saveFailure(page, 'appearance');
    throw error;
  } finally {
    await context.close();
  }
}

module.exports = {openSection, checkAppearance, saveFailure};
