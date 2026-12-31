title('工作观察','试点记录与正式记忆分开保存。复核只更新观察结果。','搜索任务、主题或证据');
document.querySelector('nav a.active')?.scrollIntoView({block:'nearest',inline:'nearest'});
const learningStyle=node('style','',`
  @media(max-width:650px){
    #metrics .stats{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}
    #metrics .stats .card{padding:7px 12px}
    #metrics .stats b{font-size:18px}
    #tools .buttons button{flex:1}
    #tools .buttons{flex-basis:100%}
    #tools .buttons button{padding-inline:6px}
  }`);
document.head.append(learningStyle);
const search=$('search'),scope=pick('scope',[],'试点项目'),statusFilter=pick('status',[],'处理状态');
const riskFilter=pick('risk',[['','全部风险'],['高','高风险'],['中','中风险'],['低','低风险']],'风险等级');
const tabs=div('buttons'),win=div(),report=div('card'),layout=$('list').parentElement;
$('tools').prepend(tabs);$('metrics').before(win);layout.after(report);
report.style.marginBottom='30px';report.hidden=true;
const names={tasks:'工作记录',issues:'问题中心',weekly:'周报'};
const selected={tasks:'',issues:''};
let data,view='tasks',taskMap,issueMap;
const localTime=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',
  hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
const stamp=t=>Number.isFinite(t)?localTime.format(t*1000):'时间未知';
const meta=(...items)=>div('meta',items.filter(x=>x!=null&&x!=='').join(' · '));
const muted=s=>div('muted',s);
const heading=s=>node('h2','',s);
const riskTag=x=>tag(x+'风险',x==='高'?'bad':x==='中'?'warn':'');
const verdict=t=>t.review?.verdict||'未复核';
const decided=t=>['有问题','无问题'].includes(verdict(t));
const openIssue=i=>!['误报','关闭'].includes(i.state);
const info=pairs=>grid(['核对项','任务时记录'],pairs.map(([k,v])=>[k,v??'未知']));
for(const [key,label] of Object.entries(names)){
  const b=btn(label,()=>switchView(key));b.id='view-'+key;tabs.append(b)
}
scope.onchange=search.oninput=statusFilter.onchange=riskFilter.onchange=()=>renderList();
function switchView(next,id){
  view=next;if(id)selected[next]=id;
  scope.value=riskFilter.value=search.value=statusFilter.value='';
  draw();if(id)focusDetail()
}
function draw(){
  if(!data)return;
  const w=data.weekly,o=data.window,weekly=view==='weekly';
  for(const b of tabs.children){
    const active=b.id==='view-'+view;
    b.className=active?'primary':'';b.setAttribute('aria-pressed',String(active));b.disabled=false
  }
  win.replaceChildren(line(tag(data.paused?'已暂停采集':o?'最近完整扫描':'尚无完整扫描',data.paused||!o?'warn':'ok'),
    o?meta(stamp(o.start)+' 至 '+stamp(o.end),'北京时间',o.threads+' 个对话',o.turns+' 轮',o.events+' 条事件'):muted('请等待首次完整扫描，再判断覆盖情况。')));
  if(data.candidate_warning)win.append(div('notice',data.candidate_warning));
  if(data.warning)win.append(div('notice',data.warning));
  if(data.incomplete_successes)win.append(div('notice',
    data.incomplete_successes+' 条历史经验缺少验证依据或适用条件。可在工作记录中筛选“经验待核”。'));
  if(!token)win.append(div('notice','以下为上一次读取的结果，刷新成功后可继续操作。'));
  win.style.marginBottom='12px';
  const active=data.issues.filter(openIssue),due=new Set([...w.sample,...w.required].filter(k=>taskMap.has(k)&&!decided(taskMap.get(k))));
  $('metrics').replaceChildren(tiles({'累计工作记录':data.tasks.length,'在办问题':active.length,'在办高风险':active.filter(i=>i.risk==='高').length,'近七日待复核':due.size},'stats'));
  layout.hidden=weekly;report.hidden=!weekly;
  scope.hidden=search.hidden=statusFilter.hidden=weekly;riskFilter.hidden=view!=='issues';
  if(weekly){drawWeekly(w);return}
  const tasks=view==='tasks';
  fill(scope,[['','全部试点'],...data.scopes.map(s=>[s,s])]);
  fill(statusFilter,tasks?[['','全部任务'],['due','近七日待复核'],['required','近七日必查'],['sample','近七日随机抽查'],['pending','未复核或待核'],['done','已判定'],['success','成功经验'],['incomplete','经验待核']]
    :[['','全部状态'],['open','在办'],...[...new Set(data.issues.map(i=>i.state))].map(s=>[s,s])]);
  search.placeholder=tasks?'搜索任务、主题或证据':'搜索主题、初判或建议';
  renderList()
}
function missingDetails(e){
  if(e.type!=='成功经验')return '';
  return [!e.evidence&&'验证依据',!e.conditions&&'适用条件'].filter(Boolean).join('和')
}
function taskMarks(t){
  const w=data.weekly,a=[tag(verdict(t),decided(t)?verdict(t)==='有问题'?'bad':'ok':'warn')];
  if(w.required.includes(t.id))a.push(tag('必查','warn'));
  if(w.sample.includes(t.id))a.push(tag('抽查'));
  if(t.events.some(missingDetails))a.push(tag('经验待核','warn'));
  return line(...a)
}
function issueMarks(i){
  const marks=[riskTag(i.risk),tag(i.state)];
  marks.push(tag('近30天 '+i.recent+' 个任务'));
  if(i.reopened)marks.push(tag('再次出现','warn'));
  return line(...marks)
}
function renderList(){
  if(!data||view==='weekly')return;
  const q=search.value.trim().toLowerCase(),filter=statusFilter.value,w=data.weekly,tasks=view==='tasks';
  const items=data[view].filter(r=>{
    if(scope.value&&r.scope!==scope.value)return false;
    if(q&&!JSON.stringify(r).toLowerCase().includes(q))return false;
    if(!tasks)return (!riskFilter.value||r.risk===riskFilter.value)&&(!filter||(filter==='open'?openIssue(r):r.state===filter));
    if(filter==='due')return !decided(r)&&(w.sample.includes(r.id)||w.required.includes(r.id));
    if(filter==='required'||filter==='sample')return w[filter].includes(r.id);
    if(filter==='pending')return !decided(r);
    if(filter==='done')return decided(r);
    if(filter==='success')return r.events.some(e=>e.type==='成功经验'&&!missingDetails(e));
    if(filter==='incomplete')return r.events.some(missingDetails);
    return true
  });
  const list=$('list'),p=$('detail');
  list.replaceChildren();p.replaceChildren();
  if(!items.length){
    list.append(div('empty',data[view].length?'没有匹配项':tasks?'暂无工作记录':'暂无问题线索'));
    p.append(div('empty',data[view].length?'请调整项目、搜索词或状态。':tasks?'完成扫描后，任务和后续反馈将按来源归并显示。':'没有线索不代表没有问题，请在周报抽查未告警任务。'));
    return
  }
  function choose(r){
    selected[view]=r.id;
    items.forEach((row,n)=>list.children[n].setAttribute('aria-pressed',String(row===r)));
    p.replaceChildren();if(tasks)showTask(p,r);else showIssue(p,r)
  }
  for(const r of items){
    const button=btn('',()=>{choose(r);focusDetail()},'row');
    button.append(tasks?taskMarks(r):issueMarks(r),node('b','',tasks?r.title:r.topic),meta(r.scope,tasks?r.kind:r.category),meta(stamp(tasks?r.end:r.last)));
    list.append(button)
  }
  choose(items.find(r=>r.id===selected[view])||items[0]);
  const active=list.querySelector('[aria-pressed="true"]');
  if(active.offsetTop<list.scrollTop||active.offsetTop+active.offsetHeight>list.scrollTop+list.clientHeight)list.scrollTop=active.offsetTop
}
function actionButton(label,fn,cls='primary'){
  const b=btn(label,fn,cls);b.disabled=!token;return b
}
function historyPanel(rows){
  const panel=div();
  for(const h of [...rows].reverse()){
    const step=div('block');
    step.append(line(tag(h.state||h.verdict),meta(h.reviewer,stamp(h.at))),pre(h.note));
    if(h.verdict)step.append(meta('首答'+h.first,h.minutes==null?'用时未知':h.minutes+' 分钟'));
    panel.append(step)
  }
  return fold('查看全部记录（'+rows.length+'）',panel)
}
function eventPanel(e,blind=false){
  const d=div('block');
  const missing=missingDetails(e);
  d.append(line(missing?tag('经验待核','warn'):tag(e.type),meta(stamp(e.at),e.role)),pre(e.summary));
  if(missing)d.append(muted('原记录缺少'+missing+'，请核实后再复用。'));
  if(e.conditions)d.append(muted('适用条件　'+e.conditions));
  if(e.evidence)d.append(div('pre','依据　'+e.evidence));
  if(e.counter)d.append(div('pre','反证　'+e.counter));
  if(!blind&&e.signals?.length)d.append(line(...e.signals.map(s=>tag(s,'warn'))));
  d.append(fold('来源、引用与版本',info([
    ['来源对话',e.thread_id],['轮次',e.turn_id],['交付标识',e.part],['检索命中',e.hit],['打开原文',e.opened],
    ['实际引用',e.cited],['条件核对',e.checked],['模型',e.model],['技能指纹',e.skill_hash],['秒数',e.seconds],['调用次数',e.calls]
  ])));
  return d
}
function showTask(p,t){
  const review=t.review;
  p.append(line(tag(t.scope),tag(t.kind),meta(stamp(t.start)+' 至 '+stamp(t.end))),heading(t.title),muted(t.topic),
    tiles({'首答':review?.first||'未知','反馈结果':t.outcome,'纠正次数':t.corrections??'未知','复核结论':verdict(t)}),
    line(t.outcome==='撤回'?tag('已撤回'):actionButton('复核任务',()=>reviewTask(t)),meta(t.candidate==null?'候选关联未知':t.candidate?'同轮有候选':'同轮未见候选',t.events.length+' 条事件','交付标识 '+t.part)));
  if(review)p.append(pre(review.note),meta(review.reviewer,stamp(review.at),review.minutes==null?'用时未知':review.minutes+' 分钟'));
  if(!review&&t.reviews.length)p.append(div('notice','复核之后又有新事件。历史结论保留，请按最新证据重新判断。'));
  if(t.reviews.length)p.append(historyPanel(t.reviews));
  const linked=data.issues.filter(i=>i.tasks.includes(t.id));
  if(linked.length)add(p,'关联问题',line(...linked.map(i=>btn(i.category+' · '+i.state,()=>switchView('issues',i.id)))));
  add(p,'交付与反馈',muted('按发生时间排列，北京时间。未记录的证据和调用信息保留未知。'),...t.events.map(e=>eventPanel(e)))
}
function showIssue(p,i){
  p.append(issueMarks(i),heading(i.topic),meta(i.scope,i.category,'最近出现 '+stamp(i.last)));
  if(i.allowed.length)p.append(actionButton('更新进展',()=>advance(i)));
  add(p,'系统初判',pre(i.reason));
  const evidence=div();
  for(const e of i.evidence||[]){
    const item=div('block');
    item.append(line(tag(e.type),meta(stamp(e.at),...(e.signals||[]))),pre(e.summary));
    if(e.source)item.append(muted('依据　'+e.source));
    item.append(meta('轮次 '+e.turn_id));evidence.append(item)
  }
  if(evidence.childElementCount)add(p,'线索来源',evidence);
  add(p,'反证与待核条件',pre(i.counter));
  add(p,'建议动作',pre(i.action));
  const related=div('buttons');
  for(const id of i.tasks){
    const t=taskMap.get(id);
    if(t)related.append(btn(t.title+' · '+stamp(t.start),()=>switchView('tasks',id)))
  }
  add(p,'关联任务（'+i.tasks.length+'）',related);
  if(i.history.length)add(p,'处理记录',historyPanel(i.history))
}
function reviewFields(){
  return [field('reviewer','复核人',0,32),field('note','依据与理由（脱敏，最多 240 字）',3,240)]
}
function reviewTask(t,blind=false){
  const fields=[];
  if(blind)fields.push(node('h3','',t.title),meta(t.scope,t.kind,t.topic),...t.events.map(e=>eventPanel(e,true)));
  const verdictField=choice('verdict','复核结论',['待核','有问题','无问题']);
  const firstField=choice('first','首答是否通过',['未知','通过','未通过']);
  const first=firstField.querySelector('select');
  verdictField.querySelector('select').onchange=e=>{
    first.disabled=e.target.value==='待核';if(first.disabled)first.value='未知'
  };
  first.disabled=true;
  const minutes=field('minutes','本次复核分钟数（未知留空）',0,6,false);
  Object.assign(minutes.querySelector('input'),{type:'number',min:'0',max:'100000',step:'1'});
  fields.push(verdictField,firstField,minutes,...reviewFields());
  openForm(blind?'独立抽查':'复核任务','保存复核',fields,async d=>{
    await api('/api/change',{...d,op:'learn_review',task:t.id,version:t.version,first:d.first||'未知',minutes:d.minutes===''?null:Number(d.minutes)});
    return '已追加任务复核。'
  })
}
function advance(i){
  const state=choice('state','下一状态',[['','请选择'],...i.allowed]);
  state.querySelector('select').required=true;
  openForm('更新进展','保存进展',[node('h3','',i.topic),meta(i.scope,i.category,i.state),state,...reviewFields()],async d=>{
    await api('/api/change',{...d,op:'learn_issue',issue:i.id,version:i.version});
    return '已记录问题进展。'
  })
}
function drawWeekly(w){
  report.replaceChildren(heading('近七日工作周报'),meta(stamp(w.start)+' 至 '+stamp(w.end),'北京时间','按任务开始时间统计','全部试点'));
  report.append(tiles({'任务数':w.total,'待判定':w.unknown,'复核用时':w.minutes==null?'未知':w.minutes+' 分钟','有计时的复核':w.timed}));
  if(!w.total)report.append(muted('本期暂无可评价任务。'));
  const random=div(),required=div();
  for(const [panel,ids] of [[random,w.sample],[required,w.required]]){
    for(const id of ids){
      const t=taskMap.get(id);if(!t)continue;
      const row=div('spread block');
      row.append(line(node('b','',t.title),meta(t.scope,t.kind,stamp(t.start))),
        line(tag(decided(t)?'已判定':'待复核'),panel===random?actionButton('独立抽查',()=>reviewTask(t,true),''):btn('核对任务',()=>switchView('tasks',t.id))));
      panel.append(row)
    }
  }
  if(w.sample.length)add(report,'随机抽查（'+w.sample.length+'）',muted('独立抽查只提供工作事件，隐藏系统初判和已有评分。'),random);
  if(w.required.length)add(report,'必查任务（'+w.required.length+'）',muted('其中 '+(w.carryover?.length||0)+' 件是本周收到反馈的往期任务，不计入本周新任务分母。与抽查重叠只复核一次。'),required);
  add(report,'复核指标',grid(['指标','结果','口径'],w.metrics.map(m=>[m.label,m.den&&m.num!=null?
    m.num+' / '+m.den+'（'+(100*m.num/m.den).toFixed(1)+'%）':'无可评价样本',m.hint])));
  if(w.strata?.length)add(report,'随机抽查分层',grid(['项目','类型','风险','同轮候选','任务','抽查','已判定','真问题','漏报'],
    w.strata.map(s=>[s.scope,s.kind,s.risk,s.candidate==null?'未知':s.candidate?'有':'无',s.total,s.sampled,s.reviewed,s.problems,s.missed])));
  const top=div();
  for(const id of w.top){
    const i=issueMap.get(id);if(!i)continue;
    const row=div('block');
    row.append(line(issueMarks(i),node('b','',i.topic),meta(i.scope,i.category)),pre(i.reason),muted(i.action),btn('查看问题',()=>switchView('issues',id)));
    top.append(row)
  }
  add(report,'建议优先核实',top.childElementCount?top:muted('本期暂无优先事项。'))
}
async function reload(){
  try{
    data=await api('/api/learning');
  }catch(err){
    if(!data)throw err;
    token='';message('刷新失败。'+err.message)
  }
  taskMap=new Map(data.tasks.map(t=>[t.id,t]));issueMap=new Map(data.issues.map(i=>[i.id,i]));
  draw()
}
