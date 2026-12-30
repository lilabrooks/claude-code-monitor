// Inlined in the offline report. Reuse the history event objects so equal timestamps
// and calls that cross task boundaries still link to the exact row in the timeline.
const inspection=JSON.parse(el('inspection-data').textContent);
const callsByTask=new Map(), allCalls=[];
const callFields={taskSession:'session',taskModel:'model',taskEffort:'effort'};
const reportHistory=JSON.parse(el('context-history-data').textContent);
const labelOrder=(a,b)=>a.localeCompare(b,'en',{numeric:true});
let taskPage=0,explorerRows=[];

function inPeriod(ts){
 if(el('period').value==='all')return true;
 const day=ts.slice(0,10);
 return day>=selectedStart&&day<=selectedEnd;
}
function taskCalls(n){
 return (callsByTask.get(n)||[]).filter(e=>inPeriod(e.ts));
}
function displayTask(t){
 return t.unattributed?'Unattributed calls':('Task '+t.n+' · '+title(t.c));
}
function queueIdentity(task,projects=taskProjectLabels(taskCalls(task.n))){
 const [first='Unknown project',...others]=projects;
 const more=others.length?' <span title="'+escapeText(others.join(', '))+'">+'+exact(others.length)+' more</span>':'';
 return '<span class="task-project">'+projectName(first)+more+'</span> · '+escapeText(displayTask(task));
}
function quantity(n,noun,plural=noun+'s'){
 return exact(n)+' '+(n===1?noun:plural);
}
function confidence(t){
 return Number.isFinite(t.conf)?t.conf.toFixed(2):'—';
}
function defaultTaskOrder(){
 return oneProject()?'savings':usageMode()?'tokens':'cost';
}
function taskSavingsLabel(){
 return usageMode()?'Potential API savings':'Potential savings';
}
function compareTaskSavings(a,b){
 // Keep unowned calls out of the ranked tasks, even if a trial would cost more.
 return Number(!!a.task.unattributed)-Number(!!b.task.unattributed)||
  compareSavings(a,b,'saveDesc')||total(b.sum)-total(a.sum)||a.task.n-b.task.n;
}
function taskSavings(prices,queue=false){
 const history=prices.main&&prices.history;
 if(history&&prices.effortOnly&&prices.low===0&&!prices.effortTokens){
  const uncertain=['sparse','incomplete'].includes(history.status);
  return '<span class="effort-status">'+(uncertain?'Limited history':'No clear drop')+'</span>';
 }
 const amount=queue?savingsText(prices)+partialMark(prices.partial,prices.low):savingsAmount(prices);
 const source=prices.effortSaving?'<small class="effort-status">Incl. effort</small>':'';
 return (prices.low>0?'<b class="saving">'+amount+'</b>':amount)+source;
}
function effortUnavailable(status){
 const reasons={
  sparse:'At least '+inspection.effortHistory.minSessions+' earlier sessions per level are needed.',
  incomplete:'A complete task with one main model, one effort level and matching prices is needed.',
  unclear:'The earlier sessions show no consistent output reduction.',
  alreadyLow:'This task already produced as little output per call as the lower-effort benchmark.',
  estimated:'No estimated reduction applies to these calls.'
 };
 return reasons[status];
}
function effortExplanation(task,prices){
 const h=prices.history;
 if(!h)return '<div class="lead-result effort-explanation"><strong>Estimated savings · '+savingsText(prices)+
  partialMark(prices.partial,prices.low)+'</strong><p class="sub">At fixed usage. Trial quality is unmeasured.</p></div>';
 const baseline=prices.low-prices.effortSaving;
 const fixed=baseline<0?usd(-baseline)+' increase':usd(baseline);
 let basis='';
 if(h.sessions){
  basis=h.sessions.some(Boolean)?'Compared earlier '+task.c+' tasks of '+task.s+' size on '+modelName(task.suggested)+
   ' across projects. '+quantity(h.sessions[0],'session')+' at '+task.e+' effort and '+quantity(h.sessions[1],'session')+
   ' at '+task.trials[0][2]+' effort. ':'No matching earlier sessions at either effort level. ';
 }
 let result;
 if(prices.effortTokens){
  result='<strong>Estimated savings · '+savingsText(prices)+'</strong><p>Model pricing · '+fixed+
   ' &nbsp; Lower effort · '+usd(prices.effortSaving)+' for about '+exact(prices.effortTokens)+' fewer output tokens.</p>';
 }else if(prices.low>0){
  result='<strong>'+savingsText(prices)+' from model pricing'+partialMark(prices.partial,prices.low)+
   ' · Effort impact unknown</strong><p>At fixed usage. '+effortUnavailable(h.status)+'</p>';
 }else{
  result='<strong>Effort savings unavailable</strong><p>'+effortUnavailable(h.status)+' Model pricing alone · '+fixed+'.</p>';
 }
 const benchmark=h.outputPerCall?' Conservative comparison · '+h.outputPerCall.map(exact).join(' → ')+' output tokens per main call.':'';
 return '<div class="lead-result effort-explanation">'+result+'<p class="sub">'+escapeText(basis+benchmark)+
  ' Task difficulty, quality and retries may differ. Input, cache, call count and subagent usage stay fixed.</p></div>';
}
const modelHeading='<span class="model-pair"><span>Model used</span><span>→</span><span>Recommended</span></span>';
el('taskModelsHeading').innerHTML=modelHeading;
function effortLabel(levels){
 const known=levels.filter(level=>level&&level!=='unset');
 if(!known.length)return 'Effort unrecorded';
 return escapeText(known.join(' / '))+' effort'+(known.length<levels.length?' / unrecorded':'');
}
function modelSuggestions(task,id){
 // Size can change the recommended effort even when the model stays the same.
 const targets=task.modelTrials?.[id],options=[];
 for(const [i,[size,label,effort]] of task.trials.entries()){
  const target=Array.isArray(targets)?modelName(targets[i]):label;
  const name=target===modelName(id)||id===task.suggested?'Same model':target;
  const match=options.find(option=>option.name===name&&option.effort===effort);
  if(match)match.sizes.push(size);
  else options.push({name,effort,sizes:[size]});
 }
 return options.map(({name,effort,sizes})=>{
  const scope=options.length>1?' ('+sizes.join(', ')+')':'';
  return '<span class="model-option"><span class="model-recommended">'+escapeText(name+scope)+'</span>'+
   '<span class="effort-recommended">'+effortLabel([effort])+'</span></span>';
 }).join('');
}
function modelEfforts(events){
 // Keep the effort levels of the selected calls paired with their own model.
 const models=new Map();
 for(const {model,effort} of events){
  if(!models.has(model))models.set(model,new Set());
  models.get(model).add(effort);
 }
 return [...models];
}
function taskModels(task,events){
 const main=events.filter(e=>!e.worker);
 return modelEfforts(main.length?main:events).map(([id,levels])=>{
  const used=id?modelName(id):'Unknown model';
  const trial=main.length&&task.flag;
  const next=trial?'<span class="model-change"><span class="model-caption">Recommended </span>'+modelSuggestions(task,id)+'</span>':
   '<span class="model-note"><span class="model-recommended">'+(main.length?'No suggestion':'Subagent only')+'</span></span>';
  return '<span class="model-pair"><span><span class="model-caption">Used </span><span class="model-used">'+escapeText(used)+'</span>'+
   '<span class="effort-used">'+effortLabel([...levels])+'</span></span>'+
   '<span aria-hidden="true">'+(trial?'→':'·')+'</span>'+next+'</span>';
 }).join('');
}
function showTaskTokens(){
 const order=el('taskOrder').value;
 return order==='tokens'||(order!=='cost'&&usageMode());
}
function renderExplorer(){
 const query=el('taskSearch').value.trim().toLowerCase();
 const order=el('taskOrder').value,flag=el('taskFlag').value,role=el('taskThread').value;
 const fields=Object.entries(callFields).filter(([id])=>el(id).value);
 const limits=['minCost','minCalls','minWrites','minReads','maxConfidence'];
 const [cost,calls,written,read,conf]=limits.map(id=>el(id).valueAsNumber);
 updateQueueContext();
 explorerRows=[];
 for(const {task:t,prices,sum} of byNumber.values()){
  if(flag&&((flag==='yes')!==Boolean(t.flag&&prices.main)))continue;
  if(query){
   const match=/^\d+$/.test(query)?t.n===Number(query):
    [displayTask(t),t.id,t.request,t.offer].some(v=>v&&v.toLowerCase().includes(query));
   if(!match)continue;
  }
  if(Number.isFinite(cost)&&!(prices.cost>=cost*1e9))continue;
  if(sum[0]<calls||writes(sum)<written||sum[4]<read)continue;
  if(Number.isFinite(conf)&&!(Number.isFinite(t.conf)&&t.conf<=conf))continue;
  const events=taskCalls(t.n);
  if(!events.some(e=>(!role||e.worker===(role==='worker'))&&fields.every(([id,key])=>e[key]===el(id).value)))continue;
  const recent=events.reduce((latest,e)=>e.ts>latest?e.ts:latest,'');
  const value={cost:prices.cost,calls:sum[0],writes:writes(sum),reads:sum[4],tokens:total(sum),
   confidence:Number.isFinite(t.conf)?-t.conf:NaN,recent:Date.parse(recent)}[order];
  explorerRows.push({task:t,sum,prices,events,recent,value:Number.isFinite(value)?value:-Infinity});
 }
 explorerRows.sort(order==='savings'?compareTaskSavings:(a,b)=>b.value-a.value||a.task.n-b.task.n);
 const unowned=explorerRows.some(row=>row.task.unattributed);
 const count=explorerRows.length-Number(unowned);
 const totals=explorerRows.reduce((sum,row)=>sum.merge(row.prices),new Spend());
 const tokens=showTaskTokens();
 el('explorerTable').dataset.order=order;
 el('taskSavingsHeading').textContent=taskSavingsLabel();
 el('taskSavingsHeading').setAttribute('aria-sort',order==='savings'?'descending':'none');
 const tokenCount=explorerRows.reduce((sum,row)=>sum+total(row.sum),0);
 el('taskMeasure').textContent=tokens?'Total tokens':'Est. cost';
 el('taskPricing').innerHTML=pricingDisclosure(totals);
 el('explorerCount').innerHTML=quantity(count,'task')+(unowned?' + unattributed calls':'')+
  (explorerRows.length?' · '+(tokens?exact(tokenCount)+' tokens':estimate(totals.cost,totals.missing)):'');
 const matches=quantity(explorerRows.length,'result');
 el('filterResults').textContent=' · '+matches;
 el('showFilterResults').textContent=(explorerRows.length?'Show ':'')+matches;
 el('showFilterResults').disabled=!explorerRows.length;
 drawExplorer();
}
function drawExplorer(){
 const start=taskPage*pageSize,end=Math.min(start+pageSize,explorerRows.length);
 const tokens=showTaskTokens();
 const cell=(label,value)=>'<td data-label="'+label+'">'+value+'</td>';
 el('explorerRows').innerHTML=explorerRows.slice(start,end).map(({task:t,sum,prices,events,recent})=>{
  const location=[...new Set(events.map(e=>directoryLabel(e.project)+' · '+e.session))];
  const info=location[0]+(location.length>1?' + '+(location.length-1)+' more':'');
  const name=displayTask(t);
  const label=t.request?t.request.slice(0,135)+(t.request.length>135?'…':''):name;
  const meta=(t.request?name+' · ':'')+recent.slice(0,10)+' · '+t.src;
  const status=t.unattributed?'—':t.flag&&prices.main?'<span class="candidate">Flagged</span>':'Unflagged';
  const measure=tokens?cell('Total tokens','<b>'+exact(total(sum))+'</b>'):cell('Est. cost','<b>'+usd(prices.cost)+'</b>'+partialMark(prices.missing,prices.cost));
  const savings='<td class="task-savings" data-label="'+taskSavingsLabel()+'">'+(t.unattributed?'—':taskSavings(prices))+'</td>';
  return '<tr><td><button class="inspect" data-task="'+t.n+'">'+escapeText(label)+'</button><small>'+escapeText(meta)+
   '</small><small class="task-location">'+escapeText(info)+'</small></td>'+
   '<td class="task-models">'+taskModels(t,events)+'</td>'+measure+savings+
   cell('Calls',exact(sum[0]))+cell('Review',reviewBadge(t)||status)+
   cell('Cache writes',exact(writes(sum)))+cell('Cache reads',exact(sum[4]))+cell('Class confidence',confidence(t))+'</tr>';
 }).join('')||'<tr><td colspan="9" class="empty">No matching calls. Try clearing filters.</td></tr>';
 el('taskRange').textContent=end?(start+1)+'–'+end+' of '+exact(explorerRows.length):'0 results';
 el('prevTasks').disabled=!start;
 el('nextTasks').disabled=end>=explorerRows.length;
}
el('explorerControls').oninput=el('moreFilters').oninput=()=>{taskPage=0;renderExplorer()};
el('prevTasks').onclick=()=>{taskPage--;drawExplorer();focusResult('explorerRows')};
el('nextTasks').onclick=()=>{taskPage++;drawExplorer();focusResult('explorerRows')};

function unknownWrites(event){
 return event.unknownWrites??(event.write_ttl_known===false?event.cache_write_5m:0);
}
function usageLeader(events){
 const priced=!usageMode()&&events.every(e=>e.parts);
 const sums=[0,0,0,0],labels=['Uncached input','Cache writes','Cache reads','Output'];
 for(const e of events){
  const v=priced?e.parts:[e.input,e.cache_write_5m,e.cache_write_1h,e.cache_read,e.output];
  add(sums,[v[0],v[1]+v[2],v[3],v[4]]);
 }
 const amount=Math.max(...sums);
 if(!amount)return '';
 const label=labels[sums.indexOf(amount)],share=percent(amount,sums.reduce((a,b)=>a+b));
 return '<strong>'+label+'</strong>'+helpIcon(label)+' · '+(priced?usd(amount):exact(amount)+' tokens')+
  ' · '+share+(priced?' of estimated cost':' of tokens');
}
function costBreakdown(events,showWarning=true){
 const spend=eventSpend(events);
 const names=['Uncached input','5-min cache writes','1-hour cache writes','Cache reads','Output'];
 const tokens=zero(),parts=zero();
 let unknownTTL=0,unknownPrice=0;
 for(const e of events){
  add(tokens,[e.input,e.cache_write_5m,e.cache_write_1h,e.cache_read,e.output]);
  if(e.parts)add(parts,e.parts);
  const n=unknownWrites(e);
  unknownTTL+=n;
  if(n&&e.parts)unknownPrice+=Math.round(e.parts[1]*n/e.cache_write_5m);
 }
 if(!Number.isFinite(spend.cost))parts.fill(NaN);
 const cost=spend.cost;
 const writeCost=parts[1]+parts[2];
 const colors=['var(--input)','var(--write)','var(--long-write)','var(--read)','var(--out)'];
 const row=(label,num,price)=>'<tr><th scope="row">'+label+'</th><td>'+exact(num)+'</td><td>'+usd(price)+'</td></tr>';
 if(unknownTTL){
  tokens[1]-=unknownTTL;
  tokens[5]=unknownTTL;
  parts[1]-=unknownPrice;
  parts[5]=Number.isFinite(cost)?unknownPrice:NaN;
  names.push('Writes · unknown duration');
  colors.push('var(--muted)');
 }
 const rows=names.map((name,i)=>row('<i class="spot" style="background:'+colors[i]+'"></i>'+name,tokens[i],parts[i]));
 const bar=cost>0?'<div class="token-bar" aria-hidden="true">'+names.map((_,i)=>
  '<span style="background:'+colors[i]+';width:'+100*parts[i]/cost+'%"></span>').join('')+'</div>':'';
 const share=cost>0?' · '+percent(writeCost,cost)+' of estimated cost':'';
 const note=unknownTTL?'<p class="sub">Duration unverified for '+exact(unknownTTL)+' write tokens. Prices use the exported buckets. The scanner assumes 5 minutes when duration is missing.</p>':'';
 return (showWarning?pricingWarning(spend,'',false):'')+'<p class="sub"><b>Cache writes</b> · '+usd(writeCost)+share+'</p>'+bar+
  '<div class="tablewrap"><table class="cost-table"><thead><tr><th>Usage</th><th>Tokens</th><th>'+(spend.missing?'Priced calls only':'Est. cost')+'</th></tr></thead><tbody>'+
  rows.join('')+'</tbody><tfoot>'+row('Total',tokens.reduce((a,b)=>a+b,0),cost)+'</tfoot></table></div>'+note;
}
function timeLabel(event){
 return escapeText(event.ts.slice(0,19).replace('T',' ')+' UTC');
}
function threadName(event){
 return escapeText(event.threadLabel||event.session+' · '+(event.worker?'Worker':'Main'));
}
function writeCost(event){
 return event.parts?event.parts[1]+event.parts[2]:null;
}
function timelineLink(event,label){
 if(!Number.isInteger(event.thread))return '';
 return '<button class="jump-call" data-thread="'+event.thread+'" data-event="'+event.index+'">'+label+' →</button>';
}
function jumpToEvent(button){
 const thread=rawHistory.threads.find(t=>t.n===Number(button.dataset.thread));
 const event=thread.events[Number(button.dataset.event)];
 if(el('detail').open)el('detail').close();
 showPane('history');
 el('historyThread').value=String(thread.n);
 selectHistoryThread();
 const index=historyEvents.indexOf(event);
 if(index<0)return;
 historyOffset=Math.floor(index/historyPageSize)*historyPageSize;
 renderHistoryPage();
 el('historyEvent'+index).focus();
}
function largestCalls(events){
 const metric=el('callOrder').value;
 const score=e=>({cost:e.cost,writes:e.cache_write_5m+e.cache_write_1h,writeCost:writeCost(e),tokens:e.context+e.output})[metric];
 const ranked=[...events].sort((a,b)=>(score(b)??-1)-(score(a)??-1)||a.ts.localeCompare(b.ts));
 el('topCalls').innerHTML=ranked.slice(0,5).map(e=>'<li><span><b>'+usd(e.cost)+'</b> · '+
  exact(e.context+e.output)+' tokens · '+exact(e.cache_write_5m+e.cache_write_1h)+' writes ('+usd(writeCost(e))+')<small>'+
  timeLabel(e)+' · '+threadName(e)+'</small><small>'+escapeText(e.unpriced||e.model)+' · '+
  escapeText(e.effort==='unset'?'Effort unrecorded':e.effort+' effort')+'</small></span>'+timelineLink(e,'Context')+'</li>').join('');
}
function workerComparison(events,cost,mainModels){
 const projects=taskProjectLabels(events);
 const heading=projects.length===1?'Subagent in '+escapeText(projects[0]):'Subagent calls';
 const models=modelEfforts(events).map(([id,levels])=>'<div class="config"><b>'+
  escapeText(id?modelName(id):'Unknown model')+'</b><span>'+effortLabel([...levels])+'</span></div>').join('');
 return '<div class="compare-detail worker-detail"><div><h3>'+heading+'</h3>'+models+
  '<strong class="cost-est">'+cost+'</strong></div><div><h3>Whole task · main model</h3>'+mainModels+'</div></div>';
}
function inspect(n,view='detailBody'){
 const t=historyTasks.get(n);
 if(!t)return;
 // History and Efficiency deliberately ignore task-type and label-source filters.
 const events=taskCalls(n);
 if(!events.length)return;
 const prices=taskSpend(t,inPeriod);
 const projects=taskProjectLabels(events),heading=el('detailTitle');
 heading.innerHTML=queueIdentity(t,projects);
 // Announce every selected project, including those behind the compact +N.
 heading.setAttribute('aria-label',[...projects,displayTask(t)].join(' · '));
 const candidate=t.flag&&prices.main;
 const why=candidate?'<h3>Why it was flagged</h3><ul>'+t.why.map(s=>'<li>'+escapeText(flagReason(s,t))+'</li>').join('')+'</ul>'+
  '<a class="trial-guide" href="https://code.claude.com/docs/en/best-practices#change-the-model-and-effort" target="_blank" rel="noopener noreferrer">'+
  'How to change the model and effort in Claude Code ↗</a>':'';
 const request=t.unattributed?'Calls without a known task owner.':t.request||'Request excerpt omitted. Rebuild with dashboard --include-requests to include all available excerpts.';
 const trial=candidate?'<div><h3>Policy trial</h3>'+trialConfig(t,prices)+'</div>':'';
 const note=candidate?effortExplanation(t,prices):'';
 const labels=t.unattributed?'':('<p class="sub">'+escapeText(t.labelSource)+' · '+escapeText(t.s)+' scope · Class confidence '+confidence(t)+helpIcon('class confidence','confidence')+
  ' · '+(events.every(e=>e.worker)?'Worker calls only. No main model to change in this selection.':escapeText(t.verdict||'No verdict'))+'</p>'+
  (t.src==='Inherited'?'<p class="sub">The rule carried the previous task’s label forward. Check which action the user accepted.</p>':''));
 const models=t.observed?.length?actualConfig(t):'<span class="sub">No main-thread configuration</span>';
 const locations=[...new Set(events.map(e=>directoryLabel(e.project)+' · '+e.session))];
 const workers=events.filter(e=>e.worker).length;
 const workerOnly=workers===events.length&&!t.unattributed;
 const config=t.unattributed?'':'<p class="sub">'+(workerOnly?'Only the selected subagent calls count toward this cost.':
  'Configurations describe the whole task’s main thread. Costs include selected worker calls.')+
  (t.split?' This task spans projects. Only calls in the selection count here. Reviews apply to the whole task.':'')+'</p>';
 const id=t.id?'<label class="sub">Task ID in the local report<input class="taskid" readonly value="'+escapeText(t.id)+'"></label>':'';
 const cost=estimate(prices.cost,prices.missing);
 const amount=usageMode()?exact(events.reduce((s,e)=>s+e.context+e.output,0))+' tokens':cost;
 const comparison=workerOnly?workerComparison(events,cost,models):
  '<div class="compare-detail"><div><h3>Actually used</h3>'+models+'<strong class="cost-est">'+cost+'</strong></div>'+trial+'</div>';
 el('detailBody').innerHTML='<p class="detail-request">'+escapeText(request)+'</p>'+requestContext(t)+
  (candidate?comparison+note+why:'')+pricingWarning(prices)+
  '<div class="'+(candidate?'usage-summary':'lead-result')+'"><strong>'+amount+'</strong><div>'+usageLeader(events)+'</div></div>'+
  '<p class="sub" id="detailDates"></p>'+
  '<p class="sub">'+quantity(events.length,'call')+' · '+exact(workers)+' from subagents · '+exact(events.reduce((s,e)=>s+e.context-e.cache_read+e.output,0))+' tokens excl. reads</p>'+
  (candidate?'':comparison)+
  '<details class="fold" id="taskMetadata"><summary>Classification and request details</summary>'+labels+
  '<p class="sub">'+escapeText(locations.join(', '))+'</p>'+config+id+'</details>'+
  '<details class="fold" id="taskCosts"><summary>Cost and token breakdown</summary>'+costBreakdown(events,false)+'</details>'+
  '<details class="fold" id="taskCalls"><summary>Largest calls</summary><div class="history-controls"><label>Rank up to five calls by<select id="callOrder">'+
  '<option value="cost">Estimated cost</option><option value="tokens">Total tokens</option><option value="writes">Cache write tokens</option><option value="writeCost">Cache write cost</option></select></label></div>'+
  '<ol id="topCalls" class="call-list"></ol></details>';
 el('detailDates').textContent=selectedStart+' through '+selectedEnd+' UTC';
 if(usageMode())el('callOrder').value='tokens';
 el('callOrder').onchange=()=>largestCalls(events);
 largestCalls(events);
 const dialog=el('detail');
 openReview(t,events,view,dialog.open&&reviewTask?.n===n);
 if(!dialog.open)dialog.showModal();
 dialog.scrollTop=0;
}
for(const id of ['previewRows','explorerRows','historyRows','diagnostics','detailBody']){
 el(id).onclick=e=>{
  const button=e.target.closest('button');
  if(button?.dataset.thread)jumpToEvent(button);
  else if(button?.dataset.task)inspect(Number(button.dataset.task));
 };
}

// Each finding uses the period's calls across all task types. Never count a tool
// result as a task-owned event or add its estimate to measured prompt tokens.
function firstAfter(events,ts){
 let lo=0,hi=events.length;
 while(lo<hi){
  const mid=Math.floor((lo+hi)/2);
  if(events[mid].ts<=ts)lo=mid+1;
  else hi=mid;
 }
 return lo;
}
function threadFindings(){
 const growth=[],compactions=[],errors=[],results=[];
 for(const thread of rawHistory.threads){
  const calls=[],markers=[];
  for(const event of thread.events){
   if(!inPeriod(event.ts))continue;
   if(event.kind==='call')calls.push(event);
   else if(event.kind==='compaction')markers.push(event);
  }
  compactions.push(...markers);
  if(calls.length){
   const first=calls[0],peak=calls.reduce((a,b)=>b.context>a.context?b:a);
   growth.push({first,peak,delta:peak.context-first.context});
  }
  for(const ts of thread.errors||[]){
   if(inPeriod(ts))errors.push({ts,threadLabel:thread.label});
  }
  const boundaries=thread.boundaries||markers;
  for(const [ts,tokens] of thread.results||[]){
   if(!inPeriod(ts))continue;
   const stop=boundaries[firstAfter(boundaries,ts)],start=firstAfter(calls,ts);
   const later=(stop?firstAfter(calls,stop.ts):calls.length)-start;
   results.push({ts,threadLabel:thread.label,tokens,later,carried:tokens*later,next:later?calls[start]:null});
  }
 }
 return {growth,compactions,errors,results};
}
function renderEfficiency(){
 const calls=allCalls.filter(e=>inPeriod(e.ts));
 const dates=el('period').value==='all'?'All scanned dates':selectedStart+' through '+selectedEnd+' UTC';
 el('efficiencyStatus').textContent=dates+' · All task types and label sources · '+quantity(calls.length,'call')+'.'+projectCoverage();
 el('efficiencyCosts').innerHTML=calls.length?costBreakdown(calls):'<p>No model calls in this period.</p>';
 el('efficiencyLead').innerHTML=usageLeader(calls)||(calls.length?'No measured usage.':'No model calls in this period.');
 el('efficiencyBreakdown').hidden=!calls.length;
 const {growth,compactions,errors,results}=threadFindings();
 const cards=[];
 const sum=(rows,fn)=>rows.reduce((s,r)=>s+fn(r),0);
 const top=(rows,fn)=>rows.slice().sort((a,b)=>fn(b)-fn(a)).slice(0,5);
 const evidence=(e,detail,target=e)=>{
  const owner=e.task?'<button class="task-link" data-task="'+e.task+'">Task '+e.task+'</button>':'';
  return '<li><span><b>'+detail+'</b><br>'+timeLabel(e)+' · '+threadName(e)+'</span><span>'+owner+
   (target?timelineLink(target,target===e?'Context':'Next call'):'')+'</span></li>';
 };
 function finding(id,name,metric,explanation,examples,open=false,method=''){
  cards.push('<details class="diagnostic" id="eff-'+id+'"'+(open?' open':'')+'><summary>'+name+
    '<span>'+metric+'</span></summary><p>'+escapeText(explanation)+'</p>'+
    (examples.length?'<ol>'+examples[0]+'</ol>':'')+
    (method?'<details class="extra-examples"><summary>How we counted</summary><p>'+escapeText(method)+'</p></details>':'')+
    (examples.length>1?'<details class="extra-examples"><summary>Show '+(examples.length-1)+' more</summary><ol>'+examples.slice(1).join('')+'</ol></details>':'')+'</details>');
 }
 const writesOf=e=>e.cache_write_5m+e.cache_write_1h;
 const large=calls.filter(e=>writesOf(e)>=inspection.rebuildMin);
 const candidates=large.filter(e=>Number.isFinite(e.overlap));
 const bound=sum(candidates,e=>e.overlap);
 const rebuilds=inspection.signals?quantity(candidates.length,'possible rebuild')+' · up to '+exact(bound)+' overlapping tokens. ':'';
 finding('writes','Largest cache writes by tokens',quantity(large.length,'call'),
  'At least '+exact(inspection.rebuildMin)+' write tokens per call. Rates can vary by model and cache duration.',
  top(large,writesOf).map(e=>evidence(e,exact(writesOf(e))+' write tokens ('+usd(writeCost(e))+') · '+exact(e.cache_read)+' reads'+
   (Number.isFinite(e.overlap)?' · up to '+exact(e.overlap)+' overlap':''))),large.length>0,
  rebuilds+'A possible rebuild requires fewer reads than writes and a previous call, which can precede the period. '+
  'Compare writes with previous calls, idle gaps or model changes. Counts alone cannot prove cache reuse.');
 const workers=calls.filter(e=>e.worker);
 const spend=eventSpend(workers);
 finding('workers','Subagent usage',quantity(workers.length,'call')+' · '+usd(spend.cost)+partialMark(spend.missing,spend.cost),
  exact(sum(workers,e=>e.context+e.output))+' tokens. Review the largest worker calls and check whether their scope justified the model. These calls already count toward usage.',
  top(workers,e=>e.context+e.output).map(e=>evidence(e,escapeText(e.model)+' · '+exact(e.context+e.output)+' tokens · '+usd(e.cost))));
 if(rawHistory.available){
  finding('growth','Context growth',quantity(growth.length,'thread'),
   'First observed prompt to peak in each thread, ranked by increase. Check where context grew and whether it was still needed. A date slice can start mid-session.',
   top(growth,g=>g.delta).map(g=>evidence(g.peak,exact(g.first.context)+' → '+exact(g.peak.context)+' tokens')));
  const size=n=>Number.isFinite(n)?exact(n):'unknown';
  finding('compactions','Compactions',exact(compactions.length)+' recorded',
   'Inspect before and after token counts where recorded. Check the next calls for context growth. Missing counts cannot establish the effect.',
   compactions.sort((a,b)=>b.ts.localeCompare(a.ts)).slice(0,5).map(e=>evidence(e,escapeText(title(e.trigger))+' · '+size(e.before)+' → '+size(e.after)+' tokens')));
 }
 if(inspection.signals){
  const starts=calls.filter(e=>e.session_start);
  finding('starts','Session startup',quantity(starts.length,'main thread'),
   'First prompt size includes the initial request. Inspect tools and instructions in a fresh session with /context. These sizes cannot establish how much was read from cache later.',
   top(starts,e=>e.context).map(e=>evidence(e,exact(e.context)+' prompt tokens')));
  const switches=calls.filter(e=>e.model_switch);
  finding('switches','Model changes',quantity(switches.length,'switch','switches'),
   'The preceding call in the same thread used a different model and may precede the selection. Compare writes around each switch before attributing a rebuild to the change.',
   top(switches,writesOf).map(e=>evidence(e,'To '+escapeText(e.model)+' · '+exact(writesOf(e))+' writes')));
  const stops=calls.filter(e=>e.max_tokens_stop);
  finding('stops','Truncated responses',quantity(stops.length,'call'),
   'The response stopped at max_tokens. Check for follow-up work. A stop alone cannot establish whether the task failed.',
   top(stops,e=>e.output).map(e=>evidence(e,exact(e.output)+' output tokens')));
 }
 const hasResults=rawHistory.available&&rawHistory.threads.every(t=>Array.isArray(t.results));
 const hasErrors=rawHistory.available&&rawHistory.threads.every(t=>Array.isArray(t.errors));
 if(hasResults){
  finding('results','Large tool results',quantity(results.length,'result'),
   'Check if narrower reads could help. Actual retention and task ownership are unknown.',
   top(results,r=>r.carried).map(r=>evidence(r,'~'+exact(r.tokens)+' tokens × '+quantity(r.later,'later call'),r.next)),false,
   'Estimated '+exact(sum(results,r=>r.carried))+' tokens carried. Results of at least '+exact(inspection.resultMin)+
   ' estimated tokens use about '+inspection.charsPerToken+' characters per token. Size is multiplied by later calls in this period through the next compaction.');
 }
 if(hasErrors){
  finding('errors','API errors',exact(errors.length)+' logged',
   'Review the most recent error times alongside the thread’s calls. No task owner or retry cost can be inferred from these records.',
   errors.sort((a,b)=>b.ts.localeCompare(a.ts)).slice(0,5).map(e=>evidence(e,'API error',null)));
 }
 if(!inspection.signals||!hasResults||!hasErrors){
  cards.unshift('<p class="sub">Some diagnostics are unavailable in this export. Run a fresh scan and rebuild the dashboard to include them.</p>');
 }
 el('diagnostics').innerHTML=cards.join('');
}

// Rank observed activity on one basis, never add overlapping groups or turn them into savings.
function renderFindings(usage,cost){
 const priced=!usageMode()&&Number.isFinite(cost)&&cost>0&&allCalls.every(e=>e.parts||!inPeriod(e.ts));
 const basis=priced?cost:total(usage);
 const findings=[];
 const amount=n=>priced?usd(n):compact(n)+' tokens';
 const addFinding=(score,heading,note,action,target)=>{
  if(score>0)findings.push({score,heading,note,action,target});
 };
 const components=[0,0,0,0],daily=new Map();
 const worker={count:0,amount:0},starts={count:0,amount:0},switches={count:0,amount:0},stops={count:0,amount:0};
 let largeWrites=0;
 function include(group,n){group.amount+=n;group.count++}
 for(const e of allCalls){
  if(!inPeriod(e.ts))continue;
  const write=e.cache_write_5m+e.cache_write_1h;
  if(write>=inspection.rebuildMin)largeWrites++;
  add(components,priced?[e.parts[0],e.parts[1]+e.parts[2],e.parts[3],e.parts[4]]:[e.input,write,e.cache_read,e.output]);
  const n=priced?e.cost:e.context+e.output;
  const day=e.ts.slice(0,10);
  if(!daily.has(day))daily.set(day,{count:0,amount:0});
  include(daily.get(day),n);
  if(e.worker)include(worker,n);
  if(e.session_start)include(starts,n);
  if(e.model_switch)include(switches,n);
  if(e.max_tokens_stop)include(stops,n);
 }
 const labels=['Uncached input','Cache writes','Cache reads','Output'];
 for(const [i,component] of components.entries()){
  const writesLead=i===1&&largeWrites;
  addFinding(component,labels[i],percent(component,basis)+' of '+(priced?'estimated cost':'tokens'),
   writesLead?'Inspect large writes':'See the breakdown','data-diagnostic="'+(writesLead?'writes':'costs')+'"');
 }
 let largest=null,costLeader=null;
 for(const {task,sum,prices} of byNumber.values()){
  if(task.unattributed)continue;
  const score=priced?prices.cost:total(sum);
  if(!largest||score>largest.score)largest={task,sum,score};
  if(Number.isFinite(prices.cost)&&(!costLeader||prices.cost>costLeader.score)){
   costLeader={task,score:prices.cost};
  }
 }
 if(largest)addFinding(largest.score,displayTask(largest.task),quantity(largest.sum[0],'call')+' in the largest task',
  'Inspect task','data-task="'+largest.task.n+'"');
 if(daily.size>1){
  const [day,peak]=[...daily].sort((a,b)=>b[1].amount-a[1].amount)[0];
  if(peak.amount!==largest?.score||peak.count!==largest.sum[0]){
   addFinding(peak.amount,'Peak day · '+day,quantity(peak.count,'call')+(selectedProjects.size?' in this selection':' across all projects'),'Explore this day','data-day="'+day+'"');
  }
 }
 for(const [id,name,group] of [['workers','Subagent calls',worker],['starts','Session starts',starts],
   ['switches','Model changes',switches],['stops','Truncated responses',stops]]){
  addFinding(group.amount,name,quantity(group.count,'call')+' · '+percent(group.amount,basis)+' of '+(priced?'cost':'tokens'),
   'Inspect evidence','data-diagnostic="'+id+'"');
 }
 const selected=findings.sort((a,b)=>b.score-a.score).slice(0,3);
 const shortcut=el('largestTask');
 const byCost=!usageMode()&&costLeader!==null;
 const leader=byCost?costLeader:largest;
 shortcut.hidden=!leader||selected.some(f=>f.target==='data-task="'+leader.task.n+'"');
 if(!shortcut.hidden){
  shortcut.dataset.task=leader.task.n;
  const name=byCost&&!priced?'Highest known cost':'Largest task';
  shortcut.innerHTML=name+' · '+escapeText(displayTask(leader.task))+' · '+(byCost?usd(leader.score):amount(leader.score))+' →';
 }
 overviewAlerts();
 el('findingBasis').textContent=selected.length?'Ranked by '+(priced?'estimated cost':'token volume')+'. Groups can overlap.':'';
 el('findings').innerHTML=selected.map(({score,heading,note,action,target},i)=>
  '<button id="finding'+i+'" '+target+'><b>'+escapeText(heading)+'</b><strong>'+amount(score)+'</strong><span>'+
  escapeText(note)+'</span><small>'+action+' →</small></button>').join('')||
  '<p class="empty">No usage to rank for these dates.</p>';
}
