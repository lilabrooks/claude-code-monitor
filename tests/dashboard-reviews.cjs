// Offline regression checks against the synthetic orchard report. Copy the
// report so reloads exercise browser storage without touching a user's file.
const assert = require('node:assert/strict');
const {openSection} = require('./dashboard-appearance.cjs');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

async function checkReviewFeatures(browser, file) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ccmonitor-review-checks-'));
  const context = await browser.newContext();
  try {
    await context.route(/^https?:/i, route => route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const copy = path.join(dir, 'dashboard.html');
    const source = fs.readFileSync(file, 'utf8');
    // Simulate a historical selector. The CLI root resolution has separate tests.
    const previous = 'b'.repeat(64);
    fs.writeFileSync(copy, source.replace(/(id="review-settings" type="application\/json">)([^<]+)/,
      (_, tag, json) => tag + JSON.stringify({...JSON.parse(json), legacyScopes:[previous]})));
    await page.goto(pathToFileURL(copy).href);

    const openReviews = async () => {
      await openSection(page, '#recommendationsTab');
      await page.click('[data-pane="reviews"]');
    };
    const importFile = async (data, message) => {
      await page.setInputFiles('#reviewFile', {
        name:'reviews.json', mimeType:'application/json', buffer:Buffer.from(JSON.stringify(data))
      });
      await page.waitForFunction(text => el('backupStatus').textContent.includes(text), message);
    };
    const download = async selector => {
      const event = page.waitForEvent('download');
      await page.click(selector);
      return fs.readFileSync(await (await event).path(), 'utf8');
    };
    const {scope, keys} = await page.evaluate(() => ({
      scope:reviewSettings.scope, keys:Object.fromEntries(reportTasks.map(t => [t.n,t.reviewKey]))
    }));
    const plan = {model:'claude-opus-5-5',effort:'high',extra:0};
    const first = {key:keys[1],decision:'try',plan,outcome:{
      plan,later:keys[13],retries:0,corrections:0,quality:'Good',accepted:'Yes',escalation:'No'
    }};
    const second = {key:keys[2],decision:'keep',plan:null};
    const invalid = {...second,decision:'incorrect',correction:'retired'};
    const backup = {version:1,scope,records:[first,invalid,second]};
    const raw = JSON.stringify(backup,null,2);
    const seed = async text => {
      await page.evaluate(text => localStorage.setItem(storageKey,text), text);
      await page.reload();
      await openReviews();
    };
    await seed(raw);
    assert.equal(await page.locator('.review-item').count(),2);
    assert.match(await page.textContent('#reviewRecovery'), /Row 2 · Invalid task type/);
    assert.equal(await download('#reviewRecovery button'),raw);
    await page.click('#savedReviews [data-review="2"]');
    await page.selectOption('#decision','dismiss');
    await page.click('#decisionForm [type="submit"]');
    await page.click('#close');
    await page.reload();
    await openReviews();
    assert.equal(await download('#reviewRecovery button'),raw);
    const exported = JSON.parse(await download('#exportReviews'));
    assert.equal(exported.version,2);
    assert.equal(exported.records.length,2);
    assert.deepEqual(exported.records[0].outcome.followups,[]);
    assert.equal(exported.records[1].decision,'dismiss');
    assert.doesNotMatch(JSON.stringify(exported),/retired/);

    await seed(JSON.stringify({...backup,records:[invalid]}));
    assert.equal(await page.isDisabled('#exportReviews'),true);
    assert.equal(await download('#reviewRecovery button:first-of-type >> nth=0'),JSON.stringify({...backup,records:[invalid]}));
    await importFile(backup,'Imported 2 reviews');
    await importFile({...backup,records:[first,first]},'Imported 0 reviews');
    assert.match(await page.textContent('#reviewRecovery'), /Row 2 · Duplicate key/);
    await importFile({...backup,scope:'different'},'Cannot import');
    await importFile({...backup,version:999},'Cannot import');
    assert.equal(await page.isVisible('#legacyPreview'),false);
    const third = {...second,key:keys[3]};
    const old = {...backup,scope:previous,records:[{...second,decision:'dismiss'},third]};
    await importFile(old,'Preview only');
    assert.match(await page.textContent('#legacySummary'),/2 reviews.*1 existing.*2 matching/);
    await page.click('#cancelLegacy');
    assert.equal(await page.locator('.review-item').count(),2);
    await page.evaluate(({old,previous}) => {
      localStorage.setItem('ccmonitor.reviews.v1.'+previous,JSON.stringify(old));
      localStorage.setItem('ccmonitor.trends.v1.'+previous,JSON.stringify({mode:'subscription',session:3}));
    },{old,previous});
    await page.reload();
    await openReviews();
    assert.notEqual(await page.inputValue('#reportMode'),'subscription');
    assert.equal(await page.locator('.review-item').count(),2);
    await page.click('#legacySources button');
    await page.click('#confirmLegacy');
    assert.equal(await page.locator('.review-item').count(),3);
    assert.equal(await page.evaluate(key=>journal.get(key).decision,keys[2]),'keep');
    await page.reload();
    assert.equal(await page.inputValue('#reportMode'),'subscription');

    // Only the first two reviews contribute savings. The four pending tasks
    // include a sub-cent estimate, so sum before rounding to cents.
    const metricsBefore = await page.innerText('#metrics');
    assert.match(metricsBefore, /\$385\.05\s+78% of \$495\.14 at API rates/);
    const mixed = /\$124\.41 in pending savings · 2 reviewed tasks/;
    assert.match(await page.innerText('#estimateBasis'),mixed);
    assert.match(await page.innerText('#reviewPending'),/Review 4 tasks/);
    await page.selectOption('#reportMode','task');
    assert.doesNotMatch(await page.innerText('#estimateBasis'),/pending|reviewed/);
    await page.click('#apiSavings');
    assert.match(await page.innerText('#comparisonBasis'),mixed);
    await page.selectOption('#reportMode','subscription');
    assert.equal(await page.locator('#overviewReviews').count(),1);
    await page.selectOption('#period','2026-01');
    assert.match(await page.innerText('#estimateBasis'),/No pending savings · 2 reviewed tasks/);
    await page.selectOption('#period','2026-02');
    assert.doesNotMatch(await page.innerText('#estimateBasis'),/pending|reviewed/);
    await page.selectOption('#period','all');

    // Confidence hides Task 6. A broader queue view must not bring it
    // or previously reviewed suggestions back into the pending amount.
    await page.evaluate(() => {
      preferences.confidence=0.9;
      el('queueVisibility').value='all';
      render();
    });
    assert.equal(await page.innerText('#metrics'),metricsBefore);
    assert.match(await page.innerText('#estimateBasis'),/\$124\.33 in pending savings · 2 reviewed tasks/);
    await page.click('#reviewPending');
    assert.equal(await page.inputValue('#queueVisibility'),'opportunities');
    assert.deepEqual(await page.locator('#rows .inspect').evaluateAll(nodes=>nodes.map(n=>n.dataset.task)),
      ['16','13','10']);
    await page.click('#back');

    // A missing price and a range leave only Tasks 16 and 10 in the queue.
    await page.evaluate(() => {
      byNumber.get(13).task.pricesByDay['2026-02-09']=[null,null];
      const task=byNumber.get(16).task;
      task.trials=[['small','Sonnet','medium'],['large','Opus','high']];
      task.pricesByDay['2026-02-18']=[10e9,2e9,4e9];
      render();
    });
    assert.match(await page.innerText('#estimateBasis'),/\$6\.01–\$8\.01 in pending savings on matched calls/);
    assert.match(await page.innerText('#reviewPending'),/Review 2 tasks/);
    await page.reload();
    await openReviews();

    // Link a later corrective task through the UI. This is synthetic money in
    // nanodollars, so a rounding error in the displayed sum is detectable.
    await page.evaluate(() => {
      for(const [id,cost] of [[13,274000000],[14,644000000]]){
        callsByTask.get(id).forEach((e,i)=>{e.cost=i===0?cost:0});
      }
    });
    await page.click('#savedReviews [data-outcome]');
    await page.selectOption('#followupTask',keys[14]);
    await page.click('#addFollowup');
    assert.match(await page.innerText('#followupTotals'),/Attempt \$0\.274.*Task 14.*\$0\.644.*Combined \$0\.918/);
    assert.equal(await page.locator('#followupTask option[value="'+keys[14]+'"]').count(),0);
    await page.click('#followupList button');
    assert.match(await page.innerText('#followupTotals'),/Unlinked costs are unknown/);
    await page.selectOption('#followupTask',keys[14]);
    await page.click('#addFollowup');
    await page.click('#saveOutcome');
    await page.click('#close');
    const linked = JSON.parse(await download('#exportReviews'));
    assert.deepEqual(linked.records[0].outcome.followups,[keys[14]]);
    await openSection(page, '#trendsTab');
    await page.click('[data-pane="outcomes"]');
    assert.match(await page.innerText('#outcomeGroups'),/Combined \$0\.918/);
    assert.equal(await page.innerText('#outcomeMetrics article:first-child strong'),'0 / 1');
    await page.reload();
    await openReviews();
    assert.match(await page.innerText('#savedReviews'),/Follow-up \(Task 14\)/);
    await page.evaluate(()=>localStorage.removeItem(storageKey));
    await page.reload();
    await openReviews();
    await importFile(linked,'Imported 3 reviews');
    assert.match(await page.innerText('#savedReviews'),/Follow-up \(Task 14\)/);
    const badLinks = {...first.outcome,followups:[keys[13]]};
    await importFile({...linked,records:[{...first,outcome:badLinks}]},'Cannot import');
    assert.match(await page.textContent('#reviewRecovery'),/Invalid follow-up task/);

    // Exercise combinations without writing any synthetic observations back.
    const metrics = await page.evaluate(({first,second,keys}) => {
      const o = {...first.outcome,followups:[]};
      const summarize = (one,two) => {
        const rows=[{...first,outcome:{...o,...one}}];
        if(two)rows.push({...second,outcome:{...o,...two}});
        journal=new Map(rows.map(r=>[r.key,r]));
        renderOutcomes();
        return [el('outcomeMetrics').querySelector('strong').textContent,el('outcomeExclusions').textContent,
          el('outcomeMetrics').textContent,el('outcomeGroups').textContent];
      };
      const result = {
        unverified:summarize({later:keys[2]},{plan:null}),
        pass:summarize({}), effort:summarize({plan:{...o.plan,model:''}}),
        repeated:summarize({},{followups:[keys[14]]}),
        shared:summarize({followups:[keys[14]]},{later:keys[14]}),
        unknown:summarize({escalation:'Unknown'},{accepted:'Unsure'}),
        retries:summarize({retries:1},{corrections:1}), escalated:summarize({escalation:'Yes'})
      };
      // A successful but more expensive trial plus a cheaper failed trial.
      const original = callsByTask.get(13)[0];
      const price=original.cost;
      original.cost=130000000000;
      result.costly=summarize({accepted:'No'},{});
      original.cost=price;
      const effort=original.effort;
      original.effort='unset';
      result.unset=summarize({});
      original.effort=effort;
      const model=original.model;
      original.model='other';
      result.mixed=summarize({});
      original.model=model;
      original.cost=null;
      result.missing=summarize({});
      original.cost=price;
      reviewTasks.get(keys[13]).whole=false;
      callsByTask.get(14)[0].cost=null;
      result.split=summarize({followups:[keys[14]]});
      return result;
    }, {first,second,keys});
    assert.match(metrics.unverified[1],/Later settings differ.*No saved plan/);
    assert.match(metrics.unverified[2],/No verified trials/);
    assert.equal(metrics.pass[0],'1 / 1');
    assert.equal(metrics.costly[0],'0 / 2');
    assert.equal(metrics.retries[0],'0 / 2');
    assert.equal(metrics.escalated[0],'0 / 1');
    assert.match(metrics.unknown[2],/2 with unknown/);
    assert.equal(metrics.unknown[0],'0 / 2');
    assert.match(metrics.effort[1],/Effort only/);
    assert.match(metrics.mixed[1],/Later settings differ/);
    assert.match(metrics.unset[1],/Unrecorded/);
    assert.match(metrics.missing[1],/Missing prices/);
    assert.match(metrics.split[1],/Incomplete/);
    assert.match(metrics.split[3],/Partial/);
    assert.match(metrics.repeated[3],/Shared across attempts · Task 13/);
    assert.match(metrics.shared[3],/Shared across attempts · Task 14/);

    await seed('broken json');
    assert.equal(await page.isDisabled('#exportReviews'),true);
    assert.equal(await download('#reviewRecovery button >> nth=0'),'broken json');
    await importFile(backup,'Imported 2 reviews');
    assert.equal(await page.evaluate(()=>localStorage.getItem(storageKey)),'broken json');
    assert.deepEqual(errors,[]);
  } finally {
    await context.close();
    fs.rmSync(dir,{recursive:true,force:true});
  }
}
module.exports = checkReviewFeatures;
if (require.main === module) {
  const [file,...names] = process.argv.slice(2);
  const playwright = require('playwright-core');
  (async () => {
    for (const name of names.length ? names : ['chromium']) {
      const browser = await playwright[name].launch();
      try { await checkReviewFeatures(browser,file); }
      finally { await browser.close(); }
      console.log(name+' passed review checks');
    }
  })().catch(error=>{console.error(error);process.exitCode=1});
}
