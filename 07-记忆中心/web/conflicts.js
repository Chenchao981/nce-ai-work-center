title('规则冲突','核对两份依据和适用条件。未决内容仅供复核。','按 D 编号、主题或正文查找');
const states={open:'待裁决',waiting:'待补证',resolved:'已裁决'};
const kinds={opposite:'同条件异文',conditional:'条件不同',historical:'旧版重现',insufficient:'条件不足'};
const actions={keep:'维持原结论',supplement:'补充依据',exception:'限定例外',replace:'替代原规则',wait:'待补证'};
const filter=pick('state',[['pending','全部未决'],...Object.entries(states),['all','全部状态']],'裁决状态');
const project=pick('project',[],'适用项目');
let all=[],selected=Number(location.hash.slice(2));
if(selected)filter.value='all';
function render(){
  const q=$('search').value.trim().normalize('NFKC').toLowerCase();
  const items=all.filter(r=>(!project.value||project.value===r.scope)&&
    (filter.value==='all'||(filter.value==='pending'?r.state!=='resolved':r.state===filter.value))&&
    (/^d\d+$/.test(q)?q==='d'+r.id:[r.topic,r.scope,r.left.title,r.left.body,r.right.title,r.right.body].join(' ').normalize('NFKC').toLowerCase().includes(q)));
  const active=items.find(r=>r.id===selected)||items[0];
  $('list').replaceChildren();
  for(const r of items){
    const entry=btn('',()=>{selected=r.id;render();focusDetail()},'row');
    entry.append(line(tag('D'+r.id),tag(states[r.state],r.state==='resolved'?'ok':'warn'),tag(kinds[r.kind]||r.kind)),
      node('b','',r.topic),div('meta',r.scope+' · '+r.layer));
    entry.setAttribute('aria-pressed',r===active);$('list').append(entry);
  }
  if(!items.length)$('list').append(div('empty','暂无匹配的冲突'));
  const panel=$('detail');panel.replaceChildren();
  if(active)showIssue(active,panel);
  else panel.append(div('empty','尚无待查看项。已处理的记录可切换至“已裁决”查询。'));
}
function side(x,label){
  const p=div('card');p.append(tag(label),node('h3','',x.title||x.topic),pre(x.body));
  const pairs=Object.entries(x.conditions||{});
  p.append(div('meta',pairs.length?pairs.map(([k,v])=>k+' · '+v).join('　'):'未单列适用条件'));
  add(p,'依据',pre(x.source),div('meta','事件日期 '+(x.event_date||'未记录')));
  if(x.source_state)p.append(tag('来源'+x.source_state));
  if(x.thread_id)p.append(fold('定位原对话',div('meta','线程 '+x.thread_id),div('meta','轮次 '+x.turn_id)));
  return p;
}
function showIssue(r,p){
  const left=r.state==='resolved'?r.record_id:(r.latest_id||r.record_id);
  p.append(line(tag('D'+r.id),tag(r.scope),tag(r.layer),tag(states[r.state],r.state==='resolved'?'ok':'warn')),
    node('h2','',r.topic));
  const notes=[...(r.differences||[]),...(r.missing||[]).map(x=>'需补充 '+x)];
  p.append(div('notice',(kinds[r.kind]||r.kind)+'　'+(notes.join(' · ')||'请核对原文、适用对象和有效期。')));
  const cols=div('pair');
  cols.append(side(r.left,left?'正式记录 #'+left:'原候选 C'+r.candidate_id),side(r.right,'新反馈'));
  p.append(cols);
  if(r.source_state&&r.source_state!=='无文件')p.append(div('muted','最新正式依据 · '+r.source_state));
  if(r.original&&r.original.body!==r.left.body)p.append(fold('登记争议时的原文',side(r.original,'最初依据')));
  if(r.history_id)p.append(div('muted','涉及历史记录 #'+r.history_id+'。历史内容不能直接恢复。'));
  const impact=[left?'涉及正式记录 #'+left:'涉及候选 C'+r.candidate_id,
    r.references?.length?'关联记忆 '+r.references.map(id=>'#'+id).join('、'):'无直接关联的后续记忆',
    r.tests?.length?'关联用例 '+r.tests.join('、'):'暂无已登记的关联用例'];
  add(p,'影响范围',div('muted',impact.join('　·　')));
  if(r.evidence?.length)p.append(fold('查看证据记录（'+r.evidence.length+' 条，来自 '+r.source_count+' 个轮次）',...r.evidence.map(v=>{
    const item=v.item||v;return div('pre',[item.source,item.body,item.thread_id,item.turn_id].filter(Boolean).join('\n'))
  })));
  if(r.actions?.length){
    const log=add(p,'裁决历史');
    for(const a of r.actions)log.append(line(tag(actions[a.action]||a.action),div('meta',a.at+' · '+a.actor+(a.record_id?' · #'+a.record_id:''))),pre(a.reason),pre([a.source,a.condition,a.exception_topic].filter(Boolean).join(' · ')));
  }
  if(r.state==='resolved')return;
  const group=div('buttons');
  for(const [key,label] of Object.entries(actions)){
    const b=btn(label,()=>decide(r,key),key==='wait'?'primary':'');
    if(key==='replace'&&!r.can_replace)b.disabled=true;
    if(key==='exception'&&(r.blocked_reason||['historical','insufficient'].includes(r.kind)))b.disabled=true;
    group.append(b);
  }
  const area=add(p,'人工裁决',group);
  if(r.blocked_reason)area.append(div('notice',r.blocked_reason));
}
function decide(r,key){
  const target=r.latest_id||r.record_id;
  const summary={
    keep:target?'保持正式版本不变，结束本项争议。':'保留原候选，仍需单独审核入库。',
    supplement:'登记补充证据，不替换原文。未正式入库的候选仍须审核。',
    exception:'新增一条范围明确的正式记忆，原主题不变。请核准新反馈和限定条件。',
    replace:target?'按新反馈追加正式版本，原版仅供追溯。':'采用新反馈并写入正式记忆。',
    wait:'保留双方依据和未决状态，暂停直接采用。'
  }[key];
  const hint=!target&&r.kind==='insufficient'&&['keep','supplement'].includes(key)?' 首次提议本身缺少条件时将关闭该条，补齐后需重新提议。':'';
  const fields=[div('notice',summary+hint),node('b','',r.scope+' · D'+r.id+' · '+r.topic),
    pre('原文　'+r.left.body),pre('新反馈　'+r.right.body),div('muted','依据　'+r.right.source)];
  if(key==='exception')fields.push(field('exception_topic','独立例外主题',0,120),field('condition','适用条件',2,240));
  if(key==='supplement')fields.push(field('source','新增依据及定位',2,300));
  fields.push(field('actor','操作人',0,80),field('reason',key==='wait'?'待补材料与原因':'裁决理由',2));
  openForm(actions[key],'确认'+actions[key],fields,async data=>{
    const res=await api('/api/change',{op:'resolve_conflict',id:r.id,ticket:r.ticket,decision:key,...data});
    selected=r.id;filter.value='all';
    return 'D'+r.id+' 已登记'+actions[key]+(res.id?' · 正式记录 #'+res.id:'')+(res.warning?' · '+res.warning:'');
  });
}
async function reload(){
  const data=await api('/api/conflicts');all=data.items;
  fill(project,[['','全部项目'],...[...new Set(all.map(r=>r.scope))].map(v=>[v,v])]);
  $('metrics').replaceChildren(...Object.entries(states).map(([key,name])=>{
    const box=div('card');box.append(div('muted',name),node('b','',all.filter(x=>x.state===key).length));return box
  }));$('metrics').className='stats';render();
}
filter.onchange=project.onchange=$('search').oninput=render;
