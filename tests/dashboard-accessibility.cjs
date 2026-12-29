// Inject the pinned test dependency into the synthetic demo only. The shipped
// HTML still runs entirely offline and has no dependency on the test driver.
const assert = require('node:assert/strict');
const {pathToFileURL} = require('node:url');
const {saveFailure} = require('./dashboard-appearance.cjs');

const sections = ['Overview','Projects','Tasks','Trends','Efficiency','Recommendations','Settings'];

async function audit(page, label) {
  const result = await page.evaluate(async () => {
    const {violations, passes} = await axe.run(document, {
      runOnly: {type:'tag', values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']},
    });
    return {
      contrast: passes.some(rule => rule.id === 'color-contrast'),
      issues: violations.flatMap(rule => rule.nodes.slice(0,3).map(node =>
        rule.id + ' ' + node.target.join(' ') + ' — ' + node.failureSummary)),
    };
  });
  assert.equal(result.issues.length, 0, label + '\n' + result.issues.join('\n'));
  assert.ok(result.contrast, label + ' did not exercise text contrast');
}

async function checkNavigation(browser, file, viewport, colorScheme) {
  const mobile = viewport.width < 1024;
  const page = await browser.newPage({viewport, colorScheme, offline:true});
  page.setDefaultTimeout(5000);
  let label = 'Initial load';
  try {
    await page.goto(pathToFileURL(file).href);
    await page.addScriptTag({path:require.resolve('axe-core/axe.min.js')});
    const toggle = page.getByRole('button', {name:'Toggle sidebar', exact:true});
    const nav = page.getByRole('navigation', {name:'Main navigation'});
    const focused = locator => locator.evaluate(node => node === document.activeElement);
    // Enter each section through the actual tab order. A mobile selection
    // closes the drawer and returns focus to the toggle for the next visit.
    await page.keyboard.press('Tab');
    for (const name of sections) {
      label = name + ' (' + viewport.width + 'px, ' + colorScheme + ')';
      if (mobile) {
        assert.ok(await focused(toggle), label + ' sidebar toggle lost focus');
        await page.keyboard.press('Enter');
      }
      if (name !== sections[0]) await page.keyboard.press('Tab');
      const control = nav.getByRole('button', {name, exact:true});
      assert.ok(await focused(control), label + ' is out of the tab order');
      await page.keyboard.press('Enter');
      assert.ok(await page.getByRole('heading', {name,level:1,exact:true}).isVisible(), label);
      if (mobile) assert.ok(await focused(toggle), label + ' did not restore focus');
      if (name === 'Trends') {
        assert.ok(await page.getByRole('group', {name:'Period ending on selected date'}).isVisible());
      }
      await audit(page, label);
    }
  } catch (error) {
    await saveFailure(page, 'accessibility');
    throw new Error(label + ' accessibility check failed', {cause:error});
  } finally {
    await page.close();
  }
}

module.exports = async function checkAccessibility(browser, file) {
  for (const viewport of [{width:1280,height:800}, {width:360,height:800}]) {
    for (const colorScheme of ['light','dark']) {
      await checkNavigation(browser, file, viewport, colorScheme);
    }
  }
  console.log('Keyboard and accessibility checks passed in all seven sections, desktop and mobile, light and dark');
};
