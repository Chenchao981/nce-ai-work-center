title('错误复测','查看规则和技能变化带来的影响，核对每个反例、变体和正常对照。','按编号、标题或项目查找');
const statuses=['失败','证据不足','未运行','通过'];
const kinds={original:'原始反例',variant:'独立变体',normal:'正常对照'};
const historyPick=pick('runs',[],'查看批次');
const filter=pick('filter',[['','全部结果'],...statuses.map(v=>[v,v]),['impact','待复测'],['drafts','案例草稿']],'筛选');
const runButton=btn('复测变更',()=>run(true),'primary');
const summary=div('muted');
$('tools').before(summary);
$('controls').append(btn('新建草稿',()=>editDraft()),btn('完整复测',()=>run(false)),runButton);
let db,batch,selected,serial=0;
const tone=s=>s==='失败'?'bad':s==='通过'?'ok':'warn';
const note=(label,v)=>div('pre',label+'　'+(v??'—'));
function dropdown(name,label,values,current){
  const el=node('select');el.name=name;el.required=true;fill(el,values);
  if(current)el.value=current;
  const l=node('label','',label);l.append(el);return l
}
function run(changed_only){
  const cases=changed_only?db.cases.filter(i=>db.impact.includes(i.id)):db.cases;
  const local=cases.filter(i=>i.mode==='本地校验').length;
  const fields=[pre('本地校验 '+local+' 项，隔离盲评 '+(cases.length-local)+' 项。只运行本地合成样本，需独立评审的题目留空。'),
    div('muted','本次计划　'+cases.map(c=>c.id).join('、'))];
  openForm(changed_only?'复测受影响的用例':'重新执行全部用例','开始复测',fields,async()=>{
    const res=await api('/api/change',{op:'run_regression',changed_only});
    reset();
    return res.id?'批次 R'+res.id+' 已记录，旧批次可在下拉菜单回看。':'检查时已无变更。';
  });
}
function reset(mode='',id=null){
  filter.value=mode;selected=id;$('search').value='';historyPick.value='';
}
function assess(r){
  const id=batch.id;
  const options=[['','请选择'],['no','未通过'],['yes','通过']];
  const extra=fold('可选 · 原版作答及用时',field('original','原版实际作答',3,2000,false),
      dropdown('original_passed','原版判定',[['unknown','未执行'],...options.slice(1)]),
      field('elapsed_ms','实测耗时（毫秒）',0,15,false));
  openForm('登记独立盲评 · '+r.id,'追加结果',[
    div('notice','确认作答者未看到判据。请使用脱敏摘要，登记后保留原批次。'),pre(r.input),note('预期',r.expected),
    field('actual','本轮实际作答',4,2000),field('reviewer','独立评审者',0,80),field('evidence','复核依据与差异',3),
    dropdown('passed','复核结论',options),extra
  ],async d=>{
    const res=await api('/api/change',{op:'assess',run_id:id,case_id:r.id,...d,passed:d.passed==='yes',
      original_passed:d.original_passed==='unknown'?null:d.original_passed==='yes',elapsed_ms:d.elapsed_ms?Number(d.elapsed_ms):null});
    reset('',r.id);
    return '已追加至 R'+res.id+'，原批次 R'+id+' 保留。';
  })
}
function editDraft(old={}){
  const input=(key,label,rows=0,required=false,val=old[key])=>{
    const l=field(key,label,rows,rows?600:80,required);
    const f=l.lastChild;f.value=val??'';
    if(old.id&&val&&(['thread_id','turn_id'].includes(key)||key==='record_id'&&old.decision_id))f.readOnly=true;
    return l
  };
  const levels=['高','中','低'];if(old.decision_id)levels.push('待评估');
  const fields=[div('notice','仅填最小脱敏样本。草稿不参与评分，业务判据须另行确认。'),
    dropdown('scope','项目',(old.id?[old.scope]:db.projects).map(s=>[s,s]),old.scope),
    input('phenomenon','问题现象',2,true),
    dropdown('severity','严重程度',[['','请选择'],...levels.map(v=>[v,v])],old.severity),
    input('actor','本次操作人',0,true,''),input('reason','原因',2),input('conditions','适用条件',2),
    input('basis','正确依据',2),input('output','受影响输出',2),
    input('record_id','正式编号（仅数字）'),input('thread_id','原始线程 UUID'),input('turn_id','原始轮次 UUID')];
  for(const [k,label] of Object.entries(kinds)){
    fields.push(fold(label,...['input','expected'].map(key=>input(k+key,key==='input'?'输入':'预期',3,false,old.samples?.[k][key]))));
  }
  openForm(old.id?'修订草稿 G'+old.id:'新建案例草稿','保存草稿',fields,async d=>{
    const samples={};
    for(const k of Object.keys(kinds)){
      samples[k]={input:d[k+'input'],expected:d[k+'expected']};delete d[k+'input'];delete d[k+'expected'];
    }
    if(d.record_id&&!/^[1-9]\d*$/.test(d.record_id))throw Error('请输入有效的正式编号');
    const res=await api('/api/change',{...d,record_id:d.record_id?Number(d.record_id):null,samples,
      op:old.id?'revise_draft':'create_draft',id:old.id});
    reset('drafts',res.id);return '草稿 G'+res.id+' 已保存 · '+res.state;
  })
}
function showDraft(p,r){
  p.append(line(tag('G'+r.id),tag(r.state,'warn'),div('meta',r.scope+' · '+r.created_at+' · v'+r.version)),node('h2','',r.phenomenon));
  if(r.current)p.append(btn('修订草稿',()=>editDraft(r)));
  if(r.missing.length)p.append(div('notice','待补　'+r.missing.join('、')));
  if(r.conflict_id){
    const link=node('a','','查看裁决 D'+r.conflict_id);link.href='/conflicts#D'+r.conflict_id;p.append(link);
  }
  add(p,'依据与范围',note('正式记录',r.record_id?'#'+r.record_id+' v'+r.record_version:'未关联'),
    note('原因',r.reason||'待核实'),note('条件',r.conditions),note('正确依据',r.basis),note('输出',r.output),
    note('严重程度',r.severity),note('操作人',r.actor),note('来源',[r.thread_id,r.turn_id].filter(Boolean).join(' / ')||'未提供'));
  for(const [k,label] of Object.entries(kinds))p.append(fold(label,note('输入',r.samples[k].input),note('预期',r.samples[k].expected)));
  for(let prev=db.drafts.find(d=>d.id===r.previous_id);prev;prev=db.drafts.find(d=>d.id===prev.previous_id)){
    const v=prev;p.append(btn('查看 G'+v.id+' · v'+v.version,()=>{p.replaceChildren();showDraft(p,v)}));
  }
}
function readable(v){
  if(!v||!['[','{'].includes(v[0]))return pre(v||'未执行');
  try{
    const data=JSON.parse(v);
    if(Array.isArray(data)&&data[0]?.步骤){
      const block=div('');
      data.forEach((plan,i)=>{
        const name='箱 '+(i+1)+' · ';
        if(!plan.步骤){block.append(pre(name+plan));return}
        block.append(fold(name+plan.业务签+' 张业务签 · '+plan.隔离签+' 张隔离签',
          ...plan.步骤.map(([step,qty,outer,inner,bag,sep])=>pre(step+' '+qty+' PCS　外箱 '+outer+'　内盒 '+inner+'　袋 '+bag+'　隔离 '+sep))));
      });
      return block;
    }
    if(v.length>240)return fold('展开结构化明细',pre(data));
  }catch{}
  return pre(v)
}
function showCase(p,r){
  p.append(line(tag(r.id),tag(r.status||'待复测',tone(r.status)),div('meta',r.scope+' · '+r.mode)),node('h2','',r.title));
  if(r.reason||r.gap)p.append(div(r.status==='通过'?'muted':'notice',r.reason||r.gap));
  if(r.status==='未运行'&&r.mode==='隔离盲评'){
    p.append(fold('仅供作答的题面',pre(r.input),div('meta',r.input_hash)));
    if(!db.runs.some(a=>a.parent_id===batch.id))p.append(btn('登记盲评',()=>assess(r),'primary'));
    else p.append(div('muted','该批次已有续评，请选择后续批次。'));
  }
  if(r.evidence)add(p,'独立评审 · '+r.reviewer,pre(r.evidence));
  add(p,'样本输入',readable(r.input),div('meta','核对　'+r.output));
  const cols=div('pair');
  for(const [label,v] of [[r.original_type==='模拟旧错'?'模拟旧逻辑':'原版',r.original],['本轮实际',r.actual]]){
    const box=div('card');box.append(node('b','',label),readable(v));cols.append(box)
  }
  p.append(cols);
  add(p,'预期',readable(r.expected));
  if(r.observations?.length)p.append(fold('逐行核对',...r.observations.map(pre)));
  if(r.diffs?.length)add(p,'差异',...r.diffs.map(s=>div('notice',s)));
  const time=r.elapsed_ms==null?'未计时':r.elapsed_ms+' ms';
  add(p,'依据与版本',div('muted',[r.rule_version,r.skill,time].join(' · ')),pre(r.basis),
      fold('查看指纹和基线',...Object.entries({基线:r.baseline,输入:r.input_hash,规则:r.rule_hash,
        技能:r.skill_hash,模板:r.template_hash,程序:r.engine_hash}).map(([k,v])=>note(k,v||'无'))));
}
function render(){
  const drafts=filter.value==='drafts',impact=filter.value==='impact',query=$('search').value.trim().toLowerCase();
  const rows=drafts?db.drafts.filter(d=>d.current):impact?db.cases.filter(c=>db.impact.includes(c.id)):
    (batch?.results||db.cases).filter(c=>!filter.value||filter.value===c.status);
  const visible=rows.filter(r=>[drafts?'G'+r.id:r.id,r.title,r.phenomenon,r.scope,r.skill].join(' ').toLowerCase().includes(query));
  const current=visible.find(r=>r.id===selected)||visible[0];
  selected=current?.id;
  const p=$('detail'),list=$('list');
  const prevY=list.scrollTop;
  p.replaceChildren();list.replaceChildren();
  for(const r of visible){
    const state=drafts?r.state:r.status||'待复测';
    const b=btn('',()=>{selected=r.id;render();focusDetail()},'row');
    b.setAttribute('aria-pressed',String(current===r));
    b.append(line(node('b','',drafts?'G'+r.id:r.id),tag(state,tone(state))),
      div('',drafts?r.phenomenon:r.title),div('meta',r.scope+' · '+(drafts?'v'+r.version:r.mode)));
    list.append(b);
  }
  if(!current){list.append(div('empty','暂无匹配项'));p.append(div('empty',drafts?'已裁决的争议将在这里生成草稿，也可以手动新建。':'请调整筛选条件或查看其他批次。'));return}
  list.scrollTop=prevY;
  const btnTop=list.querySelector('[aria-pressed=true]');
  if(btnTop.offsetTop<prevY||btnTop.offsetTop+btnTop.offsetHeight>prevY+list.clientHeight)list.scrollTop=btnTop.offsetTop;
  if(drafts)showDraft(p,current);else showCase(p,current);
}
function displayBatch(){
  const m=batch?.metrics;
  const stats=$('metrics');stats.replaceChildren();stats.className='stats';
  const values={'已判定 / 计划':m?m.executed+' / '+m.planned:'—','通过':m?.passed,'失败':m?.failed,'未运行':m?.skipped,'证据不足':m?.insufficient,'案例草稿':db.drafts.filter(d=>d.current).length};
  for(const [name,n] of Object.entries(values)){
    const b=btn('',()=>{filter.value=name==='案例草稿'?'drafts':statuses.includes(name)?name:'';$('search').value='';render()},'card');
    b.append(div('muted',name),node('b','',n??'—'));stats.append(b);
  }
  summary.replaceChildren();
  if(db.warning||db.paused)summary.append(div('notice',[db.warning,db.paused?'自动复测已暂停':''].filter(Boolean).join(' · ')));
  if(batch){
    summary.append(line(tag('R'+batch.id),div('meta',batch.environment+' · 本次处理 '+batch.elapsed_ms+' ms'),
      tag(m.blocked.length?'关键项待处理 '+m.blocked.length:'本批次全部通过',m.blocked.length?'warn':'ok')));
    const ratio=(a,b)=>b?a+'/'+b:'无可评样本';
    summary.append(fold('查看统计口径与待处理清单',pre(m.scope),
      note('模拟旧错复现',ratio(m.simulation_reproduced,m.simulation_executable)),
      note('真实旧版复现',ratio(m.reproduced,m.executable)),note('未见变体通过',ratio(m.unseen_passed,m.unseen_executed)),
      note('有对照证据的退化项',m.regressions.join('、')||'未发现'),note('未通过或待核',m.blocked.join('、')||'无'),
      note('触发变更',batch.changes.join('、')||'无')));
  }else summary.append(div('muted','尚无批次，点击完整复测可建立首轮记录。'));
  runButton.disabled=!db.impact.length;runButton.textContent='复测变更（'+db.impact.length+'）';render();
}
async function reload(){
  const ticket=++serial;
  const data=await api('/api/regression');
  if(ticket!==serial)return;
  db=data;
  fill(historyPick,db.runs.length?db.runs.map(r=>[r.id,'R'+r.id+' · '+r.created_at.slice(5,16).replace('T',' ')+' · '+r.trigger+' · '+r.metrics.planned+' 项']):[['','暂无批次']]);
  batch=db.latest;
  if(batch)historyPick.value=batch.id;
  if(!selected&&!filter.value&&batch?.metrics.failed)selected=batch.results.find(r=>r.status==='失败').id;
  displayBatch();
}
historyPick.onchange=async()=>{
  const ticket=++serial;
  try{
    const data=await api('/api/regression/run/'+historyPick.value);
    if(ticket!==serial)return;
    batch=data;filter.value='';$('search').value='';displayBatch();
  }catch(e){message(e.message);historyPick.value=batch?.id||''}
};
filter.onchange=()=>{$('search').value='';render()};
$('search').oninput=render;
