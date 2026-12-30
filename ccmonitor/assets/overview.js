el('showAllDates').onclick=()=>{
 applyPeriod('all');
 redraw();
 el('period').focus();
};
function showEmptyOverview(){
 const dates=allCalls.map(e=>e.ts.slice(0,10)).sort();
 el('emptyTitle').textContent=dates.length?'No calls in this period':'No calls recorded';
 el('emptyHint').textContent=dates.length?
  'Recorded activity runs from '+dates[0]+' through '+dates.at(-1)+' UTC.':
  selectedProjects.size?'Try another project or show all projects.':'This report has no recorded model calls.';
 el('showAllDates').hidden=!dates.length;
}
function showPendingSavings(caption,pending,reviewed,partial){
 // Sum the queue's unrounded task ranges. Subtracting reviewed estimates
 // from the headline would also count increases and filtered-out tasks.
 const spend=pending.reduce((sum,{prices})=>sum.merge(prices),new Spend());
 const status=pending.length?potential(spend).replaceAll('&lt;','<')+' in pending savings':'No pending savings';
 const link=document.createElement('button');
 link.id='overviewReviews';
 link.textContent=quantity(reviewed,'reviewed task');
 link.setAttribute('aria-label',link.textContent+'. Open My reviews.');
 link.onclick=()=>{
  el('reviewFilter').value='';
  openFromOverview(link,'reviews');
 };
 caption.prepend(status+(partial?' on matched calls':'')+' · ',link,document.createElement('br'));
}

// Only the original, unfiltered scope may use the saved model response.
// Task links, ranking and money always come from the current local selection.
function expandBrief(open){
 el('toggleBrief').setAttribute('aria-expanded',String(open));
 el('briefBody').hidden=!open;
}
expandBrief(Boolean(inspection.overviewSummary));
el('toggleBrief').onclick=()=>expandBrief(el('briefBody').hidden);

function briefChange(now,prior,plural=true){
 if(now===prior)return plural?'were unchanged':'was unchanged';
 const pct=Math.abs(100*(now-prior)/prior);
 return (now>prior?'rose ':'fell ')+(pct<1?'<1':Math.round(pct))+'%';
}
function briefMonthMetrics(period){
 const volume=t=>t.input+t.output+t.cache_read+t.cache_write_5m+t.cache_write_1h;
 const tokens=volume(period.totals),unknown=period.types.unattributed;
 return {tokens,cost:period.totals.unpriced?NaN:period.totals.cost,
  perTask:average(tokens-(unknown?volume(unknown):0),period.totals.tasks)};
}
// Always bind the sign, denominator and dates to the current report, even for
// a saved AI summary. A generated sentence cannot track a reporting mode change.
function briefTrend(month){
 const unavailable='No comparable earlier period in this scan.';
 const clipped='The scan covers only part of this comparison.';
 let now,prior,dates;
 const period=el('period').value;
 if(quickPeriods[period]||period==='custom'){
  const span=comparisonWindow();
  if(!span.covered)return span.dates+' · '+clipped;
  if(!span.previous.length||!span.current.length)return span.dates+' · '+unavailable;
  now=usageGroup(span.current);
  prior=usageGroup(span.previous);
  dates=span.dates;
 }else{
  const review=monthlyReviews[month];
  if(!review)return unavailable;
  const {current,previous,as_of}=review;
  const crossYear=current.start.slice(0,4)!==previous.start.slice(0,4);
  const label=p=>new Date(midnight(p.start)).toLocaleString('en',{month:'short',timeZone:'UTC'})+
   (as_of?' 1–'+Number(p.end.slice(-2)):'')+(crossYear?' '+p.start.slice(0,4):'');
  dates=label(current)+' vs '+label(previous)+
   (!crossYear&&period==='all'?' '+month.slice(0,4):'')+(as_of?' (scan day incomplete)':'');
  if(current.coverage==='partial'||previous.coverage==='partial')return dates+' · '+clipped;
  if(current.coverage!=='observed'||previous.coverage!=='observed')return dates+' · '+unavailable;
  now=briefMonthMetrics(current);
  prior=briefMonthMetrics(previous);
 }
 const prefix=dates+' · ';
 const averageKnown=prior.perTask>0&&Number.isFinite(now.perTask);
 if(taskMode()){
  if(!averageKnown)return prefix+'No comparable tokens per active task.';
  return prefix+'Tokens per active task '+briefChange(now.perTask,prior.perTask)+
   ', from '+compact(prior.perTask)+' to '+compact(now.perTask)+'.';
 }
 const tokens=prior.tokens>0?'Total tokens '+briefChange(now.tokens,prior.tokens)+'.':'No prior token usage to compare.';
 if(subscriptionMode())return prefix+tokens+
  (averageKnown?' Tokens per active task '+briefChange(now.perTask,prior.perTask)+'.':'');
 if(!Number.isFinite(now.cost)||!Number.isFinite(prior.cost)||now.spend?.missing||prior.spend?.missing){
  return prefix+'Incomplete pricing. '+tokens;
 }
 if(!prior.cost)return prefix+'No prior cost to compare. '+tokens;
 return prefix+'Estimated cost '+briefChange(now.cost,prior.cost,false)+'. '+tokens;
}
function briefShare(amount,base,detailed=false){
 const share=100*amount/base;
 const pct=share<0.1?'<0.1':share<100&&share>99.9?'>99.9':
  detailed||share<10||share>99?Number(share.toFixed(1)):Math.round(share);
 return pct+'%';
}
// The preview ranks savings in Subscription. Search all active groups, before
// it is limited to three, and never name a winner on incomplete attribution.
function briefProject(projects,byCost,usage,money){
 const base=byCost?money.cost:total(usage);
 if(projects.length<2||!base)return null;
 let best,highest=0,assigned=0,tied=false;
 for(const {group,events,rank} of projects){
  if(events.some(e=>!projectViews.get(e.project)?.id))return null;
  assigned+=events.length;
  const value=byCost?rank.cost:rank.tokens??events.reduce((n,e)=>n+e.context+e.output,0);
  if(value>highest){highest=value;best=group;tied=false}
  else if(value===highest)tied=true;
 }
 if(!best||tied||assigned!==usage[0])return null;
 const link=document.createElement('button');
 link.type='button';
 link.className='brief-project';
 link.innerHTML=projectName(best.label);
 link.onclick=()=>focusProject(selectedMembers(best));
 const fragment=document.createDocumentFragment();
 fragment.append(link,' led with '+briefShare(highest,base,true)+' of '+(byCost?'estimated cost':'tokens')+'. ');
 return fragment;
}
function briefTask(task,label=displayTask(task)){
 const button=document.createElement('button');
 button.type='button';
 button.className='task-link';
 button.dataset.task=task.n;
 button.textContent=label;
 button.onclick=()=>inspect(task.n);
 return button;
}
// Model text is inert. Only known category references become local filters.
function briefFocus(description,lines,byCost){
 const parts=lines.usage.split(/\[([a-z_]+)\]/);
 parts.forEach((part,i)=>{
  if(i%2===0){description.append(part);return}
  const label=(i===1&&!parts[0]?title(part):part)+' ('+lines.shares[part]+'%)';
  if(!reviewSettings.classes.includes(part)){
   description.append(label);
   return;
  }
  const link=document.createElement('button');
  link.type='button';
  link.className='brief-type';
  link.id='briefType-'+part;
  link.textContent=label;
  link.title='View '+part+' tasks by '+(byCost?'estimated cost':'total tokens');
  link.onclick=()=>{
   el('cls').value=part;
   el('taskOrder').value=byCost?'cost':'tokens';
   openFromOverview(link,'tasks');
  };
  description.append(link);
 });
 description.append(' ');
}
function briefRecommendation(pending,money){
 const action=el('briefAction');
 action.replaceChildren();
 action.classList.toggle('brief-linked',pending.length>0);
 if(!pending.length){
  action.append(money.partial?'Check missing rates before comparing savings.':
   'No pending savings match your review settings.');
  return;
 }
 // Same filtering and tie-breaks as Recommendations → Pending savings.
 const {task,prices}=pending.reduce((a,b)=>compareQueue(a,b,'saveDesc')<=0?a:b);
 const events=taskCalls(task.n);
 const projects=taskProjectLabels(events);
 const summary=document.createElement('span');
 const details=briefTask(task);
 details.id='briefDetails';
 details.title='See the recorded settings, estimated savings and why this task was flagged';
 details.setAttribute('aria-label',displayTask(task)+'. '+details.title);
 summary.append(details);
 if(projects.length){
  const source=document.createElement('span'),project=document.createElement('bdi');
  source.className='brief-source';
  project.textContent=projects[0];
  source.append('in ',project);
  if(projects.length>1)source.append(' +'+(projects.length-1)+' more');
  summary.append(' ',source);
 }
 summary.append(document.createElement('br'));
 const trial=task.trials.length===1?task.trials[0]:null;
 const models=modelEfforts(events.filter(e=>!e.worker));
 const concrete=trial&&models.length===1&&models[0][0]===task.m&&models[0][1].size===1;
 if(concrete){
  const effort=[...models[0][1]][0];
  const known=effort&&effort!=='unset';
  const model=modelName(task.m);
  if(task.suggested===task.m){
   summary.append('For this task only, keep '+model+' and try '+trial[2]+' effort'+(known?' in place of '+effort:'')+'.');
  }else{
   summary.append('For this task only, try switching from '+model+(known?' ('+effort+')':'')+' to '+trial[1]+' ('+trial[2]+').');
  }
 }else{
  summary.append(trial?'Compare the model settings used on this task.':'Check this task’s size before choosing a model and effort.');
 }
 const amount=document.createElement('span');
 amount.className='saving';
 amount.textContent=potential(prices).replaceAll('&lt;','<');
 // A single comparison would misrepresent a range or a partly priced trial.
 const compare=concrete&&!prices.partial&&reviewSettings.models.some(m=>m.id===task.suggested);
 const link=briefTask(task,compare?'Compare · ':'View estimate · ');
 link.id='briefEstimate';
 link.append(amount,(prices.partial?' partial':' est.')+(usageMode()?' API':'')+' savings →');
 link.setAttribute('aria-label',link.textContent+' for '+displayTask(task));
 if(compare)link.onclick=()=>inspect(task.n,'comparePanel');
 action.append(summary,link);
}
function renderBrief(usage,money,items,pending,projects,latest){
 const saved=inspection.overviewSummary;
 const match=saved&&!selectedProjects.size&&saved.period===el('period').value;
 const lines=match&&saved.lines;
 const name=lines?'AI summary':'Local summary';
 el('briefName').textContent=name;
 const note=lines?(saved.provider==='bedrock'?'Amazon Bedrock':'Claude CLI')+' ('+saved.model+
  ') described the usage mix. All figures are local. The recommendation is the top pending saving '+
  'in Recommendations. Select the task to see why it was flagged. No settings are changed.':
  saved&&!match?'The saved AI summary covers a different selection. These figures are calculated locally.':
  'Calculated offline for this selection. To generate AI commentary, open Settings → Optional AI summary.';
 el('briefHelp').innerHTML=tipButton(name,note);
 if(match&&saved.unavailable)el('briefName').textContent='Local summary · AI unavailable';
 el('briefTrend').textContent=briefTrend(latest);

 const byCost=!usageMode()&&!money.missing&&money.cost>0;
 const measure=item=>byCost?item.prices.cost:total(item.sum);
 const driver=items.filter(item=>!item.task.unattributed&&measure(item)>0)
  .reduce((best,item)=>!best||measure(item)>measure(best)?item:best,null);
 const usageLine=el('briefUsage'),project=briefProject(projects,byCost,usage,money);
 const description=document.createElement('span');
 if(project)description.append(project);
 if(lines)briefFocus(description,lines,byCost);
 usageLine.replaceChildren(description);
 usageLine.classList.toggle('brief-linked',Boolean((lines||project)&&driver));
 if(driver){
  const pct=briefShare(measure(driver),byCost?money.cost:total(usage));
  if(lines||project)usageLine.append(briefTask(driver.task,
   (byCost?'Highest cost':'Most tokens')+' · Task '+driver.task.n+' · '+pct+' →'));
  else usageLine.append(briefTask(driver.task),' accounted for '+pct+' of '+(byCost?'estimated cost':'tokens')+'.');
 }else if(!lines&&!project)usageLine.append('No individual task to highlight.');

 briefRecommendation(pending,money);
}
function renderOverview(usage,money,count,latest){
 el('emptyOverview').hidden=Boolean(usage[0]);
 el('overviewResults').hidden=!usage[0];
 if(!usage[0]){showEmptyOverview();return}
 // Keep the historical estimate independent of the user's queue preferences.
 // Count queue candidates once per task, including tasks that span months.
 const mode=el('reportMode').value,tokenView=usageMode(),subscription=subscriptionMode();
 const items=[...byNumber.values()];
 const pending=items.filter(({task,prices})=>inReviewQueue(task,prices,'opportunities'));
 const changed=items.filter(({prices})=>prices.low||prices.high).length;
 const countText=quantity(count,'task')+' · '+quantity(usage[0],'call');
 const review=el('reviewPending');
 const costLabel=mode==='bedrock'?'Estimated cost':'Estimated API cost';
 const cost=[costLabel+(money.missing&&Number.isFinite(money.cost)?' · Partial':''),usd(money.cost),countText];
 const cards=summaryCards(usage,count,[cost]);
 const label=savingsLabel(money);
 const savings=[tokenView?label.replace('Potential ','Potential API '):label,potential(money),savingsNote(money,true)];
 const leader=tokenView?usageOpportunities():null;
 const topTask=el('topUsageTask');
 topTask.hidden=!subscription||!leader;
 if(!topTask.hidden){
  topTask.dataset.task=leader.task.n;
  topTask.textContent='Most tokens · '+displayTask(leader.task)+' · '+compact(total(leader.sum))+' →';
 }
 const primary=subscription?['Total tokens',compact(total(usage)),countText]:cards[0];
 const metrics=taskMode()?cards.slice(0,2):[primary,savings];
 const basis=el('estimateBasis'),comparison=el('comparisonBasis');
 const calls=allCalls.filter(e=>inPeriod(e.ts));
 const projects=oneProject()?[]:rankedProjects(calls);
 renderBrief(usage,money,items,pending,projects,latest);
 review.dataset.next='tasks';
 review.textContent='Explore tasks →';
 const pendingLabel='Review '+quantity(pending.length,'task')+' →';
 const reviewed=items.filter(({task,prices})=>{
  const record=journal.get(task.reviewKey);
  return (prices.low||prices.high)&&(record?.decision||record?.outcome);
 }).length;
 const effortNote=money.effortSaving?(reviewed?'Total includes ':'Includes ')+usd(money.effortSaving).replace('&lt;','<')+' from lower effort':'';
 const apiNote='API prices can’t predict your subscription bill or quota.';
 el('apiComparison').hidden=!taskMode();
 let tip=explanations.savings;
 if(taskMode()){
  basis.textContent='Averages exclude calls without a task.';
  el('apiSavings').innerHTML=savings[0]+' · '+savings[1];
  comparison.textContent=(effortNote?effortNote+', estimated from earlier sessions. ':'')+apiNote;
  el('comparisonPricing').innerHTML=pricingWarning(money);
  el('reviewComparison').hidden=!pending.length;
  el('reviewComparison').textContent=pendingLabel;
 }else{
  comparison.textContent='';
  if(Number.isFinite(money.low)&&changed){
   const trial=amountRange(money.base-money.high,money.base-money.low,usd);
   const totalLabel=money.partial?'matched cost':subscription?'estimated API cost':'the total';
   tip=('Using the suggested '+(effortNote?'settings':'models')+' for '+quantity(changed,'task')+' would change '+totalLabel+
    ' from '+usd(money.base)+' to '+trial+'. '+(effortNote?'Only supported reductions in output per call count. Actual usage can vary.':
     money.low===money.high?'Subagent costs stay fixed.':'The range reflects possible task sizes.')).replaceAll('&lt;','<');
  }
  basis.textContent=subscription?apiNote:effortNote?'Based on earlier sessions. Actual usage and quality may vary.':
   'Assumes the same token and cache usage at the suggested rates.';
  if(mode==='api')tip+=' '+apiNote;
  if(changed!==pending.length)tip+=' The queue shows unreviewed savings that meet your confidence filter.';
  if(effortNote){
   const link=document.createElement('button');
   link.id='reviewEffort';
   link.textContent=effortNote;
   link.setAttribute('aria-label',effortNote+'. Review tasks with estimates from earlier sessions.');
   link.onclick=()=>openFromOverview(link,'queue');
   basis.prepend(link);
  }
  if(pending.length){
   review.dataset.next='queue';
   review.textContent=pendingLabel;
  }
 }
 if(reviewed)showPendingSavings(taskMode()?comparison:basis,pending,reviewed,money.partial);
 el('metrics').classList.toggle('increase',money.low<0&&!taskMode());
 el('metrics').innerHTML=metrics.map(card=>{
  const [label,value,note]=card;
  const help=card===savings?tipButton(label,tip):helpIcon(label,tokenView?label:'cost');
  const wide=value.length>9?' wide-value':'';
  const positive=card===savings&&money.low>0?' class="saving"':'';
  return '<article class="headline'+wide+'"><h2>'+label+help+'</h2><strong'+positive+'>'+value+'</strong><small>'+note+'</small></article>';
 }).join('');
 el('activityTitle').textContent=tokenView?'Monthly trends and highest usage':'Monthly trends and pending trials';
 el('showBreakdown').textContent=tokenView?'Token breakdown':'Cost breakdown';
 const extra=mode==='bedrock'?cards.slice(1):tokenView?[cards[2]]:[];
 el('overviewCosts').innerHTML=(extra.length?'<div class="mode-detail">'+metricCards(extra)+'</div>':'')+
  (calls.length?costBreakdown(calls,taskMode()):'');
 el('tokenTotal').textContent=exact(total(usage))+' incl. cache reads';
 renderPreview(projects,items);
}
el('showBreakdown').onclick=()=>{
 const panel=el('usagePanel');
 panel.hidden=!panel.hidden;
 el('showBreakdown').setAttribute('aria-expanded',String(!panel.hidden));
};

// Subscription needs every estimate before choosing the top three. For other
// modes we can still defer pricing until we know which projects to display.
function rankedProjects(calls,catalogTasks=null){
 const groups=groupCalls(calls,e=>clusterFor.get(e.project),events=>events);
 // Older history entries can lack a project. Keep their usage in the report
 // without turning an unknown group into a selectable project.
 groups.delete(undefined);
 const rows=[...groups].map(([group,events])=>{
  const usage=catalogTasks?projectUsage(events,group.members,catalogTasks):
   subscriptionMode()?projectUsage(events):null;
  const rank=usage??(taskMode()?{tokens:events.reduce((sum,e)=>sum+e.context+e.output,0)}:eventSpend(events));
  return {group,events,usage,rank};
 });
 return rows.sort((a,b)=>compareProjectUsage(a.rank,b.rank)||labelOrder(a.group.label,b.group.label));
}
function renderProjectRows(panel,firstColumn,body){
 panel.classList.toggle('subscription-projects',subscriptionMode());
 const columns=subscriptionMode()?'<span>Tokens</span><span class="project-calls">Calls</span><span class="project-estimate">Potential API savings</span>':
  taskMode()?'<span>Tokens</span><span>Calls</span>':'<span>Est. cost</span><span>Potential savings</span>';
 panel.innerHTML='<div class="project-line project-columns">'+firstColumn+columns+'</div>'+body;
}
function projectValues(group){
 let cells;
 if(usageMode()){
  const calls=group?exact(group.count)+'<small>'+(group.count===1?' call':' calls')+'</small>':'—';
  cells='<span class="project-tokens">'+(group?compact(group.tokens):'—')+'</span><span class="project-calls">'+calls+'</span>';
 }else{
  cells='<span>'+(group?usd(group.cost)+partialMark(group.spend.missing,group.cost):'—')+'</span>';
 }
 if(!taskMode())cells+='<span class="project-saving'+(group?.savingsLow>0?' saving':'')+'">'+(group?.savings??'—')+'</span>';
 return cells;
}
function focusProject(members){
 setProjects(members);
 showOverview(false);
 projectPicker.focus();
}
function renderTaskPreview(panel,items){
 const rows=items.filter(({task})=>!task.unattributed).sort(compareTaskSavings);
 el('viewProjectTasks').textContent=rows.length>3?'View all '+quantity(rows.length,'task')+' →':'All tasks →';
 const tokens=usageMode();
 panel.classList.remove('subscription-projects');
 panel.innerHTML='<div class="project-line project-columns"><h2>Tasks'+helpIcon('task savings','taskSavings')+'</h2>'+
  '<span class="task-models">'+modelHeading+'</span>'+
  '<span class="task-usage">'+(tokens?'Tokens':'Est. cost')+'</span><span class="project-estimate">'+taskSavingsLabel()+'</span></div>'+
  rows.slice(0,3).map(({task,sum,prices})=>{
   const name=escapeText(displayTask(task));
   const label=task.request?'<span>'+escapeText(task.request.slice(0,135))+'</span><small>'+name+'</small>':name;
   const badge=reviewBadge(task);
   const measure=tokens?compact(total(sum)):usd(prices.cost)+partialMark(prices.missing,prices.cost);
   return '<button class="project-line" data-task="'+task.n+'"><span class="task-name">'+label+(badge?'<small>'+badge+'</small>':'')+'</span>'+
    '<span class="task-models">'+taskModels(task,taskCalls(task.n))+'</span>'+
    '<span class="task-usage">'+measure+'<small>'+(tokens?' tokens':' est. cost')+'</small></span>'+
    '<span class="task-savings">'+taskSavings(prices)+'</span><span aria-hidden="true">→</span></button>';
  }).join('');
 if(!rows.length)panel.insertAdjacentHTML('beforeend','<p class="sub">No calls were linked to a task for these dates.</p>');
}
function renderPreview(projects,items){
 const panel=el('previewRows');
 const single=oneProject();
 el('projectPreview').setAttribute('aria-label',single?'Tasks':'Projects');
 el('viewProjectTasks').hidden=!single;
 el('viewProjects').textContent=single?'Projects →':projectClusters.size>1?'View all '+quantity(projectClusters.size,'project')+' →':'Explore projects →';
 if(single)return renderTaskPreview(panel,items);
 const rows=projects.slice(0,3);
 renderProjectRows(panel,'<h2>Projects</h2>',rows.map(({group,events,usage})=>
  '<button class="project-line"><span class="project-name">'+projectName(group.label)+'</span>'+
  projectValues(usage??projectUsage(events))+'<span aria-hidden="true">→</span></button>').join(''));
 panel.querySelectorAll('button').forEach((button,i)=>{
  button.onclick=()=>focusProject(selectedMembers(rows[i].group));
 });
 if(!rows.length)panel.insertAdjacentHTML('beforeend','<p class="sub">No project activity for these dates.</p>');
}

// The catalog also lists unselected projects. Start with the complete report,
// including legacy events. Keep partial repository selections exact until changed.
let catalogDraft;
function catalogValues(row,box,draft,sources){
 const {group,usage,events}=row;
 const label=box.parentElement,line=label.parentElement,open=line.querySelector('button');
 const members=box.indeterminate?group.members.filter(name=>draft.has(name)):group.members;
 let shown=usage,note;
 if(box.indeterminate){
  const calls=events?.filter(event=>draft.has(event.project));
  shown=calls?.length?projectUsage(calls,members,sources):null;
  note=exact(members.length)+' of '+quantity(group.members.length,'directory','directories')+' selected';
  line.classList.add('catalog-partial');
  line.insertAdjacentHTML('afterend','<div class="project-line catalog-whole"><span>Full group for comparison</span>'+
   projectValues(usage)+'<span></span></div>');
 }else if(line.classList.contains('catalog-partial')){
  // Checking a mixed box replaces a subset with the full group. Keep focus.
  line.nextElementSibling.remove();
  line.classList.remove('catalog-partial');
  label.querySelector('.catalog-portion').remove();
  box.removeAttribute('aria-description');
  open.removeAttribute('aria-description');
 }else if(group.kind==='Historical'&&projectMode.value!=='directory'&&group.label!==members[0]){
  // A parent-qualified folder can look like part of the repository above it.
  note='Separate historical folder';
 }
 if(note){
  const detail=document.createElement('small');
  detail.className=box.indeterminate?'catalog-portion':'catalog-history';
  detail.textContent=note;
  label.lastElementChild.append(detail);
  box.setAttribute('aria-description',note);
  open.setAttribute('aria-description',note);
 }
 line.querySelectorAll(':scope > span').forEach(cell=>cell.remove());
 open.insertAdjacentHTML('beforebegin',projectValues(shown));
 open.onclick=()=>focusProject(members);
}
function renderCatalog(){
 const calls=inspection.legacy.filter(e=>inPeriod(e.ts));
 for(const thread of reportHistory.threads){
  for(const e of thread.events)if(e.kind==='call'&&inPeriod(e.ts))calls.push(e);
 }
 const sources=new Map(reportTasks.map(t=>[t.n,t]));
 const rows=rankedProjects(calls,sources),active=new Set(rows.map(row=>row.group));
 for(const group of projectClusters.values())if(!active.has(group))rows.push({group});
 const list=el('catalogRows'),apply=el('applySelection');
 // Period and mode changes can reorder the rows while a selection is in progress.
 const applied=projectSelection(),draft=catalogDraft??=new Set(applied);
 renderProjectRows(list,'<label><input type="checkbox" id="catalogAll">All projects</label>',
  rows.map(({group})=>'<div class="project-line"><label><input type="checkbox" aria-label="'+escapeText(group.label)+'"><span>'+projectName(group.label)+'</span></label>'+
   '<button class="task-link" aria-label="Open '+escapeText(group.label)+'">Open</button></div>').join(''));
 const all=el('catalogAll'),boxes=[...list.querySelectorAll('input:not(#catalogAll)')];
 function update(initial=false){
  checkSelection(all,draft);
  boxes.forEach((box,i)=>{
   const members=rows[i].group.members;
   const wasPartial=box.closest('.project-line').classList.contains('catalog-partial');
   box.checked=members.every(name=>draft.has(name));
   box.indeterminate=!box.checked&&members.some(name=>draft.has(name));
   if(initial||wasPartial!==box.indeterminate)catalogValues(rows[i],box,draft,sources);
  });
  const pending=draft.size!==applied.size||[...draft].some(name=>!applied.has(name));
  const summary=draft.size?selectionCounts(draft).summary:'Choose at least one project';
  el('catalogCount').innerHTML=pending?'<strong>Pending selection</strong> · '+summary:
   summary+(draft.size?' selected':'');
  apply.disabled=!draft.size;
 }
 all.onchange=()=>{
  draft.clear();
  if(all.checked)for(const name of projectNames)draft.add(name);
  update();
 };
 boxes.forEach((box,i)=>{
  const members=rows[i].group.members;
  box.onchange=()=>{
   for(const name of members)if(box.checked)draft.add(name);else draft.delete(name);
   update();
  };
 });
 apply.onclick=()=>focusProject(all.checked?[]:[...draft]);
 el('cancelSelection').onclick=()=>{
  catalogDraft=null;
  renderCatalog();
  el('catalogAll').focus();
 };
 el('catalogNote').textContent=(subscriptionMode()?'Ranked by potential API savings for full groups, using the low end of each range. ':'')+
  el('groupingNote').textContent+' Shared tasks can make the combined estimate differ from the sum of rows.';
 update(true);
}
el('refineProjects').onclick=openProjects;
el('projectList').onkeydown=e=>{
 if(e.key==='Escape')el('cancelSelection').click();
};
