// Directory names are internal filter keys. Rebuild display groups without
// changing the exact set of directories selected, or any saved task identities.
const directoryLabels=new Map(),projectClusters=new Map(),clusterFor=new Map();
// Only effective assignments count. Stored links may have a missing target
// or have been superseded by Git since the last scan.
const mappedDirectories=new Set();
const directoryLabel=name=>directoryLabels.get(name)||name;
const projectMode=el('projectMode');
const directoryStatus=name=>projectViews.get(name)?.info?.status||'unverified';
const directoryKind=name=>({historical:'Historical',unverified:'Unverified',git:'Git'})[directoryStatus(name)]||'Unverified';
// Keep short forms stable across selections, even when the other project
// with a similar name is filtered out. The picker uses full names.
const compactLabels=new Map();
function projectName(label){
 const compact=compactLabels.get(label);
 if(!compact||compact===label)return escapeText(label);
 return '<span class="long-name" title="'+escapeText(label)+'"><span class="full-name">'+escapeText(label)+
  '</span><span aria-hidden="true">'+escapeText(compact)+'</span></span>';
}
function projectSelection(){
 return new Set(selectedProjects.size?selectedProjects:projectNames);
}
function checkSelection(box,draft){
 box.checked=draft.size>0&&draft.size===projectNames.length;
 box.indeterminate=draft.size>0&&!box.checked;
 box.disabled=!projectNames.length;
}
function selectedMembers(group){
 return selectedProjects.size?group.members.filter(name=>selectedProjects.has(name)):group.members;
}
function oneProject(){
 // A repository can include several directories. Count selections even on quiet days.
 return new Set(Array.from(selectedProjects,name=>clusterFor.get(name))).size===1;
}
function selectionLabels(){
 const selections=[],seen=new Set();
 for(const name of selectedProjects){
  const group=clusterFor.get(name);
  if(seen.has(group))continue;
  if(group.members.every(member=>selectedProjects.has(member))){
   seen.add(group);
   selections.push(group);
  }else selections.push({label:directoryLabel(name),members:[name]});
 }
 return selections;
}

(function setupOrganization(){
 const key='ccmonitor.organization.v1.'+inspection.projectScope;
 const modeOptions=['repository','worktree','directory'];
 const byId=new Map(),repos=new Map(),trees=new Map(),mappings=new Map();
 const directory=el('mappingDirectory'),target=el('mappingTarget'),custom=el('newRepoName');
 const save=el('assignProject'),status=el('mappingStatus');
 const names=inspection.projectNames;
 let local=!!inspection.projectScope,stored;
 const validId=id=>typeof id==='string'&&/^[0-9a-f]{64}$/.test(id);
 for(const [name,{info,id}] of projectViews){
  if(validId(id))byId.set(id,name);
  if(info?.status!=='git')continue;
  if(!repos.has(info.repoId))repos.set(info.repoId,info.repo||'Repository '+(repos.size+1));
  if(!trees.has(info.treeId))trees.set(info.treeId,info.tree||'Worktree '+(trees.size+1));
 }
 // Different clones can have the same final component. Never merge by text.
 function distinguish(labels){
  const used=new Set(),counts=new Map();
  for(const label of labels.values())counts.set(label,(counts.get(label)||0)+1);
  const reserved=new Set(labels.values());
  let n=0;
  for(const [id,base] of labels){
   if(counts.get(base)===1)continue;
   let label;
   do{label=base+' ('+(++n)+')'}while(used.has(label)||reserved.has(label));
   used.add(label);labels.set(id,label);
  }
 }
 distinguish(repos);
 distinguish(trees);
 function abbreviate(labels){
  compactLabels.clear();
  const seen=new Set(),shared=new Set();
  for(const label of new Set([...labels.values(),...directoryLabels.values()])){
   const chars=Array.from(label);
   const short=chars.length<=28?label:chars.slice(0,8).join('')+'…'+chars.slice(-13).join('');
   if(seen.has(short))shared.add(short);
   seen.add(short);
   compactLabels.set(label,short);
  }
  // Common service suffixes can hide a region or environment. Give more
  // space to the prefix first, then number any remaining collisions.
  if(!shared.size)return;
  for(const [label,short] of compactLabels){
   if(label===short||!shared.has(short))continue;
   const chars=Array.from(label);
   compactLabels.set(label,chars.slice(0,14).join('')+'…'+chars.slice(-7).join(''));
  }
  distinguish(compactLabels);
 }
 if(local)try{
  stored=localStorage.getItem(key);
  const data=JSON.parse(stored??'{"mode":"repository","links":[]}');
  if(!modeOptions.includes(data.mode)||!Array.isArray(data.links))throw Error();
  for(const [id,to] of data.links){
   if(!validId(id)||mappings.has(id)||typeof to!=='string'||
      !(/^(repo|folder):[0-9a-f]{64}$/.test(to)||/^custom:.{1,70}$/.test(to)))throw Error();
   mappings.set(id,to);
  }
  projectMode.value=data.mode;
 }catch{mappings.clear();local=false}
 function persist(){
  if(local)try{
   if(stored!==localStorage.getItem(key))throw Error();
   stored=JSON.stringify({mode:projectMode.value,links:[...mappings]});
   localStorage.setItem(key,stored);
  }catch{local=false}
 }
 const choices=new Map();
 function build(){
  projectClusters.clear();clusterFor.clear();directoryLabels.clear();choices.clear();mappedDirectories.clear();
  const mode=projectMode.value;
  el('trendGrouping').value=mode;
  for(const [id,label] of repos)choices.set('repo:'+id,label);
  let numbered=0;
  for(const to of mappings.values())if(to.startsWith('custom:')&&!choices.has(to)){
   choices.set(to,names?to.slice(7):'Manual group '+(++numbered));
  }
  for(const [id,name] of byId){
   if(directoryStatus(name)!=='git'&&!mappings.has(id))choices.set('folder:'+id,name);
  }
  distinguish(choices);
  const labels=new Map();
  for(const name of projectNames){
   const {id,info={}}=projectViews.get(name);
   const verified=info.status==='git',to=mappings.get(id);
   const assigned=!verified&&choices.has(to);
   if(assigned)mappedDirectories.add(name);
   const folder='folder:'+(id||name);
   let groupId=folder,label=name,detail=name,kind=directoryKind(name);
   if(verified){
    const repo=repos.get(info.repoId);
    const tree=names?(info.main?repo:repo+' › '+trees.get(info.treeId)):trees.get(info.treeId);
    if(names)detail=info.root?tree:tree+' › '+(info.suffix||name);
    if(mode==='repository'){groupId='repo:'+info.repoId;label=choices.get(groupId)}
    if(mode==='worktree'){groupId='tree:'+info.treeId;label=tree}
   }else{
    const parent=byId.get(info.parent);
    if(names&&parent)detail=parent+' › '+name;
    if(assigned){
     if(names)detail=choices.get(to)+' › '+name;
     if(mode==='repository'){groupId=to;label=choices.get(to);kind='Manual'}
    }else if(choices.has(folder))label=choices.get(folder);
   }
   if(mode==='directory'||(!verified&&groupId===folder))label=detail;
   directoryLabels.set(name,detail);
   if(!projectClusters.has(groupId)){
    projectClusters.set(groupId,{id:groupId,members:[],kind,manual:false});
    labels.set(groupId,label);
   }
   const group=projectClusters.get(groupId);
   group.members.push(name);
   if(assigned&&mode==='repository')group.manual=true;
   if(verified)group.kind='Git';
   clusterFor.set(name,group);
  }
  distinguish(directoryLabels);
  distinguish(labels);
  abbreviate(labels);
  for(const [id,group] of projectClusters){
   group.label=labels.get(id);
   if(group.manual)group.kind=group.kind==='Git'?'Git + manual':'Manual';
   group.members.sort((a,b)=>labelOrder(directoryLabel(a),directoryLabel(b)));
  }
  const n=projectNames.filter(name=>directoryStatus(name)==='git').length;
  const coverage=exact(n)+' of '+quantity(projectNames.length,'directory','directories')+' verified by Git';
  el('projectCoverageSummary').textContent=coverage+' · '+quantity(repos.size,'repository','repositories')+' · '+
   quantity(trees.size,'worktree')+'.';
  el('projectLookupNote').textContent=(mode==='repository'?'Expand a group to select individual directories. ':
   mode==='worktree'?'Each checkout is separate. Manual mappings apply in Repository view. ':'Each directory is separate. ')+
   (local?'':'Storage unavailable or changed. Edits apply to this tab only.');
  el('groupingNote').textContent=mode==='repository'?'Linked worktrees count together. Unverified folders stay separate unless mapped.':
   mode==='worktree'?'One row per checkout. Folders without a verified worktree stay separate.':'One row per recorded directory.';
  renderMappings();
 }
 function renderMappings(){
  const prior=directory.value,anchors=new Set(mappings.values());
  directory.replaceChildren();
  for(const name of projectNames){
   const {id}=projectViews.get(name);
   if(!validId(id)||directoryStatus(name)==='git'||anchors.has('folder:'+id))continue;
   directory.add(new Option(name+' · '+directoryKind(name),id));
  }
  if([...directory.options].some(o=>o.value===prior))directory.value=prior;
  const list=el('assignedProjects');
  list.replaceChildren();
  for(const [id,to] of mappings){
   const name=byId.get(id);
   if(!name)continue;
   const row=document.createElement('div'),button=document.createElement('button');
   row.textContent=name+' → '+(choices.get(to)||'Target missing · kept separate')+
    (directoryStatus(name)==='git'?' · Git ownership now takes priority':'');
   button.textContent='Remove';
   button.setAttribute('aria-label','Remove mapping for '+name);
   button.onclick=()=>{mappings.delete(id);refresh('Mapping removed.')};
   row.append(button);list.append(row);
  }
  directory.disabled=!directory.options.length;
  if(directory.disabled)directory.add(new Option('No eligible directories',''));
  renderTargets();
  if(!local)status.textContent='Storage unavailable or changed. Changes apply to this tab only.';
 }
 function renderTargets(){
  const id=directory.value,name=byId.get(id);
  el('directoryEvidence').textContent=name?directoryLabel(name)+' · '+directoryKind(name):'';
  target.replaceChildren(new Option('Choose a repository or folder',''));
  for(const [key,label] of [...choices].sort((a,b)=>labelOrder(a[1],b[1]))){
   if(key==='folder:'+id)continue;
   const prefix=key.startsWith('repo:')?'Git':key.startsWith('folder:')?'Folder':'Manual';
   const option=new Option(prefix+' · '+label,String(target.options.length));
   option.destination=key;
   option.selected=key===mappings.get(id);
   target.add(option);
  }
  if(names)target.add(new Option('Create a repository label…','new'));
  target.disabled=directory.disabled;
  if(!choices.has(mappings.get(id)))target.value='';
  custom.value='';
  updateSave();
 }
 function updateSave(){
  el('newRepoLabel').hidden=target.value!=='new';
  save.disabled=!directory.value||!target.value||(target.value==='new'&&!custom.value.trim());
 }
 function refresh(message){
  persist();build();
  status.textContent=message+(local?'':' Changes apply to this tab only.');
  changeProjects([...selectedProjects]);
  if(!projectMenu.hidden)drawProjectOptions();
 }
 directory.onchange=renderTargets;
 target.onchange=custom.oninput=updateSave;
 save.onclick=()=>{
  if(save.disabled)return;
  const to=target.value==='new'?'custom:'+custom.value.trim():target.selectedOptions[0].destination;
  mappings.set(directory.value,to);
  refresh('Mapping saved. Repository view uses this assignment. Your current selection is unchanged.');
 };
 // Preview a grouping inside the picker without writing a preference or
 // changing the underlying selection. Only Apply commits this choice.
 projectMode.onchange=()=>{build();drawProjectOptions()};
 finishProjectGrouping=apply=>{
  if(!apply)projectMode.value=originalGrouping;
  else persist();
  build();
 };
 el('trendGrouping').onchange=e=>{
  projectMode.value=e.target.value;
  refresh('');
 };
 el('manageProjects').onclick=()=>{
  closeProjects();showPane('settings');el('mappingOptions').open=true;
  el('mappingTitle').focus();el('projectMappings').scrollIntoView({block:'center'});
 };
 build();
})();
