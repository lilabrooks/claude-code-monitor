// All routes share the selected projects and UTC dates. Only task views use class and source filters.
const mainSections=[...document.querySelectorAll('[data-section]')];
const submenus=[...document.querySelectorAll('[data-submenu]')];
const paneButtons=[...document.querySelectorAll('[data-pane]')];
let overviewReturn;

// Move the same controls into a native modal on narrow screens. The drawer
// traps focus, supports Escape and returns focus to the original toggle.
const sidebar=el('sidebar'),drawer=el('navDrawer'),navToggle=el('navToggle');
const narrowWindow=matchMedia('(max-width:1023px)');
let sidebarCollapsed=false;
function updateSidebar(){
 const narrow=narrowWindow.matches;
 if(narrow)drawer.append(sidebar);
 else{
  if(drawer.open)drawer.close();
  drawer.after(sidebar);
 }
 sidebar.hidden=!narrow&&sidebarCollapsed;
 navToggle.setAttribute('aria-expanded',String(narrow?drawer.open:!sidebarCollapsed));
}
navToggle.onclick=()=>{
 if(narrowWindow.matches){
  drawer.showModal();
  navToggle.setAttribute('aria-expanded','true');
  sidebar.querySelector('[aria-pressed=true]').focus();
 }else{
  sidebarCollapsed=!sidebarCollapsed;
  updateSidebar();
 }
};
drawer.onclose=()=>navToggle.setAttribute('aria-expanded',String(!narrowWindow.matches&&!sidebarCollapsed));
el('closeNav').onclick=()=>drawer.close();
drawer.onclick=e=>{if(e.target===drawer)drawer.close()};
narrowWindow.addEventListener('change',updateSidebar);
updateSidebar();
for(const toggle of document.querySelectorAll('.column-switch')){
 toggle.onclick=()=>{
  const table=el(toggle.getAttribute('aria-controls'));
  toggle.setAttribute('aria-pressed',String(table.classList.toggle('expanded')));
 };
}

function selectSection(section){
 if(section!=='projects')catalogDraft=null;
 document.querySelector('main').dataset.sectionName=section;
 el('projectList').hidden=section!=='projects';
 for(const button of mainSections){
  const selected=button.dataset.section===section;
  button.setAttribute('aria-pressed',String(selected));
  if(selected)el('pageTitle').textContent=button.textContent;
 }
 for(const menu of submenus)menu.hidden=menu.dataset.submenu!==section;
 el('summary').hidden=section!=='overview';
 el('details').hidden=section==='overview';
 el('settings').hidden=section!=='settings';
 el('reportPeriod').hidden=pane==='monthly';
 el('calendarPeriod').hidden=pane!=='monthly';
 describeMode();
}
function rememberOverview(trigger){
 return {id:trigger?.id,period:el('period').value,start:selectedStart,end:selectedEnd,y:window.scrollY,
  month:trigger?.dataset.month,kind:trigger?.dataset.kind};
}
function showPane(next){
 const fromOverview=pane==='overview';
 if(next==='monthly'&&pane!=='monthly'&&!fromOverview&&el('period').value!=='all'){
  const endMonth=selectedEnd.slice(0,7);
  if(monthlyReviews[endMonth])el('reviewMonth').value=endMonth;
 }
 if(fromOverview&&!overviewReturn)overviewReturn=rememberOverview();
 const savedPeriod=overviewReturn?.period;
 el('back').textContent=savedPeriod==='all'&&el('period').value!=='all'?'← Back to all dates':'← Back to overview';
 pane=next;
 const active=paneButtons.find(button=>button.dataset.pane===pane);
 selectSection(active?active.closest('nav').dataset.submenu:next);
 for(const button of paneButtons){
  button.setAttribute('aria-pressed',String(button===active));
  el(button.getAttribute('aria-controls')).hidden=button!==active;
 }
 el('detailFilters').hidden=!['queue','types','tasks'].includes(pane);
 el('queueControls').hidden=pane!=='queue';
 el('explorerControls').hidden=el('moreFilters').hidden=pane!=='tasks';
 el('typePortfolio').hidden=el('timeline').hidden=pane!=='types';
 if(fromOverview)redraw();
 updateQueueContext();
 if(pane==='tasks'&&!fromOverview)renderExplorer();
 if(pane==='reviews')renderReviews();
 if(pane==='trends')renderTrends();
 if(pane==='outcomes')renderOutcomes();
 if(pane==='efficiency')renderEfficiency();
 if(pane==='monthly')renderMonth();
 if(pane==='history')renderHistory();
 if(pane==='settings')renderShare();
 if(pane==='projects')renderCatalog();
}
function showOverview(restore){
 const saved=restore&&overviewReturn;
 const period=saved?saved.period:el('period').value;
 const start=saved?saved.start:selectedStart,end=saved?saved.end:selectedEnd;
 overviewReturn=null;
 pane='overview';
 selectSection('overview');
 clearFilterFields();
 if(period==='custom'){
  el('start').value=start;el('end').value=end;
  syncDetailsPeriod();
 }else applyPeriod(period);
 redraw();
 if(saved){
  const button=saved.month?[...el('opps').querySelectorAll('button')].find(b=>
   b.dataset.month===saved.month&&b.dataset.kind===saved.kind):saved.id&&el(saved.id);
  (button&&button.getClientRects().length?button:el('pageTitle')).focus({preventScroll:true});
  window.scrollTo(0,saved.y);
 }
}
function openFromOverview(trigger,next){
 overviewReturn=rememberOverview(trigger);
 const {month,start,end,kind,period}=overviewReturn;
 if(month){
  // Intersect with the selected window so a rolling or custom range never expands.
  const [a,b]=monthWindow(month);
  if(period==='all')applyPeriod(month);
  else{
   el('start').value=start>a?start:a;
   el('end').value=end<b?end:b;
   syncDetailsPeriod();
  }
  el('src').value='';
  el('queueVisibility').value='opportunities';
  el('cls').value=kind;
  el('queueSort').value='saveDesc';
  drillMonth=month;drillOrigin='Overview';
 }
 if(['reviewPending','reviewComparison','reviewEffort'].includes(trigger.id)&&next==='queue'){
  el('queueVisibility').value=trigger.id==='reviewEffort'?'estimatedEffort':'opportunities';
  el('queueSort').value='saveDesc';
 }
 if(trigger.id==='priceIncreases'){
  el('queueVisibility').value='increases';
  el('queueSort').value='saveAsc';
 }
 if(next==='monthly')el('reviewMonth').value=trigger.dataset.reviewMonth;
 showPane(next);
 const target={monthly:'narrativeCard',trends:'trendHeading',tasks:'explorerHeading',
  efficiency:'efficiencyHeading',queue:'queueHeading',projects:'projectHeading',reviews:'reviewFilter'};
 el(target[next]).focus();
}
for(const button of mainSections)button.onclick=()=>{
 if(drawer.open)drawer.close();
 window.scrollTo(0,0);
 const section=button.dataset.section;
 if(section==='overview')showOverview(false);
 else{
  const menu=submenus.find(nav=>nav.dataset.submenu===section);
  showPane(menu?menu.querySelector('button').dataset.pane:section);
 }
};
for(const button of paneButtons)button.onclick=()=>showPane(button.dataset.pane);
el('back').onclick=()=>showOverview(true);
el('reviewPending').onclick=()=>openFromOverview(el('reviewPending'),el('reviewPending').dataset.next);
el('topUsageTask').onclick=()=>inspect(Number(el('topUsageTask').dataset.task));
el('reviewComparison').onclick=()=>openFromOverview(el('reviewComparison'),'queue');
el('viewProjects').onclick=()=>openFromOverview(el('viewProjects'),'projects');
for(const [id,next] of Object.entries({viewProjectTasks:'tasks',openTasks:'tasks',openTrends:'trends',openEfficiency:'efficiency',openMonthlySummary:'monthly'})){
 el(id).onclick=()=>openFromOverview(el(id),next);
}
el('priceIncreases').onclick=()=>openFromOverview(el('priceIncreases'),'queue');
el('overviewAlert').onclick=()=>openFromOverview(el('overviewAlert'),'trends');
el('largestTask').onclick=()=>inspect(Number(el('largestTask').dataset.task));
el('opps').onclick=e=>{
 const button=e.target.closest('button');
 if(button?.dataset.task)inspect(Number(button.dataset.task));
 else if(button?.dataset.month)openFromOverview(button,'queue');
};
el('findings').onclick=e=>{
 const button=e.target.closest('button');
 if(!button)return;
 if(button.dataset.task){inspect(Number(button.dataset.task));return}
 if(button.dataset.day){
  overviewReturn=rememberOverview(button);
  el('start').value=el('end').value=button.dataset.day;
  syncDetailsPeriod();
  showPane('tasks');
  el('explorerHeading').focus();
  return;
 }
 openFromOverview(button,'efficiency');
 const diagnostic=el('eff-'+button.dataset.diagnostic);
 if(diagnostic){diagnostic.open=true;diagnostic.querySelector('summary').focus()}
 else{el('efficiencyBreakdown').open=true;el('efficiencyBreakdown').querySelector('summary').focus()}
};
el('manageTrials').onclick=()=>{
 const next=el('manageTrials').dataset.next;
 if(next==='reviews'){
  el('reviewFilter').value='';
  showPane('reviews');
  el('reviewFilter').focus();
  return;
 }
 if(next==='queue'){
  el('queueVisibility').value='opportunities';
  el('queueSort').value='saveDesc';
  redraw();
  focusQueue();
 }else{
  showPane('tasks');
  el('explorerHeading').focus();
 }
};
el('configureLimits').onclick=()=>{
 showPane('settings');
 document.querySelector('.thresholds').open=true;
 el('dayLimit').focus();
};
el('checkAlerts').onclick=()=>{showPane('trends');el('trendHeading').focus()};
