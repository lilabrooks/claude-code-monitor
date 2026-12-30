// Local preferences only affect presentation. Published flags, costs and narrative inputs stay intact.
const appearance=el('appearance');
const schemes=document.querySelectorAll('#appearancePanel input');
function displayAppearance(mode){
 document.documentElement.dataset.appearance=mode;
 appearance.value=mode;
 for(const input of schemes)input.checked=input.value===mode;
 el('appearanceButton').title='Appearance · '+title(mode);
}
function changeAppearance(mode){
 displayAppearance(mode);
 let warning='';
 try{localStorage.setItem(appearanceKey,mode)}
 catch{warning='Storage unavailable. Appearance applies to this tab only.'}
 el('appearanceStatus').textContent=warning;
 el('preferenceStatus').textContent=warning;
}
appearance.onchange=()=>changeAppearance(appearance.value);
for(const input of schemes)input.onchange=()=>changeAppearance(input.value);
displayAppearance(document.documentElement.dataset.appearance);
window.addEventListener('storage',e=>{
 if(e.key===appearanceKey||e.key===null){
  displayAppearance(['light','dark'].includes(e.newValue)?e.newValue:'system');
 }
});

const queueDefault=el('queueDefault');
for(const option of el('queueVisibility').options)queueDefault.add(new Option(option.text,option.value));
queueDefault.value=preferences.queue||'opportunities';
queueDefault.onchange=()=>{
 preferences.queue=el('queueVisibility').value=queueDefault.value;
 el('preferenceStatus').textContent=savePreferences()?'Queue preference saved.':'Storage unavailable. Applies to this tab only.';
 redraw();
};
const confidenceField=el('queueConfidence');
if(!Number.isFinite(preferences.confidence)||preferences.confidence<0||preferences.confidence>1)preferences.confidence=null;
confidenceField.value=preferences.confidence??'';
el('policyStatus').textContent=(Number.isFinite(reporting.confidence)?
 'This scan used a minimum class confidence of '+reporting.confidence+'.':'This export does not record the scan threshold.');
function policyStatus(){
 el('confidenceStatus').textContent='This filter can narrow the existing flags. Scan labels and savings stay unchanged.';
}
policyStatus();
confidenceField.onchange=()=>{
 if(!confidenceField.reportValidity())return;
 preferences.confidence=confidenceField.value===''?null:confidenceField.valueAsNumber;
 policyStatus();
 el('confidenceStatus').textContent+=savePreferences()?' Saved in this browser.':' Applies to this tab only.';
 redraw();
};
for(const key of reviewSettings.classes)el('policyClass').add(new Option(title(key),key));
function renderPolicy(){
 const rules=reviewSettings.policy[el('policyClass').value];
 const rows=Object.entries(rules).map(([size,[,,tier,effort]])=>
  '<tr><th scope="row">'+escapeText(title(size))+'</th><td>'+escapeText(tier||'No ceiling')+'</td><td>'+
  escapeText(effort||'No ceiling')+'</td></tr>');
 el('policyTable').innerHTML='<table><thead><tr><th>Scope</th><th>Tier ceiling</th><th>Effort ceiling</th></tr></thead><tbody>'+rows.join('')+'</tbody></table>';
}
el('policyClass').onchange=renderPolicy;
renderPolicy();

const rateName={saved:'the saved rate table',configured:'configured rates',explicit:'an explicit local price table',bundled:'the bundled rates'};
const pricingNotice=(reporting.verified?'':'Unverified legacy report. The scan has no task checksum. ')+
 (reporting.repriced?'Rates differ from the scan. All estimates use the new table. ':'')+
 (reporting.needsPricing?'These rates are not saved with the scan. Supply the same PRICE_FILE to reproduce these estimates. ':'');
const rateSummary=[!reporting.verified&&'Unverified legacy report',reporting.repriced?'Rates differ from the scan':
 reporting.needsPricing&&'Custom rates'].filter(Boolean).join(' · ');
el('rateSummary').textContent=rateSummary;
el('rateDetails').textContent=pricingNotice;
el('pricingHint').textContent=reporting.needsPricing?'Enter the original price file here, or replace PRICE_FILE before running the command.':
 'Leave blank to use the saved or bundled rates. Enter a new price file to recalculate estimates.';
el('currentPrivacy').textContent='This file uses '+(rateName[reporting.priceOrigin]||'a local price table')+
 (reporting.ratesSaved?' (saved with the scan)':'')+
 ' and includes '+(inspection.requests?'all available request excerpts':'flagged request excerpts')+
 (inspection.projectNames?' and project directory names.':' and numbered project labels.')+
 ' It includes '+quantity(reviewSettings.models.length,'comparison model')+' and their estimated costs.';
el('embedRequests').checked=inspection.requests;
el('embedNames').checked=inspection.projectNames;
if(reporting.limitedModels)el('comparisonModels').value=reviewSettings.models.map(m=>m.id).join('\n');

// Quote every argument, including model IDs from a local rate table. Never put report paths into the HTML.
function shellArgument(s){return "'"+s.replaceAll("'","'\\''")+"'"}
function dashboardCommand(action,month){
 const configure=action==='configure';
 const brief=action==='brief'||action==='briefPreview';
 const dir=el('reportDir').value.trim()||'REPORT_DIR';
 const pricing=el('ratePath').value.trim();
 const models=configure?el('comparisonModels').value.split('\n').map(s=>s.trim()).filter(Boolean):
  reporting.limitedModels?reviewSettings.models.map(m=>m.id):[];
 const options=['python3 -m ccmonitor dashboard --no-config','--from '+shellArgument(dir)];
 if(action!=='preview'&&action!=='briefPreview'){
  const name=configure?'configured.html':brief?'overview.html':'monthly-'+month+'.html';
  options.push('--output '+shellArgument(dir.replace(/\/+$/,'')+'/'+name),'--mode '+el('reportMode').value);
  for(const m of new Set(models))options.push('--available-model='+shellArgument(m));
  if(configure?el('embedRequests').checked:inspection.requests)options.push('--include-requests');
  if(!(configure?el('embedNames').checked:inspection.projectNames))options.push('--hide-project-names');
  else if(!inspection.projectNames||reporting.namesHiddenAtScan)options.push('--include-project-names');
 }
 if(configure&&pricing)options.push('--pricing '+shellArgument(pricing));
 else{
  if(reporting.needsPricing)options.push('--pricing '+shellArgument(pricing||'PRICE_FILE'));
  options.push('--expect-pricing '+reporting.ratesDigest);
 }
 if(brief){
  const period=inspection.overviewSummary?.period;
  if(period&&period!=='all')options.push('--summary-period '+period);
  options.push('--expect-summary '+reporting.summaryDigest);
  if(action==='briefPreview')options.push('--preview-summary');
  else if(el('briefProvider').value==='bedrock')options.push('--ai-summary bedrock --summary-model MODEL_ID');
  else options.push('--ai-summary claude-cli');
 }else if(!configure)options.push('--expect-month '+reporting.monthDigests[month]);
 if(action==='preview')options.push('--preview-month '+month);
 if(action==='summary')options.push('--summarize-month '+month+' --summary-model MODEL_ID');
 return options.join(' ');
}
function rebuildCommand(){
 el('buildCommand').textContent=dashboardCommand('configure');
 el('copyStatus').textContent='';
 if(reporting.summaryDigest){
  el('briefRoute').textContent=el('briefProvider').value==='bedrock'?
   'Use an approved Bedrock model ID and configured AWS credentials. This requires the optional Bedrock package.':
   'Uses Haiku with the installed Claude CLI and its configured account or API credentials.';
  el('briefPreviewCommand').textContent=dashboardCommand('briefPreview');
  el('briefCommand').textContent=dashboardCommand('brief');
 }
}
el('briefOptions').hidden=!reporting.summaryDigest;
const summaryPeriod=inspection.overviewSummary?.period;
el('briefScope').textContent='Covers all projects in the saved scan for '+
 (summaryPeriod&&summaryPeriod!=='all'?longMonth(summaryPeriod):'all dates')+'. Browser filters stay local.';
if(inspection.overviewSummary?.provider==='bedrock')el('briefProvider').value='bedrock';
for(const id of ['reportDir','ratePath','comparisonModels','embedRequests','embedNames','reportMode','briefProvider']){
 el(id).addEventListener('input',rebuildCommand);
}
rebuildCommand();
el('copyCommand').onclick=async()=>{
 const block=el('buildCommand');
 try{
  await navigator.clipboard.writeText(block.textContent);
  el('copyStatus').textContent='Copied.';
 }catch{
  block.focus();
  const range=document.createRange();
  range.selectNodeContents(block);
  window.getSelection().removeAllRanges();
  window.getSelection().addRange(range);
  el('copyStatus').textContent='Command selected. Use your keyboard to copy.';
 }
};

// Match reporting.export_counts. Only named counters leave this page.
function selectedCounts(){
 const byMonth=new Map(),selected=[];
 for(const event of allCalls){
  if(!inPeriod(event.ts))continue;
  const month=event.ts.slice(0,7);
  selected.push(event);
  if(!byMonth.has(month))byMonth.set(month,[]);
  byMonth.get(month).push(event);
 }
 function counts(events){
  const tasks=new Set(),tokens={input:0,cache_write_5m:0,cache_write_1h:0,cache_read:0,output:0};
  let unattributed_calls=0,attributed_tokens=0;
  for(const e of events){
   for(const field of Object.keys(tokens))tokens[field]+=e[field];
   if(e.task){tasks.add(e.task);attributed_tokens+=e.context+e.output}
   else unattributed_calls++;
  }
  return {calls:events.length,active_tasks:tasks.size,unattributed_calls,tokens,
   total_tokens:Object.values(tokens).reduce((a,b)=>a+b,0),attributed_tokens};
 }
 const months_utc={};
 for(const month of [...byMonth.keys()].sort())months_utc[month]=counts(byMonth.get(month));
 return {version:1,totals:counts(selected),months_utc};
}
function renderShare(){
 const {totals}=selectedCounts();
 const projects=selectedProjects.size?[...selectedProjects].map(directoryLabel).join(', '):'All projects in this report';
 el('shareScope').textContent=projects+' · '+selectedStart+' through '+selectedEnd+' UTC · '+
  quantity(totals.calls,'call')+' · '+quantity(totals.active_tasks,'active task')+' · '+exact(totals.total_tokens)+' tokens';
}
el('downloadCounts').onclick=()=>{
 const file=new Blob([JSON.stringify(selectedCounts(),null,2)+'\n'],{type:'application/json'});
 const anchor=document.createElement('a');
 anchor.href=URL.createObjectURL(file);
 anchor.download='aggregate.json';
 anchor.click();
 setTimeout(()=>URL.revokeObjectURL(anchor.href),30000);
};
