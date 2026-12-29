// The report runs from file://, including inside modal dialogs. Keep help local and
// independent of the contents of a transcript, user-entered labels or browser titles.
const explanations={
 mode:'API and Bedrock show estimated costs. Subscription shows tokens alongside potential API savings. Per task shows averages. Changing this view only affects the report.',
 cost:'This estimate uses each model’s rates for input, output and cached tokens. Your actual bill may differ.',
 savings:'The policy compares model prices and includes estimated output reductions supported by earlier sessions. Worker costs stay fixed. Ranges reflect different possible task sizes.',
 'Total tokens':'Tokens measure how much content a model processes. The total includes input, replies and cached content.',
 'Model calls':'Each request to a model counts once. One task can involve many calls, including calls by subagents.',
 'Cache writes':'Input saved for later calls, such as a long set of project instructions. Rates depend on how long the input is cached.',
 'Cache reads':'Input reused from an earlier call, such as project instructions the model has already processed.',
 'Tokens / active task':'Tokens attributed to tasks divided by the number of distinct tasks with calls in this selection.',
 'Tokens / completed task':'Only whole tasks marked complete in Compare & review count. The selection must include every call for each task.',
 grouping:'Repository combines linked checkouts. Worktree separates checkouts. Directory keeps each recorded folder separate.',
 status:'Filter the list by what Git could verify at scan time or by your saved mappings. Only checked directories affect the report.',
 tasks:'The arrow points to the suggested model and effort. “Incl. effort” includes a possible output reduction based on earlier sessions. Open the task for the sample and calculation. Highest savings uses the low end of each range, then token count to break ties.',
 taskSavings:'The arrow compares the main model and reasoning effort with the suggestion. “Incl. effort” uses output per call from comparable earlier sessions. Other prices hold usage fixed. Ranking includes reviewed tasks and uses the low end of each range.',
 monthly:'Each UTC month is compared with the previous month. For the scan month, the comparison ends on the same day number or the last day of the shorter month.',
 source:'How the task type was assigned. A model, local rules or an earlier linked request can supply the label.',
 confidence:'How confident the classifier was about the task type. This score does not measure answer quality or the chance of saving money.',
 queue:'Active flags exclude dismissed tasks. Pending savings counts only unreviewed flags with positive savings, even at the low end of a range. Both counts use your confidence setting. Choose Exclude dismissed to see all active flags.',
 trial:'The policy suggests a model and effort for each task type and size. Pending trials include possible output reductions supported by earlier sessions. Subagent costs stay fixed.',
 context:'A thread is a sequence of calls by the main model or a worker. Compaction summarizes older context to make space for later calls.',
 diagnostics:'Each group measures observed activity. A call can appear in several groups, so adding them together would double count usage.',
 comparison:'The previous period has the same length. For a scan ending mid-day, both final days use the same UTC cutoff.',
 outcomes:'A verified trial compares two complete, priced tasks. The later task must use the planned model and effort on every main call.',
 extra:'This scenario repeats the same mix of main-thread calls at the chosen percentage. Subagent cost stays fixed.',
 reviews:'Decisions stay in this browser for this collection. Export a backup before moving the report or clearing browser storage.',
 mapping:'Mappings combine unverified folders for reporting. They leave files and saved reviews in place. Verified Git ownership takes precedence.'
};
function helpIcon(label,key=label){
 const tip=explanations[key];
 return tip?tipButton(label,tip):'';
}
function tipButton(label,tip){
 return '<button type="button" class="help" aria-label="About '+escapeText(label)+'" data-tip="'+escapeText(tip)+'"></button>';
}
for(const caption of document.querySelectorAll('[data-guide]')){
 caption.insertAdjacentHTML('beforeend',helpIcon(caption.textContent.trim(),caption.dataset.guide));
}
(function setupHelp(){
 const bubble=document.createElement('div');
 bubble.id='contextTip';
 bubble.setAttribute('role','tooltip');
 let owner,pinned=false,timer,hoverDelay;
 function hide(){
  clearTimeout(hoverDelay);
  clearTimeout(timer);
  if(owner)owner.removeAttribute('aria-describedby');
  bubble.remove();
  owner=null;
  pinned=false;
 }
 function position(){
  if(!owner)return;
  const r=owner.getBoundingClientRect();
  if(!r.width||r.bottom<0||r.top>innerHeight){hide();return}
  // Leave the associated input clickable while its label's help is visible.
  const field=owner.closest('.field-caption')?.querySelector('label')?.control;
  const bottom=field?Math.max(r.bottom,field.getBoundingClientRect().bottom):r.bottom;
  const w=bubble.offsetWidth,h=bubble.offsetHeight;
  bubble.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left+(r.width-w)/2))+'px';
  bubble.style.top=Math.max(8,r.top>=h+16?r.top-h-8:Math.min(innerHeight-h-8,bottom+8))+'px';
 }
 function show(button){
  clearTimeout(timer);
  if(button===owner)return;
  hide();
  owner=button;
  bubble.textContent=button.dataset.tip;
  (button.closest('dialog')||document.body).append(bubble);
  button.setAttribute('aria-describedby',bubble.id);
  position();
 }
 function leave(){
  if(!pinned&&owner!==document.activeElement)timer=setTimeout(hide,160);
 }
 bubble.onpointerenter=()=>clearTimeout(timer);
 bubble.onpointerleave=leave;
 // A filter change can put a new help button under a stationary pointer.
 // Only an intentional hover should cover the controls above it.
 document.addEventListener('pointermove',e=>{
  clearTimeout(hoverDelay);
  const button=e.target.closest('.help');
  if(!button||e.pointerType==='touch'||pinned)return;
  if(button===owner)clearTimeout(timer);
  else{
   // Leaving the previous help icon schedules a close before this hover
   // opens. Finish that close now so it can't cancel the new timer.
   if(owner)hide();
   hoverDelay=setTimeout(()=>{
    if(!pinned&&button.isConnected&&button.matches(':hover'))show(button);
   },250);
  }
 });
 document.addEventListener('pointerout',e=>{if(e.target===owner)leave()});
 document.addEventListener('focusin',e=>{
  if(e.target.matches('.help'))show(e.target);
  else if(owner)hide();
 });
 document.addEventListener('focusout',e=>{if(e.target===owner)hide()});
 document.addEventListener('pointerdown',e=>{
  if(owner&&e.target!==owner&&e.target!==bubble)hide();
 },true);
 document.addEventListener('click',e=>{
  const button=e.target.closest('.help');
  if(!button)return;
  if(owner===button&&pinned)hide();
  else{show(button);pinned=true}
 });
 document.addEventListener('keydown',e=>{
  if(owner&&e.key==='Escape'){
   e.preventDefault();
   e.stopPropagation();
   hide();
  }
 },true);
 document.addEventListener('close',e=>{if(e.target.contains(owner))hide()},true);
 window.addEventListener('resize',position);
 document.addEventListener('scroll',position,true);
 // A re-render can remove a trigger without firing blur.
 new MutationObserver(()=>{if(owner&&!owner.isConnected)hide()}).observe(document.body,{childList:true,subtree:true});
})();
