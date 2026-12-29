// Local review journal. Only scoped keys, choices and user answers are stored.
// Monetary comparisons are always recomputed from the active report.
const reviewSettings=JSON.parse(el('review-settings').textContent);
const reviewIndex=rows=>new Map(rows.filter(t=>t.reviewKey).map(t=>[t.reviewKey,t]));
const reportReviewTasks=reviewIndex(reportTasks);
let reviewTasks=reportReviewTasks;
const storageKey='ccmonitor.reviews.v1.'+reviewSettings.scope;
const decisionLabels={try:'Try next time',keep:'Keep current configuration',incorrect:'Incorrect classification',dismiss:'Dismissed'};
let journal=new Map(),storageAvailable=true,reviewTask,reviewEvents;
const validKey=k=>typeof k==='string'&&/^[0-9a-f]{64}$/.test(k);
const validCount=n=>Number.isSafeInteger(n)&&n>=0;
function checkedPlan(p){
 if(p===null)return null;
 if(typeof p.model!=='string'||!['',...reviewSettings.efforts].includes(p.effort)||
    !Number.isFinite(p.extra)||p.extra<0||p.extra>10000)throw Error('Invalid scenario');
 return {model:p.model,effort:p.effort,extra:p.extra};
}
function checkedRecord(r,version=2){
 if(!r||!validKey(r.key)||typeof r.decision!=='string'||!(r.decision===''||Object.hasOwn(decisionLabels,r.decision))||
    (!r.decision&&!r.outcome&&r.complete!==true)||('complete' in r&&typeof r.complete!=='boolean'))throw Error('Invalid review');
 const plan=checkedPlan(r.plan);
 if((r.decision==='try')!==!!plan)throw Error('Missing or unexpected plan');
 const correction=r.decision==='incorrect'?r.correction:'';
 if(!['',...reviewSettings.classes].includes(correction))throw Error('Invalid task type');
 let outcome=null;
 if(r.outcome!=null){
  const {later,retries,corrections,escalation,quality,accepted}=r.outcome;
  const before=reportReviewTasks.get(r.key),after=reportReviewTasks.get(later);
  if(!validKey(later)||later===r.key||(before&&after&&after.requested<=before.requested)||
     !validCount(retries)||!validCount(corrections)||!['Yes','No','Unknown'].includes(escalation)||
     !['Excellent','Good','Fair','Poor','Unusable'].includes(quality)||!['Yes','No','Unsure'].includes(accepted))
   throw Error('Invalid outcome');
  const followups=version===1&&r.outcome.followups===undefined?[]:r.outcome.followups;
  if(!Array.isArray(followups)||new Set(followups).size!==followups.length)throw Error('Invalid or duplicate follow-up');
  for(const key of followups){
   const linked=reportReviewTasks.get(key);
   if(!validKey(key)||key===r.key||key===later||(linked&&(after||before)&&linked.requested<=(after||before).requested))
    throw Error('Invalid follow-up task');
  }
  outcome={later,retries,corrections,escalation,quality,accepted,plan:checkedPlan(r.outcome.plan),followups};
 }
 return {key:r.key,decision:r.decision,plan,correction,outcome,complete:r.complete===true};
}
// The v1 storage slot remains discoverable. Only the envelope version changes.
const legacyScopes=new Set(reviewSettings.legacyScopes||[]);
legacyScopes.delete(reviewSettings.scope);
function readJournal(text,allowLegacy=false){
 const data=JSON.parse(text);
 if(![1,2].includes(data?.version)||!Array.isArray(data.records))throw Error('Unsupported backup format');
 if(data.scope!==reviewSettings.scope&&!(allowLegacy&&legacyScopes.has(data.scope)))throw Error('Different collection');
 const records=new Map(),issues=[];
 data.records.forEach((entry,index)=>{
  try{
   const r=checkedRecord(entry,data.version);
   if(records.has(r.key))throw Error('Duplicate key, kept the first valid review');
   records.set(r.key,r);
  }catch(error){
   issues.push('Row '+(index+1)+' · '+(error instanceof TypeError?'Invalid review':error.message));
  }
 });
 return {records,issues,scope:data.scope};
}
function journalJSON(records){
 return JSON.stringify({version:2,scope:reviewSettings.scope,records:[...records.values()]});
}
function useMemory(){
 storageAvailable=false;
 const warning='Browser storage unavailable or unreadable. Changes last only in this tab. Export a backup from My reviews before closing.';
 el('storageWarning').textContent=warning;
 el('reviewWarning').textContent=warning;
}
function downloadReviews(text,name){
 const url=URL.createObjectURL(new Blob([text],{type:'application/json'})),link=document.createElement('a');
 link.href=url;
 link.download=name;
 link.click();
 setTimeout(()=>URL.revokeObjectURL(url),30000);
}
// Keep rejected input separate from clean exports. Never replace a damaged
// browser journal until the exact original has been archived successfully.
const recoveryKey=storageKey+'.recovery',originals=new Set();
let damagedJournal=null;
function offerOriginal(text,issues,source){
 if(originals.has(text))return;
 originals.add(text);
 const section=el('reviewRecovery'),item=document.createElement('div');
 section.hidden=false;
 item.innerHTML='<details><summary>'+escapeText(source)+' · '+quantity(issues.length,'issue')+'</summary><ol>'+
  issues.map(reason=>'<li>'+escapeText(reason)+'</li>').join('')+'</ol></details>'+
  '<button type="button">Download private original</button>';
 item.querySelector('button').onclick=()=>downloadReviews(text,'ccmonitor-private-original.json');
 section.append(item);
}
function loadJournal(){
 const text=localStorage.getItem(storageKey);
 damagedJournal=null;
 if(text===null)return new Map();
 try{
  const {records,issues}=readJournal(text);
  if(issues.length){
   offerOriginal(text,issues,'Saved reviews · skipped invalid rows');
   damagedJournal=text;
  }
  return records;
 }catch(error){
  offerOriginal(text,['Cannot read this format or collection. Original left untouched.'],'Saved reviews');
  throw error;
 }
}
function readArchive(){
 const saved=JSON.parse(localStorage.getItem(recoveryKey)??'[]');
 if(!Array.isArray(saved)||!saved.every(text=>typeof text==='string'))throw Error('Invalid archive');
 return saved;
}
try{
 journal=loadJournal();
 for(const text of readArchive())offerOriginal(text,readJournal(text).issues,'Archived reviews · skipped invalid rows');
}catch{useMemory()}
function storeJournal(next){
 if(storageAvailable){
  try{
   if(damagedJournal!==null){
    const saved=readArchive();
    if(!saved.includes(damagedJournal))localStorage.setItem(recoveryKey,JSON.stringify([...saved,damagedJournal]));
    damagedJournal=null;
   }
   localStorage.setItem(storageKey,journalJSON(next));
  }catch{useMemory()}
 }
 journal=next;
 refreshReviews();
}
// Replacing the table removes the dialog's original focus target. Remember
// its position so that a disappearing item yields its place to the next one.
let reviewReturn;
function refreshReviews(){
 if(el('detail').open&&(pane==='queue'||pane==='tasks')){
  const body=pane==='queue'?'rows':'explorerRows';
  const index=[...el(body).querySelectorAll('.inspect')].findIndex(b=>Number(b.dataset.task)===reviewTask.n);
  if(index>=0)reviewReturn={body,index,pane,page:currentPage};
 }
 render();
 if(pane==='reviews')renderReviews();
 if(pane==='outcomes')renderOutcomes();
 if(pane==='monthly')renderMonth();
 el('exportReviews').disabled=!journal.size;
}
el('detail').addEventListener('close',()=>{
 const saved=reviewReturn;
 reviewReturn=null;
 if(!saved||saved.pane!==pane||el('detail').open)return;
 focusResult(saved.body,saved.body==='rows'&&saved.page!==currentPage?pageSize-1:saved.index);
});
function saveReview(change,message){
 const key=reviewTask.reviewKey;
 const view=el('outcomePanel').hidden?'comparePanel':'outcomePanel';
 let current=journal;
 if(storageAvailable){
  try{current=loadJournal()}catch{useMemory()}
  if(JSON.stringify(current.get(key))!==JSON.stringify(journal.get(key))){
   journal=current;
   refreshReviews();
   openReview(reviewTask,reviewEvents,view);
   el('reviewStatus').textContent='Another tab changed this review. Loaded its latest version. Please check before saving again.';
   return;
  }
 }
 const r={key,decision:'',plan:null,correction:'',outcome:null,...current.get(key),...change};
 const next=new Map(current);
 if(!r.decision&&!r.outcome&&!r.complete)next.delete(key);
 else next.set(key,checkedRecord(r));
 storeJournal(next);
 openReview(reviewTask,reviewEvents,view);
 el('reviewStatus').textContent=message+(storageAvailable?'':' This change is in memory only.');
}
el('exportReviews').onclick=()=>downloadReviews(journalJSON(journal),'ccmonitor-reviews.json');
function mergeReviews({records,issues}){
 let next=new Map(journal);
 if(storageAvailable){
  try{next=loadJournal()}catch{useMemory()}
 }
 let added=0;
 for(const [key,r] of records){
  if(next.has(key))continue;
  next.set(key,r);
  added++;
 }
 if(added)storeJournal(next);
 else{journal=next;refreshReviews()}
 el('backupStatus').textContent='Imported '+quantity(added,'review')+'. Kept '+exact(records.size-added)+' existing.'+
  (issues.length?' Skipped '+quantity(issues.length,'invalid row')+'.':'');
}
// Old selector digests can refer to a different root after a later scan.
// Preview only known candidates and merge only on explicit confirmation.
let pendingLegacy=null;
function previewLegacy(data,settings=null){
 const keys=[...data.records.keys()],matches=keys.map(k=>reportReviewTasks.get(k)).filter(Boolean);
 const conflicts=keys.filter(k=>journal.has(k)).length;
 pendingLegacy={data,settings};
 el('legacySummary').textContent=quantity(keys.length,'review')+' · '+quantity(conflicts,'existing decision')+
  ' · '+quantity(data.issues.length,'invalid row')+' · '+matches.length+' matching this scan'+
  (matches.length?' (tasks '+matches.slice(0,12).map(t=>t.n).join(', ')+(matches.length>12?'…':'')+')':'')+'.'+
  (settings?' This also copies the previous display preferences if none have been saved here.':'');
 el('legacyPreview').hidden=false;
 el('backupStatus').textContent='Preview only. Nothing has been imported.';
 el('legacyTitle').focus();
}
function cancelLegacy(){
 pendingLegacy=null;
 el('legacyPreview').hidden=true;
 el('backupStatus').textContent='';
}
el('cancelLegacy').onclick=cancelLegacy;
el('confirmLegacy').onclick=()=>{
 if(!pendingLegacy)return;
 const {data,settings}=pendingLegacy;
 cancelLegacy();
 mergeReviews(data);
 if(settings){
  try{
   if(localStorage.getItem(preferencesKey)===null){
    localStorage.setItem(preferencesKey,JSON.stringify(settings));
    el('backupStatus').textContent+=' Reload to apply copied display preferences.';
   }else el('backupStatus').textContent+=' Kept current display preferences.';
  }catch{el('backupStatus').textContent+=' Could not copy display preferences.'}
 }
};
function renderLegacySources(){
 const section=el('legacySources');
 section.replaceChildren();
 for(const scope of legacyScopes){
  let raw,prefs;
  try{
   raw=localStorage.getItem('ccmonitor.reviews.v1.'+scope);
   prefs=localStorage.getItem('ccmonitor.trends.v1.'+scope);
  }catch{return}
  if(raw===null&&prefs===null)continue;
  const button=document.createElement('button');
  button.textContent='Preview previous project selection · '+scope.slice(0,8);
  button.onclick=()=>{
   cancelLegacy();
   let settings=null;
   if(prefs!==null){
    try{settings=checkedPreferences(JSON.parse(prefs))}catch{}
   }
   try{
    const data=raw===null?{records:new Map(),issues:[],scope}:readJournal(raw,true);
    if(data.scope!==scope)throw Error('Different collection');
    if(data.issues.length)offerOriginal(raw,data.issues,'Previous selection · skipped invalid rows');
    previewLegacy(data,settings);
   }catch{
    offerOriginal(raw,['Unrecognized format or collection. Original left untouched.'],'Previous selection');
    el('backupStatus').textContent='Cannot merge these previous reviews.';
   }
  };
  section.append(button);
 }
}
el('importReviews').onclick=()=>el('reviewFile').click();
el('reviewFile').onchange=async e=>{
 const file=e.target.files[0];
 if(!file)return;
 e.target.value='';
 cancelLegacy();
 try{
  const text=await file.text(),data=readJournal(text,true);
  if(data.issues.length){
   offerOriginal(text,data.issues,'Imported file · skipped invalid rows');
   if(!data.records.size)throw Error('No valid reviews');
  }
  if(data.scope!==reviewSettings.scope)previewLegacy(data);
  else mergeReviews(data);
 }catch{
  el('backupStatus').textContent='Cannot import this file. Choose a valid review backup from the same transcript collection, project and entrypoint.';
 }
};
function reviewBadge(t){
 const r=journal.get(t.reviewKey);
 if(!r)return '';
 const labels=[decisionLabels[r.decision],r.outcome?'Outcome recorded':'',r.complete?'Complete':''].filter(Boolean);
 return '<span class="review-badge">'+labels.join(' · ')+'</span>';
}
function inReviewQueue(t,prices,mode=el('queueVisibility').value){
 if(!t.flag||!prices.main)return false;
 if(Number.isFinite(preferences.confidence)&&!(Number.isFinite(t.conf)&&t.conf>=preferences.confidence))return false;
 const r=journal.get(t.reviewKey),pending=!r?.decision&&!r?.outcome;
 switch(mode){
  case 'opportunities':return pending&&prices.low>0;
  case 'pending':return pending;
  case 'planned':return r?.decision==='try';
  case 'dismissed':return r?.decision==='dismiss';
  case 'incorrect':return r?.decision==='incorrect';
  case 'effort':return t.suggested===t.m&&t.why.some(reason=>reason.startsWith('effort '));
  case 'estimatedEffort':return prices.effortSaving>0;
  case 'zero':return prices.low===0&&prices.high===0&&!(prices.history&&prices.effortOnly);
  case 'unpriced':return prices.partial||!prices.comparable;
  case 'increases':return prices.low<0;
  case 'all':return true;
  default:return r?.decision!=='dismiss';
 }
}

// Price the selected dates. The alternate prices contain main calls only.
function modelName(id){
 if(!id)return 'Recorded models';
 return reviewSettings.models.find(m=>m.id===id)?.name||id;
}
function modelPlan(plan){
 return modelName(plan.model)+' · '+(plan.effort?plan.effort+' effort':'recorded effort')+
  (plan.extra?' · '+plan.extra+'% extra usage':'');
}
function trialPlan(){
 return {model:el('scenarioModel').value,effort:el('scenarioEffort').value,extra:el('scenarioExtra').valueAsNumber};
}
function eventPrice(events){
 return events.reduce((s,e)=>s+(e.cost??NaN),0);
}
function moneyChange(original,trial){
 if(!Number.isFinite(original)||!Number.isFinite(trial))return 'Unavailable';
 const delta=trial-original;
 return delta===0?'No change':usd(Math.abs(delta))+(delta>0?' more':' less');
}
function scenarioSummary(task,plan,baseline,estimate){
 // Use the same scoped policy trial as Usage. Its historical reduction belongs
 // to the recommendation alone, even when the user edits or saves a scenario.
 const prices=task.effortHistory&&taskSpend(task,inPeriod);
 const effort=prices&&task.trials[0][2];
 const matches=prices&&(plan.model||task.m)===task.suggested&&plan.effort===effort&&plan.extra===0;
 const label=plan.extra?'Your scenario':'Fixed usage';
 const choice=matches?'':escapeText(modelPlan(plan))+' · ';
 const scenario='<p class="review-result" id="scenarioTotal">'+label+' · '+choice+usd(estimate)+
  ' · '+moneyChange(baseline,estimate)+'</p>';
 if(!prices)return scenario;
 if(!prices.effortTokens){
  if(!matches)return scenario;
  return scenario+'<p class="sub" id="historyEstimate">Effort savings unavailable. '+effortUnavailable(prices.history.status)+'</p>';
 }
 const source=matches?'Based on history':'Original recommendation only · '+
  escapeText(modelName(task.suggested)+' · '+effort+' effort');
 const trial=prices.trials[0];
 return scenario+'<div id="historyEstimate"><p class="review-result">'+source+' · '+usd(trial)+
  ' · '+moneyChange(prices.cost,trial)+'</p><p class="sub">Past tasks suggest '+exact(prices.effortTokens)+
  ' fewer output tokens at lower effort. Quality may vary.</p></div>';
}
function compareModels(){
 const t=reviewTask,models=reviewSettings.models;
 const main=reviewEvents.filter(e=>!e.worker);
 const eligible=main.length>0;
 el('compareOptions').hidden=!eligible;
 el('noMain').hidden=eligible;
 el('decision').querySelector('[value=try]').disabled=!eligible;
 if(!eligible){showComparisonRecovery(t);return}
 const plan=trialPlan();
 if(!el('scenarioExtra').checkValidity()){
  el('scenarioResults').textContent='Enter extra usage between 0% and 10,000%.';
  return;
 }
 const spend=eventSpend(reviewEvents),recordedMain=eventSpend(main);
 const original=recordedMain.cost,worker=eventSpend(reviewEvents.filter(e=>e.worker)).amount;
 const costs=Array(models.length).fill(0);
 for(const [day,amounts] of Object.entries(t.alternatives)){
  if(inPeriod(day))add(costs,amounts.map(v=>v??NaN));
 }
 if(!Number.isFinite(original))costs.fill(NaN);
 const selected=models.findIndex(m=>m.id===plan.model);
 const selectedCost=plan.model===''?original:costs[selected]??NaN;
 const estimate=selectedCost*(1+plan.extra/100)+worker;
 const baseline=spend.cost;
 const tiers=['top','mid','small'];
 const featured=new Set();
 for(const tier of tiers){
  const matches=m=>m.tier===tier&&m.id!==t.m;
  const candidate=models.findIndex(m=>matches(m)&&m.example);
  const i=candidate<0?models.findIndex(matches):candidate;
  if(i>=0&&(tier===t.tier||tiers.indexOf(tier)>tiers.indexOf(t.tier)))featured.add(i);
 }
 if(selected>=0)featured.add(selected);
 function row(name,description,cost,chosen){
  return '<tr'+(chosen?' class="selected"':'')+'><th scope="row">'+escapeText(name)+'<br><small>'+
   escapeText(description)+'</small></th><td>'+usd(cost)+'</td><td>'+moneyChange(baseline,cost)+'</td></tr>';
 }
 const recorded=[...new Set(main.map(e=>modelName(e.model)+' · '+(e.effort==='unset'?'unrecorded effort':e.effort)))];
 let rows=row('Recorded usage',recorded.join(', '),baseline,plan.model==='');
 for(const i of featured){
  const m=models[i];
  const tier=!m.tier||!t.tier?'Custom model':m.tier===t.tier?'Same tier':
   tiers.indexOf(m.tier)>tiers.indexOf(t.tier)?'Lower tier':'Higher tier';
  rows+=row(m.name,tier+(i===selected?' · selected':''),costs[i]+worker,i===selected);
 }
 let limit='Break-even unavailable with missing rates.';
 if(Number.isFinite(baseline)&&Number.isFinite(selectedCost)){
  if(selectedCost>original)limit='This model is already more expensive at the same usage.';
  else if(selectedCost===0)limit='At these rates extra main-thread usage adds no cost.';
  else if(selectedCost===original)limit='At this price, any extra main-thread usage increases cost.';
  else limit='Break-even at '+percent(original-selectedCost,selectedCost)+' extra main-thread usage.';
 }
 let warning=pricingWarning(spend,'',false);
 if(plan.model&&!Number.isFinite(selectedCost)&&Number.isFinite(original)){
  warning+='<p class="price-warning">No rate for '+escapeText(plan.model)+'. Cannot compare '+
   quantity(recordedMain.calls-recordedMain.missing,'priced main call')+'.</p>';
 }
 el('scenarioResults').innerHTML=warning+scenarioSummary(t,plan,baseline,estimate)+
  '<table class="review-table"><thead><tr><th class="metric-label">Fixed usage</th><th>Est. cost</th><th>Difference</th></tr></thead><tbody>'+rows+
  '</tbody></table><p class="sub" id="breakEven">'+limit+'</p>';
}
// Offer only a reset known to include a main call. Keep dates intact when
// another project has one in the current period.
function showComparisonRecovery(t){
 const note=el('noMain'),main=fullTaskCalls.get(t.n).filter(e=>!e.worker);
 if(!main.length){
  note.textContent='This report contains only subagent calls for this task. Comparing models requires a main call.';
  return;
 }
 const dates=!main.some(e=>inPeriod(e.ts));
 const projects=!dates||!callsByTask.get(t.n).some(e=>!e.worker);
 const excluded=projects&&dates?'projects and dates':projects?'projects':'dates';
 note.textContent='Only subagent calls are selected. The main model ran'+
  (projects?' in another project':'')+(dates?' outside these dates':'')+'. ';
 const reset=document.createElement('button');
 reset.type='button';
 reset.textContent='Show all '+excluded;
 reset.onclick=()=>{
  if(dates){drillMonth='';applyPeriod('all')}
  if(projects)changeProjects([]);
  else{redraw();if(pane!=='overview')showPane(pane)}
  inspect(t.n,'comparePanel');
  el('scenarioModel').focus();
 };
 note.append(reset);
}
function decisionScope(t,events){
 const all=fullTaskCalls.get(t.n);
 const projects=taskProjectLabels(all);
 if(projects.length>1){
  const names=projects.length>3?[...projects.slice(0,2),quantity(projects.length-2,'more project')]:projects;
  return 'This decision applies to the whole task across '+new Intl.ListFormat('en').format(names)+'.';
 }
 if(t.split)return 'This decision applies to the whole task, including other directories in this project.';
 return events.length<all.length?'This decision applies to the whole task across all dates.':'';
}
function changeDecision(){
 const action=el('decision').value;
 el('correctionLabel').hidden=action!=='incorrect';
 const hints={
  try:'Save the selected model, effort and usage assumption for a future trial.',
  keep:'Keep the current settings for this task.',
  incorrect:'This personal correction leaves the original classifier and policy totals unchanged.',
  dismiss:'Hide the task in the default queue. You can restore it from My reviews.',
 };
 el('decisionHint').textContent=hints[action]||'Stored locally. Decisions never change Claude Code settings.';
}
el('scenarioModel').onchange=compareModels;
el('scenarioEffort').onchange=compareModels;
el('scenarioExtra').oninput=compareModels;
el('decision').onchange=changeDecision;
el('decisionForm').onsubmit=e=>{
 e.preventDefault();
 const decision=el('decision').value;
 if(decision==='try'&&(el('compareOptions').hidden||!el('scenarioExtra').reportValidity()))return;
 saveReview({decision,plan:decision==='try'?trialPlan():null,correction:decision==='incorrect'?el('correction').value:''},
  'Decision saved. Find it in My reviews.');
};
el('clearDecision').onclick=()=>saveReview({decision:'',plan:null,correction:''},'Decision cleared.');
el('toggleComplete').onclick=()=>{
 const complete=!journal.get(reviewTask.reviewKey)?.complete;
 saveReview({complete},complete?'Task marked complete.':'Completion mark removed.');
};

// Compare all dates within the selected projects. Split tasks are incomplete.
function measured(t){
 const events=callsByTask.get(t.n)||[],main=events.filter(e=>!e.worker);
 return {cost:eventPrice(events),count:events.length,
  tokens:events.reduce((sum,e)=>sum+e.context+e.output,0),
  projects:[...new Set(events.map(e=>directoryLabel(e.project)))].join(', '),
  configs:[...new Set(main.map(e=>modelName(e.model)+' · '+(e.effort==='unset'?'unrecorded effort':e.effort)))].join(', '),
  main};
}
// The outcome freezes its own plan. Editing today's decision must never
// retroactively verify (or disqualify) an earlier observation.
function assessTrial(before,after,plan){
 const a=measured(before),b=measured(after);
 const complete=before.whole&&after.whole&&a.main.length>0&&b.main.length>0;
 const priced=complete&&Number.isFinite(a.cost)&&Number.isFinite(b.cost);
 const effort=plan?.effort||a.main[0]?.effort;
 let exclusion='';
 if(!complete)exclusion='Incomplete tasks or missing main calls';
 else if(!priced)exclusion='Missing prices';
 else if(!plan)exclusion='No saved plan';
 else if(!plan.model||a.main.every(e=>e.model===plan.model))exclusion='Effort only or no model change';
 else if(b.main.some(e=>e.model!==plan.model))exclusion='Later settings differ from the plan';
 else if(!effort||effort==='unset'||(!plan.effort&&a.main.some(e=>e.effort!==effort))||
         b.main.some(e=>!e.effort||e.effort==='unset'))exclusion='Unrecorded or ambiguous effort';
 else if(b.main.some(e=>e.effort!==effort))exclusion='Later settings differ from the plan';
 return {a,b,complete,priced,exclusion};
}
function linkCounts(exclude){
 const counts=new Map();
 for(const {key,outcome} of journal.values()){
  if(!outcome||key===exclude)continue;
  for(const id of [outcome.later,...outcome.followups])counts.set(id,(counts.get(id)||0)+1);
 }
 return counts;
}
const trialDollars=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:9});
function linkedSummary(later,followups,counts,preview=false){
 // History events are the same objects used in the task inspector. Count a
 // shared call only once, even when multiple selected links refer to it.
 const combined=new Set(),shared=[];
 let partial=false;
 function subtotal(keys){
  const events=new Set();
  let incomplete=false;
  for(const key of keys){
   const task=reviewTasks.get(key),calls=task&&callsByTask.get(task.n);
   if(!task?.whole||!calls?.length)incomplete=true;
   if(counts.get(key)>(preview?0:1))shared.push(task?'Task '+task.n:'a task outside this selection');
   for(const call of calls||[]){
    if(!combined.has(call))events.add(call);
    combined.add(call);
   }
  }
  partial||=incomplete;
  return amount(events,incomplete);
 }
 function amount(events,incomplete){
  const spend=eventSpend(events);
  if(!spend.calls||!Number.isFinite(spend.cost))return 'Unavailable';
  return trialDollars.format(spend.cost/1e9)+partialMark(incomplete||spend.partial,spend.cost);
 }
 const attempt=subtotal([later]),extra=subtotal(followups);
 const labels=followups.map(key=>reviewTasks.has(key)?'Task '+reviewTasks.get(key).n:'outside this selection');
 return 'Attempt '+attempt+' · '+(followups.length?'Follow-up ('+labels.join(', ')+') '+extra+
  ' · Combined '+amount(combined,partial):'No follow-up linked')+'. Unlinked costs are unknown.'+
  (shared.length?' Shared across attempts · '+shared.join(', ')+'.':'');
}
function pairDetails(before,after,plan,compact=false,trial,links=''){
 if(!after)return '<p>Linked task outside this selection. Show all projects or rebuild with both requests.</p>';
 const {a,b,complete,exclusion}=trial||assessTrial(before,after,plan);
 const row=(name,x,y)=>'<tr><th scope="row">'+name+'</th><td>'+x+'</td><td>'+y+'</td></tr>';
 const textRow=(name,x,y)=>row(name,escapeText(x),escapeText(y));
 const delta=complete?moneyChange(a.cost,b.cost):'Incomplete tasks. Difference unavailable.';
 const caveats=[exclusion?'Excluded from verified trials · '+exclusion+'.':'Verified model and effort.'];
 if(before.c!==after.c||before.s!==after.s)caveats.push('Task type or scope differs.');
 if(a.projects!==b.projects)caveats.push('Projects differ.');
 const cost='<b>Estimated cost · '+delta+'</b>';
 const request=after.request?'<p><b>Task '+after.n+'</b> · '+escapeText(after.request)+'</p>':
  '<p class="sub">Later request excerpt omitted. Rebuild with dashboard --include-requests to see available excerpts.</p>';
 const table='<table class="review-table"><thead><tr><th>Recorded</th><th>Task '+before.n+'</th><th>Task '+after.n+'</th></tr></thead><tbody>'+
  textRow('Requested (UTC)',before.requested.slice(0,10),after.requested.slice(0,10))+
  textRow('Task',title(before.c)+' · '+before.s,title(after.c)+' · '+after.s)+
  textRow('Project',a.projects,b.projects)+textRow('Main settings',a.configs||'No main calls',b.configs||'No main calls')+
  row('Est. cost',usd(a.cost),usd(b.cost))+row('Calls',exact(a.count),exact(b.count))+
  row('Tokens incl. reads',exact(a.tokens),exact(b.tokens))+'</tbody></table>';
 const summary='Task '+before.n+' → Task '+after.n+' · '+usd(a.cost)+' → '+usd(b.cost)+' · '+
  exact(a.count)+' → '+exact(b.count)+' calls · '+exact(a.tokens)+' → '+exact(b.tokens)+' tokens incl. reads';
 const settings='<p>Main settings · '+escapeText(a.configs||'No main calls')+' → '+escapeText(b.configs||'No main calls')+'</p>';
 return request+(compact?settings+'<p>'+summary+'</p>':table)+'<p>'+cost+'</p><p class="sub">'+caveats.join(' ')+'</p>'+(links?'<p class="linked-summary">'+links+'</p>':'');
}
function laterTask(){
 const t=reviewTasks.get(el('laterTask').value);
 return t&&t.requested>reviewTask.requested?t:null;
}
let followupKeys=new Set();
function renderFollowups(later){
 el('followupPanel').hidden=!later;
 if(!later)return;
 const choices=el('followupTask'),list=el('followupList');
 choices.replaceChildren();
 list.replaceChildren();
 for(const other of reviewTasks.values()){
  if(other.requested<=later.requested||followupKeys.has(other.reviewKey))continue;
  choices.add(new Option(displayTask(other)+' · '+other.requested.slice(0,10)+' · '+modelName(other.m)+
   (other.request?' · '+other.request.slice(0,100):''),other.reviewKey));
 }
 const empty=choices.options.length===0;
 choices.disabled=el('addFollowup').disabled=empty;
 if(empty)choices.add(new Option('No more later tasks in this selection',''));
 for(const key of followupKeys){
  const item=document.createElement('li'),button=document.createElement('button'),task=reviewTasks.get(key);
  item.textContent=task?displayTask(task)+' · '+task.requested.slice(0,10):'Task outside this selection';
  button.type='button';
  button.textContent='Remove';
  button.setAttribute('aria-label','Remove '+item.textContent);
  button.onclick=()=>{followupKeys.delete(key);renderFollowups(later)};
  item.append(button);
  list.append(item);
 }
 el('followupTotals').innerHTML=linkedSummary(later.reviewKey,[...followupKeys],linkCounts(reviewTask.reviewKey),true);
}
el('addFollowup').onclick=()=>{
 const key=el('followupTask').value;
 if(!key)return;
 followupKeys.add(key);
 renderFollowups(laterTask());
};
function showPair(keepDraft=false){
 const r=journal.get(reviewTask.reviewKey),later=laterTask(),saved=r?.outcome;
 const same=saved&&saved.later===later?.reviewKey;
 const plan=same?saved.plan:r?.plan;
 el('savedPlan').textContent=plan?'Trial plan · '+modelPlan(plan):'No saved trial plan for this comparison.';
 el('pairReport').hidden=!later;
 el('pairReport').innerHTML=later?pairDetails(reviewTask,later,plan):'';
 el('saveOutcome').disabled=!later;
 el('outcomeFields').hidden=!later;
 if(!keepDraft)followupKeys=new Set(same?saved.followups:[]);
 renderFollowups(later);
 for(const k of ['Retries','Corrections','Escalation','Quality','Accepted']){
  const field=el('trial'+k);
  field.disabled=!later;
  if(!keepDraft)field.value=same?saved[k.toLowerCase()]:'';
 }
 if(saved&&!same){
  el('pairReport').hidden=false;
  const note=later?'Saving will replace the linked outcome.':'The saved task is outside this selection. The outcome is still saved.';
  el('pairReport').insertAdjacentHTML('beforeend','<p>'+note+'</p>');
 }
}
function setupOutcome(keepDraft=false){
 const t=reviewTask,saved=journal.get(t.reviewKey)?.outcome;
 const options=el('laterTask');
 const selected=keepDraft?options.value:saved?.later;
 const later=[...reviewTasks.values()].filter(other=>other.requested>t.requested);
 later.sort((a,b)=>Number(b.c===t.c)-Number(a.c===t.c)||a.requested.localeCompare(b.requested));
 const choices=document.createDocumentFragment();
 choices.append(new Option(later.length?'Choose a task · same type first':'No later tasks in this selection',''));
 for(const other of later){
  const excerpt=other.request?' · '+other.request.slice(0,100):'';
  choices.append(new Option(displayTask(other)+' · '+other.s+' · '+other.requested.slice(0,10)+' · '+modelName(other.m)+excerpt,other.reviewKey));
 }
 options.replaceChildren(choices);
 options.disabled=!later.length;
 if(selected&&reviewTasks.has(selected))options.value=selected;
 el('clearOutcome').disabled=!saved;
 showPair(keepDraft);
}
el('laterTask').onchange=()=>showPair();
el('outcomePanel').onsubmit=e=>{
 e.preventDefault();
 const later=laterTask();
 if(!later)return;
 const r=journal.get(reviewTask.reviewKey);
 const plan=r?.outcome?.later===later.reviewKey?r.outcome.plan:r?.plan||null;
 const retries=el('trialRetries').valueAsNumber,corrections=el('trialCorrections').valueAsNumber;
 if(!validCount(retries)||!validCount(corrections)){
  el('reviewStatus').textContent='Enter whole counts within the supported range.';
  return;
 }
 saveReview({outcome:{later:later.reviewKey,retries,corrections,plan,followups:[...followupKeys],
  escalation:el('trialEscalation').value,quality:el('trialQuality').value,accepted:el('trialAccepted').value}},
  'Outcome saved. Find it in My reviews.');
};
el('clearOutcome').onclick=()=>saveReview({outcome:null},'Outcome removed.');

const taskViews=document.querySelectorAll('[data-task-view]');
function setTaskView(view){
 for(const tab of taskViews){
  const selected=tab.dataset.taskView===view;
  tab.setAttribute('aria-pressed',String(selected));
  el(tab.dataset.taskView).hidden=!selected;
 }
 el('reviewSubject').hidden=view==='detailBody';
 el('reviewStatus').textContent='';
 el('reviewWarning').hidden=view==='detailBody';
 if(view==='outcomePanel'&&!el('laterTask').options.length)setupOutcome();
 el('detail').scrollTop=0;
}
for(const tab of taskViews)tab.onclick=()=>setTaskView(tab.dataset.taskView);
el('scenarioModel').add(new Option('Keep recorded models (change effort only)',''));
for(const m of reviewSettings.models)el('scenarioModel').add(new Option(m.name+' · '+m.id,m.id));
el('scenarioEffort').add(new Option('Keep recorded effort',''));
for(const effort of reviewSettings.efforts)el('scenarioEffort').add(new Option(title(effort),effort));
el('correction').add(new Option('Unspecified',''));
for(const type of reviewSettings.classes)el('correction').add(new Option(title(type),type));
function openReview(t,events,view,keepDraft=false){
 reviewTask=t;
 reviewEvents=events;
 // Widening the selection inside the open dialog refreshes the estimates
 // without erasing unsaved decisions or outcome answers on another tab.
 if(!keepDraft)el('laterTask').replaceChildren();
 else if(el('laterTask').options.length)setupOutcome(true);
 el('taskTabs').hidden=!!t.unattributed;
 if(t.unattributed){setTaskView('detailBody');return}
 const r=journal.get(t.reviewKey),plan=r?.plan;
 el('toggleComplete').setAttribute('aria-pressed',String(!!r?.complete));
 el('toggleComplete').textContent=r?.complete?'Undo task completion':'Mark task complete';
 el('reviewSubject').textContent=t.request||displayTask(t)+' · '+t.requested.slice(0,10)+' UTC';
 const project=el('projectValue').querySelector('.full-name')||el('projectValue');
 el('scenarioDates').textContent=(selectedProjects.size?project.textContent+' · ':'')+selectedStart+' through '+selectedEnd+' UTC · '+quantity(events.length,'call')+' for this task.';
 el('scenarioModel').querySelector('[data-unavailable]')?.remove();
 const target=plan?.model??t.suggested;
 const available=reviewSettings.models.some(m=>m.id===target);
 el('scenarioModel').value=available?target:'';
 if(plan?.model&&!available){
  const old=new Option(plan.model+' (unavailable)',plan.model);
  old.dataset.unavailable='';
  old.disabled=true;
  el('scenarioModel').add(old);
  el('scenarioModel').value=plan.model;
  el('scenarioDates').textContent+=' The saved model is unavailable in this report.';
 }
 const effort=plan?.effort??(t.trials?.length===1?t.trials[0][2]:'');
 el('scenarioEffort').value=reviewSettings.efforts.includes(effort)?effort:'';
 el('scenarioExtra').value=plan?.extra??0;
 const scope=el('decisionScope');
 scope.textContent=decisionScope(t,events);
 scope.hidden=!scope.textContent;
 if(!keepDraft){
  el('decision').value=r?.decision||'';
  el('correction').value=r?.correction||'';
 }
 el('clearDecision').disabled=!r?.decision;
 compareModels();
 changeDecision();
 setTaskView(view);
}

function reviewCard(t,r,counts){
 const o=r.outcome;
 const action=r.decision?'<span class="review-badge">'+decisionLabels[r.decision]+'</span>':'';
 const button='<button class="task-link" data-review="'+t.n+'">'+escapeText(displayTask(t))+' · '+t.requested.slice(0,10)+'</button>';
 let html=button+action+(r.complete?'<span class="review-badge">Complete</span>':'');
 if(t.request)html+='<p>'+escapeText(t.request)+'</p>';
 if(r.correction)html+='<p>Preferred type · '+escapeText(title(r.correction))+'</p>';
 if(r.plan)html+='<p>Trial plan · '+escapeText(modelPlan(r.plan))+'</p>';
 if(o&&reviewTasks.has(o.later)){
  html+='<h3>Recorded outcome</h3>';
  if(!o.plan)html+='<p>No plan was saved for this outcome.</p>';
  else if(JSON.stringify(o.plan)!==JSON.stringify(r.plan))html+='<p>Plan at the time · '+escapeText(modelPlan(o.plan))+'</p>';
  html+=pairDetails(t,reviewTasks.get(o.later),o.plan,true,null,linkedSummary(o.later,o.followups,counts))+
   '<p>Reported quality · <b>'+o.quality+'</b> · Acceptable · <b>'+o.accepted+'</b> · '+
   quantity(o.retries,'retry','retries')+' · '+quantity(o.corrections,'correction')+' · Escalated · '+o.escalation+'</p>';
 }else if(o)html+=pairDetails(t,null);
 html+='<button data-review="'+t.n+'" data-outcome>'+(o?'Review outcome':'Record outcome')+'</button>';
 return '<article class="review-item">'+html+'</article>';
}
function renderReviews(){
 renderLegacySources();
 const filter=el('reviewFilter').value,counts=linkCounts();
 let unmatched=0,eligible=0,accepted=0,outcomes=0;
 const cards=[];
 for(const r of journal.values()){
  const t=reviewTasks.get(r.key);
  if(!t){if(!selectedProjects.size)unmatched++;continue}
  if(!taskCalls(t.n).length)continue;
  eligible++;
  const paired=r.outcome&&reviewTasks.has(r.outcome.later);
  if(filter==='planned'?r.decision!=='try'||r.outcome:filter==='outcome'?!paired:filter&&filter!==r.decision)continue;
  if(paired){
   outcomes++;
   if(r.outcome.accepted==='Yes')accepted++;
  }
  cards.push(reviewCard(t,r,counts));
 }
 el('exportReviews').disabled=!journal.size;
 el('reviewStats').textContent='Showing '+cards.length+' of '+quantity(eligible,'review')+' with baseline calls in the selected dates. '+
  (outcomes?quantity(outcomes,'outcome')+' shown · '+accepted+' marked acceptable. Individual comparisons cannot establish what caused a difference. ':'')+
  (unmatched?quantity(unmatched,'saved review')+' outside this scan. ':'')+
  (unmatched||selectedProjects.size?'Export includes all saved reviews across projects.':'');
 el('savedReviews').innerHTML=cards.join('')||'<p class="empty">'+(journal.size?'No saved reviews match these filters.':'No reviews saved yet. Open a task and choose Compare &amp; review.')+'</p>';
}
el('reviewFilter').onchange=renderReviews;
el('savedReviews').onclick=e=>{
 const button=e.target.closest('[data-review]');
 if(button)inspect(Number(button.dataset.review),button.hasAttribute('data-outcome')?'outcomePanel':'comparePanel');
};
