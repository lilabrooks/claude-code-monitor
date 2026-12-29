// Keep list filters separate from the exact directories in the report selection.
const projectViews=new Map(Object.entries(inspection.projects));
// Learn once from earlier sessions in this report. Only the selected
// days and directories contribute their share of an estimated reduction.
for(const task of reportTasks){
 const history=inspection.effortHistory?.tasks[task.n];
 if(!history)continue;
 task.effortHistory=history;
 task.effortByDay={};
 for(const [name,day,amount,tokens] of history.slices||[]){
  const part=projectViews.get(name).parts[task.n];
  if(part)(part.effortByDay??={})[day]=[amount,tokens];
  add(task.effortByDay[day]??=[0,0],[amount,tokens]);
 }
}
const projectPicker=el('project'),projectMenu=el('projectMenu'),projectSearch=el('projectSearch');
const projectNames=[...projectViews.keys()].sort(labelOrder);
const projectOptions=el('projectOptions'),projectStatus=el('projectStatus'),projectActive=el('projectActive');
const projectSheet=matchMedia('(max-width:720px)');
const activeDirectories=new Set();
const statusTerms=new Map([['git','git'],['git verified','git'],['unverified','unverified'],['historical','historical'],
 ['historic','historical'],['unmapped','unmapped'],['manually mapped','mapped'],['mapped','mapped']]);
const projectStatusHelp={
 all:'',git:'Git confirmed a repository for these directories.',
 historical:'The folder was unavailable at scan time. It may still have recent calls.',
 unverified:'Git could not confirm a repository for this folder.',
 unmapped:'Historical or unverified folders without an active manual assignment.',
 mapped:'Folders assigned manually. Repository view groups them under their target.'
};
let selectedProjects=new Set(),pickerRows=[],projectMatches=new Set();
let projectDraft,originalGrouping,finishProjectGrouping,groupMissing=0;
const pickerAll=el('pickerAll');

// Compute this once per opening from the whole snapshot. allCalls is already
// scoped to the report selection and would hide other projects as you check rows.
function prepareProjectActivity(){
 const month=pane==='monthly'?el('reviewMonth').value:'';
 const period=month||el('period').value;
 activeDirectories.clear();
 el('projectActivity').hidden=period==='all';
 if(period==='all'){projectActive.checked=false;return}
 const [start,end]=month?monthWindow(month):[selectedStart,selectedEnd];
 const labels={today:'Calls on scan day',week:'Calls in last 7 days',rolling:'Calls in last 30 days',custom:'Calls in date range'};
 el('projectActivityLabel').textContent=labels[period]||'Calls in '+longMonth(period);
 el('projectActivity').title=start+' through '+end+' UTC';
 function include(event){
  const day=event.ts.slice(0,10);
  if(day>=start&&day<=end)activeDirectories.add(event.project);
 }
 for(const thread of reportHistory.threads)for(const event of thread.events)if(event.kind==='call')include(event);
 for(const event of inspection.legacy)include(event);
}
function matchesProjectStatus(name,status){
 if(status==='mapped')return mappedDirectories.has(name);
 if(status==='unmapped')return directoryStatus(name)!=='git'&&!mappedDirectories.has(name);
 return status==='all'||directoryStatus(name)===status;
}
// Saved selections are directories. A partially checked repository still
// contributes one project, even when its individual directories have chips.
function selectionCounts(names){
 const groups=new Set(Array.from(names,name=>clusterFor.get(name)));
 let available=0;
 for(const group of groups)available+=group.members.length;
 const partial=names.size<available;
 const directories=(partial?exact(names.size)+' of ':'')+quantity(available,'directory','directories');
 const projects=quantity(groups.size,'project');
 return {projects,directories,partial,grouped:available>groups.size,
  summary:projectMode.value==='directory'?directories:projects+' · '+directories};
}
function projectRow(label,members,child=false){
 const row=document.createElement('div'),text=document.createElement('label'),input=document.createElement('input');
 row.className='project-row'+(child?' project-member':'');
 input.type='checkbox';
 input.value=members.length===1?members[0]:label;
 input.members=members;
 text.append(input,label);
 const note=document.createElement('small');
 row.append(text,note);
 projectOptions.append(row);
 return {row,input,label,note};
}
function drawProjectOptions(){
 projectOptions.replaceChildren(el('projectEmpty'));
 const picked=g=>g.members.some(name=>projectDraft.has(name));
 const ordered=[...projectClusters.values()].sort((a,b)=>Number(picked(b))-Number(picked(a))||labelOrder(a.label,b.label));
 pickerRows=ordered.map(group=>{
  const {label,members}=group,head=projectRow(label,members);
  const entry={group,head,children:[],expanded:false};
  if(members.length>1||label!==directoryLabel(members[0])){
   const toggle=document.createElement('button');
   toggle.type='button';
   toggle.className='toggle-members';
   toggle.setAttribute('aria-label','Directories in '+label);
   toggle.onclick=()=>{
    entry.expanded=toggle.getAttribute('aria-expanded')!=='true';
    entry.searchOverride=projectSearch.value;
    filterProjects(false);
   };
   head.row.prepend(toggle);
   entry.toggle=toggle;
   for(const name of members){
    const label=directoryLabel(name);
    entry.children.push(projectRow(label===group.label?label+' (root)':label,[name],true));
   }
  }
  return entry;
 });
 filterProjects();
}
function filterProjects(resetScroll=true){
 const query=projectSearch.value.trim().toLowerCase();
 const matches=text=>text.toLowerCase().includes(query);
 const status=projectStatus.value,active=projectActive.checked;
 const filtered=!!query||status!=='all'||active;
 const searchStatus=statusTerms.get(query);
 const note=el('projectStatusNote');
 note.hidden=status==='all';
 note.textContent=projectStatusHelp[status];
 projectStatus.classList.toggle('active',!note.hidden);
 el('projectRefine').hidden=el('projectActivity').hidden&&!filtered;
 el('resetProjectFilters').disabled=!filtered;
 projectMatches=new Set();
 let rows=0;
 function update({row,input,note},visible){
  row.hidden=!visible;
  const n=input.members.filter(name=>projectDraft.has(name)).length;
  input.checked=n>0&&n===input.members.length;
  input.indeterminate=n>0&&!input.checked;
  if(!visible)return;
  const first=input.members[0],kind=directoryStatus(first),mapped=mappedDirectories.has(first);
  const mixed=input.members.some(name=>directoryStatus(name)!==kind||mappedDirectories.has(name)!==mapped);
  note.className='project-kind '+(mixed?'':kind);
  if(mixed)note.textContent=input.members.some(name=>directoryStatus(name)==='git')?'Git + manual':'Manual';
  else note.textContent=kind==='git'?'Git verified':directoryKind(first)+(mapped?' · mapped':'');
 }
 for(const entry of pickerRows){
  const {head,children,toggle,group}=entry;
  const whole=matches(head.label);
  const found=group.members.filter(name=>(!active||activeDirectories.has(name))&&matchesProjectStatus(name,status)&&
   (whole||matches(directoryLabel(name))||matches(name)||(searchStatus&&matchesProjectStatus(name,searchStatus))));
  // The checkbox and keyboard shortcuts act on the same matches as Add matches.
  head.input.members=found;
  if(found.length)rows++;
  for(const name of found)projectMatches.add(name);
  update(head,!!found.length);
  if(!toggle)continue;
  const expanded=query&&!searchStatus&&entry.searchOverride!==projectSearch.value&&!whole?true:entry.expanded;
  const partial=found.length!==group.members.length;
  const size=(partial?found.length+' of ':'')+quantity(group.members.length,'directory','directories');
  toggle.setAttribute('aria-expanded',String(expanded));
  toggle.textContent=(expanded?'▾ ':'▸ ')+(partial?found.length+'/':'')+group.members.length;
  toggle.title=(expanded?'Hide ':'Show ')+size;
  head.input.title=size+' in '+group.label;
  head.input.setAttribute('aria-description',size);
  for(const child of children)update(child,expanded&&projectMatches.has(child.input.value));
 }
 const count=projectMatches.size;
 const hidden=[...projectDraft].filter(name=>!projectMatches.has(name)).length;
 checkSelection(pickerAll,projectDraft);
 const counts=selectionCounts(projectDraft);
 el('projectCount').textContent=pickerAll.checked?'All projects':projectDraft.size?
  (counts.grouped?counts.summary:exact(projectDraft.size))+' selected'+(hidden?' · '+exact(hidden)+' hidden':''):'Select a project';
 el('projectDone').disabled=el('clearProjects').disabled=!projectDraft.size;
 updateProjectGroups();
 el('projectMatches').textContent=(projectMode.value==='directory'?'':quantity(rows,'project')+' · ')+quantity(count,'directory','directories');
 el('projectEmpty').hidden=count>0;
 el('addProjects').disabled=![...projectMatches].some(name=>!projectDraft.has(name));
 if(resetScroll)projectOptions.scrollTop=0;
}
function sizeProjectSheet(){
 const viewport=window.visualViewport;
 if(!viewport||!projectSheet.matches||projectMenu.hidden)return;
 projectMenu.style.setProperty('--project-height',viewport.height+'px');
 projectMenu.style.setProperty('--project-bottom',Math.max(0,innerHeight-viewport.height-viewport.offsetTop)+'px');
}
function presentProjectMenu(){
 // The Projects table has its own pending selection. While editing it in
 // the picker, only the picker can accept input or commit a selection.
 const modal=projectSheet.matches||pane==='projects';
 if(projectSheet.matches)sizeProjectSheet();
 if(projectMenu.open){
  if(modal===projectMenu.matches(':modal'))return;
  // Closing can restore focus outside the picker during a viewport change.
  projectMenu.hidden=true;
  projectMenu.close();
  projectMenu.hidden=false;
 }
 if(modal)projectMenu.showModal();else projectMenu.show();
 if(!projectSheet.matches)projectSearch.focus();
}
function openProjects(){
 projectDraft=new Set(catalogDraft??projectSelection());
 originalGrouping=projectMode.value;
 groupMissing=0;
 projectPicker.setAttribute('aria-expanded','true');
 projectMenu.hidden=false;
 projectSearch.value='';
 prepareProjectActivity();
 drawProjectOptions();
 presentProjectMenu();
 projectMenu.querySelector('.project-body').scrollTop=0;
}
function closeProjects(focus=false,apply=false){
 if(projectMenu.hidden)return;
 if(originalGrouping!==projectMode.value)finishProjectGrouping(apply);
 projectDraft=null;
 projectMenu.hidden=true;
 projectMenu.close();
 projectPicker.setAttribute('aria-expanded','false');
 if(focus)projectPicker.focus();
}
function renderProjectSelection(){
 const selections=selectionLabels(),n=selections.length;
 const counts=selectionCounts(selectedProjects);
 const summary=counts.partial||projectMode.value==='directory'?counts.summary:counts.projects;
 el('projectValue').innerHTML=n===1?projectName(selections[0].label):n?summary:'All projects';
 projectPicker.title=selections.map(g=>g.label).join(', ')||'All projects';
 projectPicker.classList.toggle('active',!!n);
 const scope=el('projectScope');
 scope.hidden=!n;
 scope.replaceChildren(el('allProjects'));
 if(n===1&&counts.partial){
  const portion=document.createElement('span');
  portion.textContent=counts.directories+' selected';
  scope.prepend(portion);
 }
 // A single selection is already named by the project picker.
 for(const {label,members} of n===1?[]:selections.slice(0,4)){
  const button=document.createElement('button');
  button.className='project-chip';
  button.innerHTML=projectName(label);
  button.setAttribute('aria-label','Remove '+label);
  button.onclick=()=>{
   changeProjects([...selectedProjects].filter(item=>!members.includes(item)));
   projectPicker.focus();
  };
  scope.insertBefore(button,el('allProjects'));
 }
 if(n>4){
  const more=document.createElement('button');
  more.textContent='+'+exact(n-4)+' more';
  more.onclick=openProjects;
  scope.insertBefore(more,el('allProjects'));
 }
 if(!projectMenu.hidden)filterProjects(false);
}
projectPicker.onclick=()=>projectMenu.hidden?openProjects():closeProjects(true);
projectSheet.addEventListener('change',()=>{if(!projectMenu.hidden)presentProjectMenu()});
for(const event of ['resize','scroll'])window.visualViewport?.addEventListener(event,sizeProjectSheet);
projectMenu.oncancel=e=>{e.preventDefault();closeProjects(true)};
projectMenu.onclick=e=>{
 if(pane!=='projects'&&e.target===projectMenu&&e.clientY<projectMenu.getBoundingClientRect().top)closeProjects(true);
};
projectStatus.onchange=projectActive.onchange=()=>filterProjects();
el('resetProjectFilters').onclick=()=>{
 projectStatus.value='all';
 projectSearch.value='';
 projectActive.checked=false;
 filterProjects();
};
projectSearch.oninput=()=>filterProjects();
const visibleProjectInputs=()=>[...projectOptions.querySelectorAll('.project-row:not([hidden]) input')];
projectSearch.onkeydown=e=>{
 if(e.isComposing)return;
 const visible=visibleProjectInputs();
 const input=visible[0];
 if(e.key==='ArrowDown'){e.preventDefault();input?.focus()}
 if(e.key==='Enter'){e.preventDefault();input?.click();projectSearch.select()}
};
projectOptions.onkeydown=e=>{
 if(!['ArrowDown','ArrowUp'].includes(e.key))return;
 e.preventDefault();
 const visible=visibleProjectInputs();
 const next=visible.indexOf(e.target)+(e.key==='ArrowDown'?1:-1);
 (next<0?projectSearch:visible[next])?.focus();
};
function editSelection(names,checked){
 groupMissing=0;
 for(const name of names){
  if(checked)projectDraft.add(name);else projectDraft.delete(name);
 }
 filterProjects(false);
}
projectOptions.onchange=e=>editSelection(e.target.members,e.target.checked);
pickerAll.onchange=()=>editSelection(projectNames,pickerAll.checked);
el('addProjects').onclick=()=>{
 editSelection(projectMatches,true);
 if(!projectSheet.matches)projectSearch.select();
};
el('clearProjects').onclick=()=>{editSelection(projectNames,false);if(!projectSheet.matches)projectSearch.select()};
el('projectCancel').onclick=()=>closeProjects(true);
el('projectDone').onclick=()=>{
 const names=pickerAll.checked?[]:[...projectDraft];
 closeProjects(true,true);
 changeProjects(names);
 if(groupMissing){
  const note=document.createElement('span');
  note.textContent=quantity(groupMissing,'group member')+' missing from this scan.';
  el('projectScope').append(note);
 }
};
el('allProjects').onclick=()=>{changeProjects([]);closeProjects(true)};
// Redrawing the grouping can remove a focused checkbox on desktop.
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&!projectMenu.hidden){e.preventDefault();closeProjects(true)}
});
for(const event of ['click','focusin'])document.addEventListener(event,e=>{
 if(!projectMenu.hidden&&!el('projectFilter').contains(e.target))closeProjects();
},true);

// Store only user-provided group names and opaque members. A label can move
// to a different project when a report is reordered or names are hidden.
const updateProjectGroups=(()=>{
 const key='ccmonitor.groups.v1.'+inspection.projectScope;
 const byId=new Map(projectNames.map(name=>[projectViews.get(name).id,name]));
 const groups=new Map(),picker=el('savedProjectGroup'),input=el('projectGroupName');
 const save=el('saveProjectGroup'),apply=el('applyProjectGroup'),remove=el('deleteProjectGroup');
 const status=el('projectGroupStatus');
 let stored,local=!!inspection.projectScope;
 function tabOnly(reason){
  local=false;
  el('projectGroupStorage').textContent=reason+' Changes last only until this tab closes or reloads.';
 }
 if(local){
  try{
   stored=localStorage.getItem(key);
   for(const {name,ids} of JSON.parse(stored??'[]')){
    if(typeof name!=='string'||!name.trim()||name.length>60||groups.has(name)||
       !Array.isArray(ids)||!ids.length||ids.some(id=>typeof id!=='string'||!/^[0-9a-f]{64}$/.test(id))||
       new Set(ids).size!==ids.length)throw Error();
    groups.set(name,ids);
   }
  }catch{
   groups.clear();
   tabOnly('Could not read saved groups.');
  }
 }else tabOnly('Collection identity unavailable.');
 function persist(){
  if(!local)return;
  try{
   if(localStorage.getItem(key)!==stored)return tabOnly('Saved groups changed in another tab.');
   stored=JSON.stringify([...groups].map(([name,ids])=>({name,ids})));
   localStorage.setItem(key,stored);
  }catch{tabOnly('Browser storage unavailable.')}
 }
 function options(selected=''){
  picker.options.length=1;
  for(const name of [...groups.keys()].sort(labelOrder))picker.add(new Option(name,name));
  picker.value=selected;
  picker.disabled=!groups.size;
 }
 function members(){
  const ids=groups.get(picker.value)||[];
  const names=ids.map(id=>byId.get(id)).filter(Boolean);
  return {names,missing:ids.length-names.length};
 }
 function selection(){return [...projectDraft].map(name=>projectViews.get(name).id)}
 function update(message=''){
  const {names,missing}=members(),name=input.value.trim();
  const invalid=selection().some(id=>!id);
  save.disabled=!projectDraft.size||!name||groups.has(name)||invalid;
  remove.disabled=!picker.value;
  remove.textContent='Delete';
  apply.disabled=!names.length;
  apply.textContent=missing&&names.length?'Load '+exact(names.length):'Load';
  status.textContent=message||
   (missing?exact(missing)+' of '+exact(missing+names.length)+' projects missing from this scan. '+
    (names.length?'Load only the available projects?':'Selection unchanged.'):
    groups.has(name)?'Choose a different name. This group already exists.':
    invalid?'This selection includes a project without a stable identifier.':
    !projectDraft.size?'Check projects to save a group.':'');
 }
 options();
 picker.onchange=input.oninput=()=>update();
 save.onclick=()=>{
  const name=input.value.trim();
  groups.set(name,selection());
  persist();
  options(name);
  input.value='';
  const counts=selectionCounts(projectDraft);
  update('Saved '+(counts.grouped?counts.summary:counts.projects)+'.');
 };
 input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)save.click()};
 remove.onclick=()=>{
  if(remove.textContent==='Delete'){remove.textContent='Confirm delete';return}
  groups.delete(picker.value);
  persist();
  options();
  update('Group deleted.');
 };
 apply.onclick=()=>{
  const {names,missing}=members();
  if(!names.length)return;
  groupMissing=missing;
  projectDraft=new Set(names);
  filterProjects();
  update('Group loaded. Choose Apply to update the report.');
 };
 return update;
})();

// A thread can visit directories that never made a call. Never infer marker
// ownership from the thread, including when rebuilding a legacy report.
function projectHistory(){
 if(!selectedProjects.size)return reportHistory;
 const ids=new Set([...selectedProjects].map(name=>projectViews.get(name).id).filter(Boolean));
 const threads=[],omitted=[];
 function includes(id,ts,compaction=false){
  if(!id)omitted.push({ts,compaction});
  return ids.has(id);
 }
 function attributed(rows,projects){
  return rows?.filter((row,i)=>includes(projects?.length===rows.length?projects[i]:null,
   Array.isArray(row)?row[0]:row));
 }
 for(const thread of reportHistory.threads){
  const events=thread.events.filter(e=>e.kind==='call'?selectedProjects.has(e.project):includes(e.projectId,e.ts,true));
  const errors=attributed(thread.errors,thread.errorProjects);
  const results=attributed(thread.results,thread.resultProjects);
  if(!events.length&&!errors?.length&&!results?.length)continue;
  // Even a compaction outside this selection bounds the result carry estimate.
  const boundaries=thread.events.filter(e=>e.kind==='compaction');
  threads.push({...thread,events,errors,results,boundaries});
 }
 return {available:reportHistory.available,threads,omitted};
}
function projectCoverage(compactionsOnly=false){
 const n=rawHistory.omitted?.filter(e=>(!compactionsOnly||e.compaction)&&inPeriod(e.ts)).length;
 return n?' Omitted '+quantity(n,compactionsOnly?'compaction':'diagnostic event')+
  ' with unknown project. Choose All projects to include '+(n===1?'it':'them')+'.':'';
}

function projectTask(task,part){
 return part?{...task,...part,effortByDay:part.effortByDay,split:true}:task;
}
function setProjects(names){
 catalogDraft=null;
 const resetOrder=pane==='overview'||el('taskOrder').value===defaultTaskOrder();
 selectedProjects=new Set(names);
 if(resetOrder)el('taskOrder').value=defaultTaskOrder();
 renderProjectSelection();
 rawHistory=projectHistory();
 callsByTask.clear();
 allCalls.length=0;
 function register(event){
  const owner=event.task??0;
  if(!callsByTask.has(owner))callsByTask.set(owner,[]);
  callsByTask.get(owner).push(event);
  allCalls.push(event);
 }
 for(const thread of rawHistory.threads){
  for(const [index,event] of thread.events.entries()){
   event.index=index;
   event.thread=thread.n;
   event.threadLabel=thread.label;
   if(event.kind!=='call')continue;
   event.session=thread.label.split(' · ')[0];
   register(event);
  }
 }
 for(const event of inspection.legacy)if(!selectedProjects.size||selectedProjects.has(event.project))register(event);
 // Only tasks spanning projects have extra day buckets. Reviews keep their
 // original keys, including when the selection contains only the worker calls.
 tasks=selectedProjects.size?selectedTasks():reportTasks;
 historyTasks=new Map(tasks.map(t=>[t.n,t]));
 reviewTasks=selectedProjects.size?reviewIndex(tasks):reportReviewTasks;
 monthlyReviews=selectedProjects.size?projectMonths(tasks):reportMonths;
 const month=el('reviewMonth');
 if(pane!=='monthly'){
  if(reportMonths[el('period').value])month.value=el('period').value;
  else if(!monthlyReviews[month.value]?.current.totals.calls){
   month.value=reviewMonths.find(m=>monthlyReviews[m]?.current.totals.calls)||reviewMonths[0]||'';
  }
 }
 for(const [id,key] of Object.entries(callFields)){
  const select=el(id),prior=select.value;
  const values=[...new Set(allCalls.map(e=>e[key]).filter(Boolean))];
  values.sort(labelOrder);
  select.options.length=1;
  for(const v of values)select.add(new Option(v==='unset'?'Unrecorded':v,v));
  if(values.includes(prior))select.value=prior;
 }
 el('requestHelp').innerHTML=tipButton('request privacy',inspection.requests?
  'This file includes available request excerpts for all tasks. Filters do not remove embedded data.':
  'Only flagged requests are embedded. Rebuild with dashboard --include-requests to search other excerpts.');
}
function changeProjects(names){
 setProjects(names);
 redraw();
 if(pane!=='overview')showPane(pane);
}

// Reunite partial tasks before evaluating the policy. A single scope choice
// must apply to all matched main calls, including across projects on one day.
function selectedTasks(){
 const parts=new Map();
 for(const name of selectedProjects){
  for(const [id,part] of Object.entries(projectViews.get(name).parts)){
   const n=Number(id);
   if(!parts.has(n))parts.set(n,[]);
   parts.get(n).push(part);
  }
 }
 return reportTasks.filter(t=>callsByTask.has(t.n)).map(task=>{
  const slices=parts.get(task.n);
  if(!slices)return task;
  if(slices.length===1)return projectTask(task,slices[0]);
  const count=Object.values(task.days).reduce((n,day)=>n+day[0],0);
  if(callsByTask.get(task.n).length===count)return task;
  return mergeProjectParts(task,slices);
 });
}
function mergeProjectParts(task,parts){
 const combined={...task,split:true,whole:false,flag:parts.some(p=>p.flag),
  days:{},pricesByDay:{},mainByDay:{},gaps:{},alternatives:{},effortByDay:{}};
 for(const part of parts){
  for(const [day,usage] of Object.entries(part.days)){
   add(combined.days[day]??=zero(),usage);
   combined.mainByDay[day]=(combined.mainByDay[day]||0)+(part.mainByDay[day]||0);
   // Recorded and policy totals retain priced calls. An interactive model
   // comparison requires a rate for every priced main call in the selection.
   const prices=part.pricesByDay[day];
   const daily=combined.pricesByDay[day]??=prices.map(()=>null);
   prices.forEach((v,i)=>{if(v!==null)daily[i]=(daily[i]??0)+v});
   if(part.effortByDay?.[day])add(combined.effortByDay[day]??=[0,0],part.effortByDay[day]);
   const models=part.alternatives[day];
   if(models){
    const costs=combined.alternatives[day]??=models.map(()=>0);
    models.forEach((v,i)=>{costs[i]=v===null||costs[i]===null?null:costs[i]+v});
   }
   const gap=part.gaps[day];
   if(!gap)continue;
   const sum=combined.gaps[day]??={recorded:Object.create(null),policy:Object.create(null),
    unmatched:0,excludedCost:0,excludedMain:0};
   for(const key of ['unmatched','excludedCost','excludedMain'])sum[key]+=gap[key];
   for(const key of ['recorded','policy']){
    for(const [model,n] of Object.entries(gap[key]))sum[key][model]=(sum[key][model]||0)+n;
   }
  }
 }
 return combined;
}

// Keep the report's comparison windows, including partial scan months. Build
// totals from unique tasks in the selection, without report-wide commentary.
function projectMonths(selected){
 const byMonth=new Map(),periods=new Map();
 for(const task of selected){
  for(const day of Object.keys(task.days)){
   const month=day.slice(0,7);
   if(!byMonth.has(month))byMonth.set(month,new Map());
   const group=byMonth.get(month);
   if(!group.has(task))group.set(task,[]);
   group.get(task).push(day);
  }
 }
 function bucket(){return {usage:zero(),spend:new Spend(),tasks:0,flagged:0}}
 function totals({usage,spend,tasks,flagged}){
  const [calls,input,cache_write_5m,cache_write_1h,cache_read,output]=usage;
  return {tasks,flagged,calls,input,cache_write_5m,cache_write_1h,cache_read,output,
   cost:calls&&Number.isFinite(spend.cost)?spend.cost/1e9:null,
   savings:calls&&spend.comparable?spend.low/1e9:null,
   unpriced:spend.missing,unpriced_trials:spend.excludedMain};
 }
 function period({start,end,coverage}){
  if(periods.has(end))return periods.get(end);
  const all=bucket(),types=Object.create(null);
  for(const [task,days] of byMonth.get(start.slice(0,7))||[]){
   const spend=new Spend(task),usage=zero();
   // Reproduce the saved monthly review's fixed-usage comparison.
   for(const day of days)if(day<=end){spend.addDay(task,day,false);add(usage,task.days[day])}
   if(!spend.calls)continue;
   const kind=task.unattributed?'unattributed':reviewSettings.classes.includes(task.c)?task.c:'unknown';
   for(const group of [all,types[kind]??=bucket()]){
    group.spend.merge(spend);
    add(group.usage,usage);
    if(!task.unattributed)group.tasks++;
    if(task.flag&&spend.main)group.flagged++;
   }
  }
  for(const kind of Object.keys(types))types[kind]=totals(types[kind]);
  const result={start,end,coverage:all.spend.calls?coverage:'empty',totals:totals(all),types};
  periods.set(end,result);
  return result;
 }
 const months={};
 for(const [month,{current,previous,as_of}] of Object.entries(reportMonths)){
  months[month]={current:period(current),previous:period(previous),as_of};
 }
 return months;
}
