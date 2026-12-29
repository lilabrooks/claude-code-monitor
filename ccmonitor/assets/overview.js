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
function renderOverview(usage,money,count){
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
 renderPreview(calls,items);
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
function renderPreview(calls,items){
 const panel=el('previewRows');
 const single=oneProject();
 el('projectPreview').setAttribute('aria-label',single?'Tasks':'Projects');
 el('viewProjectTasks').hidden=!single;
 el('viewProjects').textContent=single?'Projects →':projectClusters.size>1?'View all '+quantity(projectClusters.size,'project')+' →':'Explore projects →';
 if(single)return renderTaskPreview(panel,items);
 const rows=rankedProjects(calls).slice(0,3);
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
