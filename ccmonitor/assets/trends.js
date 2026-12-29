// All periods use UTC call dates. A saved dashboard stays anchored to its scan day.
const reporting=inspection.reporting;
const quickPeriods={today:1,week:7,rolling:30};
const scanTime=Date.parse(reporting.generated);
const scanDay=Number.isFinite(scanTime)?new Date(scanTime).toISOString().slice(0,10):last;
const midnight=day=>Date.parse(day+'T00:00:00Z');
const shiftDay=(day,n)=>new Date(midnight(day)+n*86400000).toISOString().slice(0,10);
const usageMode=()=>['subscription','task'].includes(el('reportMode').value);
const subscriptionMode=()=>el('reportMode').value==='subscription';
const taskMode=()=>el('reportMode').value==='task';
const preferencesKey='ccmonitor.trends.v1.'+reviewSettings.scope;
const validLimit=v=>Number.isFinite(v)&&v>=0;
function checkedPreferences(raw){
 const prefs={day:null,session:null};
 for(const name of ['day','session'])if(validLimit(raw?.[name]))prefs[name]=raw[name];
 if(validLimit(raw?.confidence)&&raw.confidence<=1)prefs.confidence=raw.confidence;
 if([...el('reportMode').options].some(o=>o.value===raw?.mode))prefs.mode=raw.mode;
 if([...el('queueVisibility').options].some(o=>o.value===raw?.queue))prefs.queue=raw.queue;
 return prefs;
}
let preferences=checkedPreferences(null),trendPage=0,sessionCount=8,trendLength=1;
try{preferences=checkedPreferences(JSON.parse(localStorage.getItem(preferencesKey)))}catch{}
el('reportMode').value=reporting.mode||preferences.mode||'api';
if(!el('reportMode').value)el('reportMode').value='api';
tokenDetail=showReads=usageMode();
for(const name of ['day','session'])el(name+'Limit').value=preferences[name]??'';
for(const id of ['start','end']){
 el(id).min='';
 el(id).max=[el(id).max,scanDay].sort().at(-1);
}
el('trendEnd').max=[last,scanDay].sort().at(-1);
function savePreferences(){
 try{localStorage.setItem(preferencesKey,JSON.stringify(preferences));return true}
 catch{return false}
}
function describeMode(){
 const mode=el('reportMode').value;
 const note={
  api:'',
  bedrock:'Endpoint estimates use '+(reporting.bundled?'bundled rates.':'your local price table. Check that rates include your discounts.'),
  subscription:pane==='overview'?'':'API estimates can’t predict your bill or quota.',
  task:'Active tasks have attributed calls. Mark completed work under Compare & review. Only whole tasks count toward completed averages.'
 };
 el('reportNotice').hidden=!pricingNotice||pane==='overview';
 const stamp=Number.isFinite(scanTime)?'Scanned '+new Date(scanTime).toISOString().slice(0,16).replace('T',' ')+' UTC.':'Scan time unavailable. Shortcuts end on the last recorded day.';
 el('scanStamp').textContent=stamp;
 const dates=first?(selectedStart===selectedEnd?selectedStart:selectedStart+' – '+selectedEnd)+' UTC':'No recorded calls';
 el('scopeDates').textContent=pane==='monthly'?'Report · '+(first?first+' – '+last+' UTC':dates):pane==='trends'?'Report selection · '+dates:dates;
 el('modeNote').textContent=note[mode];
 el('trendTitle').textContent=usageMode()?'Token use over time':'Spend over time';
 el('oppsTitle').textContent=usageMode()?'Highest usage tasks':'Pending trials';
 el('oppsNote').textContent=usageMode()?'Inspect the largest tasks by tokens, including cache reads.':'Unreviewed tasks with positive estimated savings. The confidence filter applies here. Policy totals include reviewed tasks.';
}
el('reportMode').onchange=()=>{
 preferences.mode=el('reportMode').value;
 tokenDetail=showReads=usageMode();
 if(!oneProject()&&['tokens','cost'].includes(el('taskOrder').value))el('taskOrder').value=defaultTaskOrder();
 const saved=savePreferences();
 redraw();
 if(pane==='trends')renderTrends();
 if(pane==='projects')renderCatalog();
 if(pane==='efficiency')renderEfficiency();
 if(pane==='outcomes')renderOutcomes();
 if(pane==='monthly')renderMonth();
 if(!saved)el('modeNote').textContent+=' Browser storage unavailable. Mode applies to this tab only.';
};
function metricCards(cards){
 return cards.map(([label,value,note])=>{
  const key=label.startsWith('Estimated cost')?'cost':label.startsWith('Potential ')?'savings':label;
  return '<article class="metric"><h2>'+label+helpIcon(label,key)+'</h2><strong>'+value+'</strong><small>'+note+'</small></article>';
 }).join('');
}
function marked(t,n){
 return t?.whole&&journal.get(t.reviewKey)?.complete&&Object.values(t.days).reduce((sum,day)=>sum+day[0],0)===n;
}
function average(n,d){return d?n/d:NaN}
function rounded(n){return Number.isFinite(n)?exact(Math.round(n)):'—'}
function summaryCards(usage,count,cards){
 if(el('reportMode').value==='bedrock'){
  const selected=allCalls.filter(e=>inPeriod(e.ts));
  const unmarked=selected.filter(e=>!e.endpoint);
  const endpoint=(key,label)=>{
   const calls=selected.filter(e=>e.endpoint===key);
   const spend=eventSpend(calls);
   return [label,calls.length?usd(spend.cost):'—',quantity(calls.length,'identified call')+
    (spend.missing?' · '+exact(spend.missing)+' unpriced':'')];
  };
  return [[cards[0][0],cards[0][1],quantity(unmarked.length,'call')+' without an endpoint label'],
   endpoint('regional','Regional profiles'),endpoint('global','Global profiles')];
 }
 if(!usageMode())return cards;
 let owned=0,done=0,completed=0;
 for(const {task,sum} of byNumber.values()){
  if(task.unattributed)continue;
  owned+=total(sum);
  if(marked(task,sum[0])){completed++;done+=total(sum)}
 }
 const active=['Tokens / active task',rounded(average(owned,count)),quantity(count,'active task')+' · attributed calls only'];
 const tokens=['Total tokens',compact(total(usage)),exact(total(usage))+' incl. cache reads'];
 const finished=['Tokens / completed task',rounded(average(done,completed)),completed?quantity(completed,'marked task'):'No whole tasks marked complete'];
 return taskMode()?[active,finished,tokens]:[tokens,['Model calls',exact(usage[0]),exact(excl(usage))+' tokens excl. reads'],active];
}
function usageOpportunities(){
 const ranked=[...byNumber.values()].filter(item=>!item.task.unattributed).sort((a,b)=>total(b.sum)-total(a.sum));
 el('opps').innerHTML=ranked.slice(0,3).map(({task:t,sum})=>
  '<button class="opp" data-task="'+t.n+'"><b>'+escapeText(displayTask(t))+'</b><small>'+quantity(sum[0],'call')+
  '</small><strong>'+compact(total(sum))+' →</strong></button>').join('')||'<p class="sub">No attributed tasks in this period.</p>';
 return ranked[0];
}

// Count each owner once per group. Unattributed usage stays in totals, out of task averages.
function usageGroup(calls){
 const owners=new Map(),models=new Map();
 const spend=eventSpend(calls);
 let tokens=0,owned=0,cache=0,reads=0,complete=0,done=0;
 for(const e of calls){
  const amount=e.context+e.output;
  tokens+=amount;
  if(e.parts){
   cache+=e.parts[1]+e.parts[2]+e.parts[3];
   reads+=e.parts[3];
  }
  models.set(e.model,(models.get(e.model)||0)+1);
  if(!e.task)continue;
  if(!owners.has(e.task))owners.set(e.task,{calls:0,tokens:0});
  const owner=owners.get(e.task);
  owner.calls++;
  owner.tokens+=amount;
  owned+=amount;
 }
 for(const [id,owner] of owners){
  if(marked(historyTasks.get(id),owner.calls)){complete++;done+=owner.tokens}
 }
 if(!Number.isFinite(spend.cost))cache=reads=NaN;
 return {count:calls.length,tokens,tasks:owners.size,owned,complete,perDone:average(done,complete),
  perTask:average(owned,owners.size),cache,reads,models,spend,cost:calls.length?spend.cost:NaN};
}
function groupCalls(calls,key,measure=usageGroup){
 const groups=new Map();
 for(const e of calls){
  const k=key(e);
  if(!groups.has(k))groups.set(k,[]);
  groups.get(k).push(e);
 }
 return new Map([...groups].map(([k,v])=>[k,measure(v)]));
}
function delta(a,b,comparable){
 if(!comparable||!Number.isFinite(a)||!Number.isFinite(b)||!b)return '';
 return a===b?'Unchanged':(a>b?'Up ':'Down ')+percent(Math.abs(a-b),b);
}
function trendMetrics(now,prior,comparable){
 const metric=(label,key,format)=>{
  const dollars=key==='cost';
  const previous=prior.count?format(prior[key])+(dollars?partialMark(prior.spend.missing,prior.cost):''):'—';
  const change=delta(now[key],prior[key],comparable&&(!dollars||!(now.spend.missing||prior.spend.missing)));
  const note=prior.count?'Previous '+previous+(change?' · '+change:''):'';
  return [label,now.count?format(now[key]):'—',note];
 };
 const cost=metric(now.spend.missing&&Number.isFinite(now.cost)?'Estimated cost · Partial':'Estimated cost','cost',usd);
 const tokens=metric('Total tokens','tokens',compact);
 const calls=metric('Model calls','count',exact);
 const perTask=metric('Tokens / active task','perTask',rounded);
 const perDone=metric('Tokens / completed task','perDone',rounded);
 el('periodMetrics').innerHTML=metricCards(taskMode()?[perTask,perDone,tokens]:usageMode()?[tokens,calls,perTask]:[cost,tokens,perTask]);
 el('taskAverages').textContent=quantity(now.count,'call')+' · '+quantity(now.tasks,'active task')+' · '+
  exact(now.tokens-now.owned)+' unattributed tokens excluded from averages. Tokens include reads.'+
  (taskMode()?' Whole tasks marked complete · '+now.complete+' now, '+prior.complete+' previously.':'');
}
function trendCell(name,content,wide=false){
 return '<td data-label="'+name+'"'+(wide?' class="wide"':'')+'>'+content+'</td>';
}
// Use the same task-level trial ranges as Overview, once per task and project.
function projectUsage(calls,members=selectedMembers(clusterFor.get(calls[0].project)),sources=historyTasks){
 const group=usageGroup(calls);
 const dates=new Map(),spend=new Spend();
 for(const e of calls){
  const n=e.task??0;
  if(!dates.has(n))dates.set(n,new Set());
  dates.get(n).add(e.ts.slice(0,10));
 }
 for(const [n,days] of dates){
  // Merge member calls before pricing a single scope choice for a shared task.
  const parts=members.map(name=>projectViews.get(name).parts[n]).filter(Boolean);
  const source=sources.get(n);
  const task=parts.length>1?mergeProjectParts(source,parts):projectTask(source,parts[0]);
  spend.merge(taskSpend(task,day=>days.has(day)));
 }
 // A time cutoff can exclude part of a day. Never use a larger daily total.
 if(spend.calls===group.count)group.spend=spend;
 group.savingsLow=spend.calls===group.count?spend.low:NaN;
 group.savings=spend.calls===group.count?savingsAmount(spend):'Unavailable';
 return group;
}
// Use the conservative end of a range before rounding. Unknown savings rank
// behind every estimate, with token volume breaking ties in Subscription.
function compareProjectUsage(a,b){
 const score=n=>Number.isFinite(n)?n:-Infinity;
 if(subscriptionMode()){
  const difference=score(b?.savingsLow)-score(a?.savingsLow);
  if(difference)return difference;
 }
 const measure=usageMode()?'tokens':'cost';
 return score(b?.[measure])-score(a?.[measure])||0;
}
function projectComparison(current,previous,covered){
 const owner=e=>clusterFor.get(e.project);
 const now=groupCalls(current,owner,projectUsage),prior=groupCalls(previous,owner);
 const coverage=new Spend();
 for(const group of now.values())coverage.merge(group.spend);
 el('trendPricing').innerHTML=pricingWarning(coverage,'Selected period')+
  pricingWarning(eventSpend(previous),'Previous period',false);
 const names=[...new Set([...now.keys(),...prior.keys()])];
 const savingsHeading=el('projectSavingsHeading');
 const savingsLabel=subscriptionMode()?'Potential API savings':'Potential savings';
 savingsHeading.textContent=savingsLabel;
 if(subscriptionMode())savingsHeading.setAttribute('aria-sort','descending');
 else savingsHeading.removeAttribute('aria-sort');
 names.sort((a,b)=>compareProjectUsage(now.get(a),now.get(b))||labelOrder(a.label,b.label));
 el('projectRows').innerHTML=names.map(name=>{
  const a=now.get(name),b=prior.get(name);
  const members=selectedMembers(name);
  const partial=members.length<name.members.length;
  const label='<button class="task-link" data-project="'+escapeText(name.label)+'">'+
   projectName(name.label)+'</button><small>'+name.kind+(name.members.length>1?' · '+
   (partial?exact(members.length)+' of ':'')+quantity(name.members.length,'directory','directories'):'')+'</small>';
  function stat(key,format){
   const dollars=key==='cost';
   const value=g=>g?format(g[key])+(dollars?partialMark(g.spend.missing,g.cost):''):'—';
   const comparable=covered&&(!dollars||!(a?.spend.missing||b?.spend.missing));
   const change=delta(a?.[key],b?.[key],comparable);
   return value(a)+(b?'<small>Prev. '+value(b)+(change?' · '+change:'')+'</small>':'');
  }
  const mix=a?[...a.models.entries()].sort((x,y)=>y[1]-x[1]).map(([m,n])=>
   escapeText(modelName(m))+' '+exact(n)).join('<br>'):'—';
  const cache=a?usd(a.cache)+partialMark(a.spend.missing,a.cache)+'<small>'+usd(a.reads)+' reads<br>'+usd(a.cache-a.reads)+' writes</small>':'—';
  return '<tr'+(selectedProjects.size?' class="picked"':'')+'><th scope="row">'+label+'<small>'+
    (a?quantity(a.tasks,'task')+' · '+quantity(a.count,'call'):'No current calls')+'</small></th>'+
    trendCell('Est. cost',stat('cost',usd))+trendCell(savingsLabel,a?.savings??'—')+trendCell('Tokens',stat('tokens',exact))+
    trendCell('Tokens / task',stat('perTask',rounded))+trendCell('Cache cost',cache)+trendCell('Model mix by calls',mix,true)+'</tr>';
 }).join('')||'<tr><td colspan="7">No recorded project activity in either period.</td></tr>';
}
// Form fields and saved limits are USD. All recorded costs are integer nanodollars.
const exceeds=(value,limit)=>validLimit(limit)&&Number.isFinite(value)&&value>=Math.round(limit*1e9);
let dailyGroups,sessionGroups;
function drawDays(){
 const entries=[...dailyGroups.entries()].sort(([a],[b])=>b.localeCompare(a));
 const peak=key=>entries.reduce((m,[,g])=>Number.isFinite(g[key])?Math.max(m,g[key]):m,1);
 const maxTokens=peak('tokens'),maxCost=peak('cost');
 const meter=(n,max,kind)=>Number.isFinite(n)?'<span aria-hidden="true" class="meter '+kind+'"><i style="width:'+100*n/max+'%"></i></span>':'';
 const offset=trendPage*10;
 el('dayRows').innerHTML=entries.slice(offset,offset+10).map(([date,g])=>{
  const hit=exceeds(g.cost,preferences.day);
  const day='<button class="task-link" data-date="'+date+'">'+date+'</button><small>'+quantity(g.count,'call')+'</small>';
  return '<tr'+(hit?' class="warning"':'')+'><th scope="row">'+day+'</th>'+
   trendCell('Tokens',exact(g.tokens)+meter(g.tokens,maxTokens,''))+
   trendCell('Est. cost',usd(g.cost)+partialMark(g.spend.missing,g.cost)+meter(g.cost,maxCost,'cost')+(hit?'<small>Daily limit</small>':''))+
   trendCell('Tokens / task',rounded(g.perTask))+'</tr>';
 }).join('')||'<tr><td colspan="4">No recorded calls.</td></tr>';
 el('dayRange').textContent=entries.length?(offset+1)+'–'+Math.min(offset+10,entries.length)+' of '+quantity(entries.length,'active day'):'';
 el('olderDays').disabled=offset+10>=entries.length;
 el('newerDays').disabled=offset===0;
}
function drawSessions(){
 const entries=[...sessionGroups.entries()];
 const priced=entries.filter(([,g])=>!g.spend.missing).map(([,g])=>g.cost).sort((a,b)=>a-b);
 const mid=Math.floor(priced.length/2);
 const median=priced.length%2?priced[mid]:(priced[mid]+priced[mid-1])/2;
 const eligible=priced.length>=3&&median>0;
 const unusual=g=>eligible&&!g.spend.missing&&g.cost>2*median;
 const rank=g=>usageMode()?g.tokens:Number.isFinite(g.cost)?g.cost:-1;
 entries.sort((a,b)=>rank(b[1])-rank(a[1]));
 el('sessionsTitle').textContent=usageMode()?'Highest usage sessions':'Most expensive sessions';
 el('sessionNote').innerHTML=(eligible?'High cost means over twice the median of '+usd(median)+' across '+quantity(priced.length,'priced session')+'.':
  'High-cost flags need three priced sessions and a positive median.')+' Session totals cover the selected calls only.';
 el('sessionRows').innerHTML=entries.slice(0,sessionCount).map(([id,g])=>{
  const hit=exceeds(g.cost,preferences.session);
  return '<tr'+(hit||unusual(g)?' class="warning"':'')+'><th scope="row"><button class="task-link" data-session="'+escapeText(id)+'">'+escapeText(id)+'</button>'+
   '<small>'+quantity(g.count,'call')+'</small></th>'+trendCell('Tokens',exact(g.tokens))+
   trendCell('Est. cost',usd(g.cost)+partialMark(g.spend.missing,g.cost)+(hit?'<small>Session limit</small>':'')+(unusual(g)?'<small>High cost</small>':''))+'</tr>';
 }).join('')||'<tr><td colspan="3">No recorded sessions.</td></tr>';
 el('moreSessions').hidden=entries.length<=sessionCount;
}
function limitNotices(days,sessions,onlyActive=false){
 const notices=[];
 for(const [name,groups] of [['day',days],['session',sessions]]){
  const limit=preferences[name];
  if(!validLimit(limit))continue;
  const values=[...groups.values()];
  const hits=values.filter(g=>exceeds(g.cost,limit)).length;
  const missing=values.filter(g=>g.spend.missing&&!exceeds(g.cost,limit)).length;
  if(onlyActive&&!hits&&!missing)continue;
  notices.push(quantity(hits,name)+' at or above '+usd(limit*1e9)+(missing?' · '+missing+' uncertain due to missing rates':''));
 }
 return notices;
}
function overviewAlerts(){
 const button=el('overviewAlert');
 button.hidden=true;
 if(!validLimit(preferences.day)&&!validLimit(preferences.session))return;
 const {current}=comparisonWindow();
 const notices=limitNotices(groupCalls(current,e=>e.ts.slice(0,10)),groupCalls(current,e=>e.session),true);
 if(!notices.length)return;
 button.hidden=false;
 button.innerHTML='Review alerts · '+notices.join(' · ')+' →';
}
function drawAlerts(){
 const notices=limitNotices(dailyGroups,sessionGroups);
 el('limitAlert').hidden=!notices.length;
 el('limitAlert').innerHTML=notices.join(' · ');
}
function observedEnd(){
 // The monthly picker supplies a calendar month end, even mid-month.
 // Do not count future dates as observed days or make the end control invalid.
 return selectedEnd>scanDay&&selectedStart<=scanDay&&last<=scanDay?scanDay:selectedEnd;
}
function activityMonth(month){
 // Bound the label by the selected period, including days with no activity.
 const [firstDay,lastDay]=monthWindow(month);
 const start=selectedStart>firstDay?selectedStart:firstDay;
 const through=observedEnd(),end=through<lastDay?through:lastDay;
 if(start===firstDay&&end===lastDay)return longMonth(month);
 const name=new Date(midnight(firstDay)).toLocaleString('en',{month:'short',timeZone:'UTC'});
 const days=Number(start.slice(-2))+(start===end?'':'–'+Number(end.slice(-2)));
 return name+' '+days+', '+month.slice(0,4);
}
function comparisonWindow(){
 const through=observedEnd();
 const start=midnight(selectedStart),until=midnight(through)+86400000;
 const valid=until>start,span=valid?until-start:0;
 const end=through===scanDay&&Number.isFinite(scanTime)?scanTime:until;
 const previousStart=valid?shiftDay(selectedStart,-span/86400000):'';
 const previousLast=valid?shiftDay(selectedStart,-1):'';
 const cutoff=end<until?' · Both final days through '+new Date(end).toISOString().slice(11,16)+' UTC':'';
 const dates=valid?selectedStart+' to '+through+' vs '+previousStart+' to '+previousLast+' UTC'+cutoff:'Choose a valid date range.';
 const current=[],previous=[];
 if(valid)for(const e of allCalls){
  const time=Date.parse(e.ts);
  if(time>=start&&time<end)current.push(e);
  else if(time>=start-span&&time<end-span)previous.push(e);
 }
 const covered=reporting.known&&scanTime>=end&&(!reporting.since||Date.parse(reporting.since)<=start-span)&&
  (!reporting.until||Date.parse(reporting.until)>=end);
 return {dates,through,days:Math.max(1,span/86400000),current,previous,covered,previousStart,previousLast};
}
function overviewChange(month){
 const period=el('period').value;
 if(period!=='custom'&&!quickPeriods[period]){
  const review=monthlyReviews[month];
  if(!usageMode()||!review)return spendDriver(month);
  return longMonth(month)+' · '+monthlyExplanation(review.current,review.previous);
 }
 const {current,previous,covered,previousStart,previousLast}=comparisonWindow();
 if(!covered||!previous.length||!current.length)return 'Change unavailable. A comparison needs recorded calls and coverage in both periods.';
 const metric=taskMode()?'perTask':usageMode()?'tokens':'cost';
 const label=taskMode()?'Tokens per active task':usageMode()?'Token use':'Estimated cost';
 const now=usageGroup(current),prior=usageGroup(previous);
 const change=delta(now[metric],prior[metric],metric!=='cost'||!(now.spend.missing||prior.spend.missing));
 return label+' · '+(change||'Change unavailable')+' vs '+previousStart+' through '+previousLast+' UTC.';
}
function renderTrends(){
 const {dates,through,days,current,previous,covered}=comparisonWindow();
 trendLength=days;
 el('trendEnd').value=through;
 el('trendDates').textContent='Comparison · '+dates;
 const now=usageGroup(current),prior=usageGroup(previous);
 const notes=[];
 if(!now.count||!prior.count)notes.push(!now.count?'No calls recorded in this period.':'No calls recorded in the previous period. Choose a shorter period to compare activity.');
 if(!covered)notes.push('Partial or unknown scan coverage.');
 if(now.spend.missing||prior.spend.missing)notes.push('Missing rates prevent a cost comparison. Alerts use known costs only.');
 el('coverageNote').textContent=notes.join(' ');
 el('trendTasks').disabled=!now.count;
 trendMetrics(now,prior,covered&&!!now.count&&!!prior.count);
 const byMonth=groupCalls(current,e=>e.ts.slice(0,7));
 const visible=[...byMonth].sort(([a],[b])=>b.localeCompare(a)).slice(0,3);
 el('recentMonths').hidden=visible.length<2;
 el('monthLinks').innerHTML=visible.map(([month,g])=>
  '<button class="month-link" data-review="'+month+'">'+activityMonth(month)+'<strong>'+
  (usageMode()?compact(g.tokens)+' tokens':usd(g.cost)+partialMark(g.spend.missing,g.cost))+' →</strong></button>').join('');
 projectComparison(current,previous,covered);
 dailyGroups=groupCalls(current,e=>e.ts.slice(0,10));
 sessionGroups=groupCalls(current,e=>e.session);
 trendPage=0;sessionCount=8;
 drawDays();drawSessions();drawAlerts();
}
function trendPeriod(length){
 const end=el('trendEnd').value;
 if(!end||!el('trendEnd').reportValidity())return;
 el('start').value=shiftDay(end,1-length);
 el('end').value=end;
 syncDetailsPeriod();
 redraw();renderTrends();
}
function exploreTrend(session='',date=''){
 clearFilterFields();
 el('start').value=date||selectedStart;
 el('end').value=date||selectedEnd;
 el('taskSession').value=session;
 el('dateFilters').open=!!session;
 syncDetailsPeriod();
 redraw();showPane('tasks');
 el('explorerHeading').focus();
}
el('trendEnd').onchange=()=>trendPeriod(trendLength);
el('trends').onclick=e=>{
 const button=e.target.closest('button');
 if(!button)return;
 const {span,project,session,date,review}=button.dataset;
 if(review){
  showPane('monthly');
  el('reviewMonth').value=review;
  renderMonth();
  el('narrativeCard').focus();
 }
 if(span)trendPeriod(Number(span));
 if(project){
  const group=[...projectClusters.values()].find(g=>g.label===project);
  const members=selectedMembers(group);
  changeProjects(selectedProjects.size===members.length?[]:members);
  projectPicker.focus();
 }
 if(session||date)exploreTrend(session,date);
};
el('trendTasks').onclick=()=>exploreTrend();
el('olderDays').onclick=()=>{trendPage++;drawDays()};
el('newerDays').onclick=()=>{trendPage--;drawDays()};
el('moreSessions').onclick=()=>{sessionCount+=8;drawSessions()};
el('limitForm').onsubmit=e=>{
 e.preventDefault();
 for(const name of ['day','session']){
  const value=el(name+'Limit').valueAsNumber;
  preferences[name]=validLimit(value)?value:null;
 }
 el('limitStatus').textContent=savePreferences()?'Saved in this browser.':'Storage unavailable. Limits apply only in this tab.';
};
el('resetLimits').onclick=()=>{
 el('dayLimit').value=el('sessionLimit').value='';
 el('limitForm').requestSubmit();
};

// Local explanation for both fresh and archived reports. No prompt or remote request.
function monthlyExplanation(current,previous){
 const t=current.totals,b=previous.totals;
 if(!t.calls)return 'No calls were recorded for this period. Choose another month to review activity.';
 const volume=row=>row.input+row.cache_write_5m+row.cache_write_1h+row.cache_read+row.output;
 const priced=!usageMode()&&!t.unpriced&&!b.unpriced&&Number.isFinite(t.cost);
 const format=v=>priced?(v>0&&v<.01?'under $0.01':new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(v)):exact(v)+' tokens';
 const measure=row=>priced?row.cost:volume(row);
 const now=measure(t),past=measure(b);
 const message=[quantity(t.calls,'call')+' across '+quantity(t.tasks,'active task')+' used '+exact(volume(t))+' tokens'+
  (priced?' at an estimated '+format(now):'')+'.'];
 if(current.coverage==='observed'&&previous.coverage==='observed'&&Number.isFinite(past)){
  const difference=now-past,metric=priced?'Estimated cost':'Token use';
  message.push(metric+(difference?' was '+format(Math.abs(difference))+(difference>0?' higher':' lower'):' was unchanged')+
   ' compared with '+longMonth(previous.start.slice(0,7))+'.');
  const kinds=new Set([...Object.keys(current.types),...Object.keys(previous.types)]);
  const changes=[...kinds].map(key=>[key,(current.types[key]?measure(current.types[key]):0)-
   (previous.types[key]?measure(previous.types[key]):0)]).sort((x,y)=>Math.abs(y[1])-Math.abs(x[1]));
  const [kind,change]=changes[0]||[];
  if(change)message.push(title(kind)+' changed most, '+(change>0?'up ':'down ')+format(Math.abs(change))+'.');
 }else{
  const top=Object.entries(current.types).sort(([,a],[,b])=>measure(b)-measure(a))[0];
  if(top)message.push(title(top[0])+' accounted for the most '+(priced?'estimated spend':'tokens')+'.');
  message.push('The available data does not support a comparison with the prior month.');
 }
 if(t.unpriced)message.push('Some calls have no price.');
 const written=t.cache_write_5m+t.cache_write_1h;
 if(written&&written>volume(t)/2)message.push('Over half of all tokens were cache writes. Check large writes in Efficiency.');
 else if(t.flagged)message.push('The scan flagged '+quantity(t.flagged,'task')+' with main calls in this period.');
 return message.join(' ');
}

// Dates select the baseline. Price the whole attempt independently of the
// reported answers, then apply the stricter success test to verified plans.
function renderOutcomes(){
 const groups=new Map(),excluded=new Map(),counts=linkCounts();
 let observations=0,unmatched=0,accepted=0,cheaper=0,priced=0,verified=0,successes=0,unknown=0;
 for(const record of journal.values()){
  const o=record.outcome;
  if(!o)continue;
  const before=reviewTasks.get(record.key),after=reviewTasks.get(o.later);
  if(!before||!after){if(!selectedProjects.size)unmatched++;continue}
  if(!taskCalls(before.n).length)continue;
  const month=after.requested.slice(0,7);
  if(!groups.has(month))groups.set(month,[]);
  const trial=assessTrial(before,after,o.plan),{a,b,exclusion}=trial;
  const lower=trial.priced&&b.cost<a.cost;
  if(trial.priced)priced++;
  if(lower)cheaper++;
  if(o.accepted==='Yes')accepted++;
  observations++;
  if(exclusion)excluded.set(exclusion,(excluded.get(exclusion)||0)+1);
  else{
   verified++;
   if(o.accepted==='Unsure'||o.escalation==='Unknown')unknown++;
   if(lower&&o.accepted==='Yes'&&!o.retries&&!o.corrections&&!o.followups.length&&o.escalation==='No')successes++;
  }
  groups.get(month).push({before,after,o,trial});
 }
 const hasReviews=observations||[...journal.keys()].some(key=>{
  const task=reviewTasks.get(key);
  return task&&taskCalls(task.n).length;
 });
 const action=el('manageTrials');
 action.dataset.next=hasReviews?'reviews':[...byNumber.values()].some(({task,prices})=>inReviewQueue(task,prices,'opportunities'))?'queue':'tasks';
 action.textContent=hasReviews?'Open my reviews →':'Review a task →';
 el('outcomeMetrics').hidden=!observations;
 el('outcomeMetrics').innerHTML=observations?metricCards([
  ['Acceptable, cheaper and no follow-up',verified?successes+' / '+verified:'—',
   verified?'Verified trials · '+unknown+' with unknown answers':'No verified trials'],
  ['Marked acceptable',observations?accepted+' / '+observations:'—','Your answers across all pairs'],
  ['Lower estimated cost',priced?cheaper+' / '+priced:'—','Whole, priced pairs · excludes follow-up costs']
 ]):'';
 el('outcomeScope').textContent=(observations?quantity(observations,'recorded pair')+
  '. Success requires a lower estimate, explicit acceptance, no retries, corrections or linked follow-ups and no escalation. '+
  'Each pair counts separately, including shared links. These comparisons cannot establish what caused a difference.':
  'No linked pairs in these dates. '+(hasReviews?'In My reviews, use Record outcome to link a comparable later task.':
   'Save a trial plan on a task, then link a later attempt to compare cost and quality.'))+
  (unmatched?' '+quantity(unmatched,'pair')+' outside this scan.':'');
 el('outcomeExclusions').textContent=excluded.size?'Excluded from verified trials · '+
  [...excluded].map(([reason,n])=>reason+' ('+n+')').join(' · '):'';
 const sorted=[...groups].sort(([a],[b])=>b.localeCompare(a));
 el('outcomeGroups').innerHTML=sorted.map(([month,rows],index)=>{
  const usable=rows.filter(({o})=>o.accepted==='Yes').length;
  const content=rows.map(({before,after,o,trial})=>
   '<article><button class="task-link" data-pair="'+before.n+'">'+escapeText(displayTask(before))+' → '+escapeText(displayTask(after))+'</button>'+
   '<p>'+escapeText(o.plan?'Trial plan · '+modelPlan(o.plan):'No saved plan')+'</p>'+
   pairDetails(before,after,o.plan,true,trial,linkedSummary(o.later,o.followups,counts))+
   '<p>Quality · '+o.quality+' · Acceptable · '+o.accepted+' · '+quantity(o.retries,'retry','retries')+' · '+
   quantity(o.corrections,'correction')+' · Escalated · '+o.escalation+'</p></article>').join('');
  return '<details class="outcome-month"'+(!index?' open':'')+'><summary>'+longMonth(month)+' · '+quantity(rows.length,'pair')+
   ' · '+usable+' marked acceptable</summary>'+content+'</details>';
 }).join('');
}
el('outcomeGroups').onclick=e=>{
 const button=e.target.closest('[data-pair]');
 if(button)inspect(Number(button.dataset.pair),'outcomePanel');
};
