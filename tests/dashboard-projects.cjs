// Keep the file URL constant. Project order, available directories and privacy
// options may change between scans, while browser storage stays in place.
const assert = require('node:assert/strict');
const {openSection} = require('./dashboard-appearance.cjs');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

module.exports = async function checkProjectGroups(browser, file) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ccmonitor-groups-'));
  const context = await browser.newContext({viewport:{width:360,height:740}});
  try {
    await context.route(/^https?:\/\//i, route => route.abort());
    const page = await context.newPage();
    const errors = [];
    page.setDefaultTimeout(5000);
    page.on('pageerror', e=>errors.push(e.stack));
    const scan = async (params='')=>{
      execFileSync('python3',['-B','-S','-c',
        'import sys; from tests.test_project_identity import *; scan(Path(sys.argv[1]),'+params+')',dir],
        {cwd:path.join(__dirname, '..')});
      if(page.url()==='about:blank')await page.goto(pathToFileURL(path.join(dir,'dashboard.html')).href);
      else await page.reload();
      assert.deepEqual(errors,[]);
    };
    const click = selector=>page.click(selector);
    const text = selector=>page.innerText(selector);
    const group = 'API & <UI> with a long name for the narrow project picker';
    const load = async ()=>{
      await click('#project');
      await click('#projectGroups summary');
      await page.selectOption('#savedProjectGroup', group);
    };
    const checkDiagnostics = async n=>{
      for(const id of ['errors','results','compactions']){
        assert.match(await text('#eff-'+id+' summary'),new RegExp('\\b'+n+' '));
      }
    };
    await scan();
    await openSection(page, '#efficiencyTab');
    await checkDiagnostics(4);
    await click('#project');
    await click('#clearProjects');
    await click('#projectOptions input[value="api (Project 1)"]');
    await checkDiagnostics(4);
    await click('#projectDone');
    await checkDiagnostics(1);
    assert.match(await text('#efficiencyStatus'),/Omitted 3 diagnostic events/);
    await click('[data-pane="history"]');
    assert.match(await text('#historyStatus'),/Omitted 1 compaction/);
    assert.match(await text('#historyRows'),/Before: 100/);
    assert.doesNotMatch(await text('#historyRows'),/Before: 10[123]/);
    await click('#project');
    await click('#projectOptions input[value="ui"]');
    await click('#projectGroups summary');
    await page.fill('#projectGroupName',group);
    await click('#saveProjectGroup');
    assert.match(await text('#projectGroupStatus'),/Saved 2 projects/);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.ok(await page.locator('.project-body').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    const stored = await page.evaluate(()=>localStorage.getItem(Object.keys(localStorage).find(k=>k.startsWith('ccmonitor.groups.'))));
    assert.doesNotMatch(stored,/\/private|Project 1|encoded-folder/);
    assert.equal(JSON.parse(stored)[0].ids.length,2);
    await scan('(SECOND, WORKER, FIRST), hidden=True');
    await load();
    await click('#applyProjectGroup');
    await click('#projectDone');
    assert.deepEqual(await page.locator('.project-chip').allTextContents(),['Project 3','Project 2']);
    assert.match(await text('#metrics'),/\$1\.60/);
    await scan('(FIRST, SECOND)');
    await load();
    assert.match(await text('#projectGroupStatus'),/1 of 2 projects missing/);
    assert.equal(await text('#projectValue'),'All projects');
    await click('#applyProjectGroup');
    await click('#projectDone');
    assert.match(await text('#projectScope'),/1 group member missing/);
    assert.match(await text('#metrics'),/\$0\.40/);
    await scan('(SECOND,)');
    await load();
    assert.match(await text('#projectGroupStatus'),/2 of 2 projects missing/);
    assert.ok(await page.isDisabled('#applyProjectGroup'));
    await click('#deleteProjectGroup');
    await click('#deleteProjectGroup');
    await page.reload();
    assert.equal(await page.locator('#savedProjectGroup option').count(),1);
    await page.addInitScript(()=>Object.defineProperty(window,'localStorage',{get(){throw Error('blocked')}}));
    await scan('legacy=True');
    await openSection(page, '#efficiencyTab');
    await checkDiagnostics(4);
    await click('#project');
    await click('#clearProjects');
    await click('#projectOptions input[value="api (Project 1)"]');
    await checkDiagnostics(4);
    await click('#projectDone');
    await checkDiagnostics(0);
    assert.match(await text('#efficiencyStatus'),/Omitted 12 diagnostic events/);
    await click('#project');
    await click('#projectGroups summary');
    assert.match(await text('#projectGroupStorage'),/only until this tab/);
    await page.fill('#projectGroupName',group);
    await click('#saveProjectGroup');
    await click('#pickerAll');
    await click('#projectDone');
    await checkDiagnostics(4);
    await click('#project');
    await click('#applyProjectGroup');
    await click('#projectDone');
    await checkDiagnostics(0);
    assert.deepEqual(errors,[]);
  } finally {
    await context.close();
    fs.rmSync(dir,{recursive:true,force:true});
  }
};
