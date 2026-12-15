title('专家能力','按角色查看已核工作、历史题库与试验。未评分和未记录的指标留空。','查角色、技能或试验');
let db,selected='B',stamp=0;
const mode=pick('mode',[['roles','角色看板'],['trials','A/B 试验']],'查看内容');
const statuses=['生产反馈','原题','变体','对照'];
const yesno=[['','未知'],['1','是'],['0','否']];
const action=(op,d)=>api('/api/change',{op,...d});
const short=v=>v?v.slice(0,12):'未读取';
const count=(n,d)=>d?String(n??0)+' / '+d:'—';
const ratio=m=>count(m.passed,m.scored);
const roleName=id=>db.roles.find(r=>r.role===id)?.name||id;
const metric=m=>tiles({'通过 / 已评':ratio(m),'首答通过 / 有记录':count(m.first_pass,m.first_samples),'重大错误':m.scored?m.critical:null,'缺测':m.missing,
  '纠正次数':m.corrections,'耗时中位数（秒）':m.seconds_median,'P95（秒）':m.seconds_p95,
  '调用次数':m.calls,'返回失败':m.total?m.failed:null,'复核用时（秒）':m.review_seconds});
function record(r){
  const fields=[div('notice','只登记已核实的工作摘要，不附原始业务数据。未核实的时间、纠正次数等请留空。'),
    field('actor','复核人',0,80),choice('scope','项目',[...db.projects,'新洁能']),
    field('family','任务主题',0,100),choice('kind','场景',statuses),
    choice('status','执行状态',['已返回','失败','未测']),choice('score','评审结果',[['','未评分'],['2','通过'],['1','不完整'],['0','错误']]),
    choice('critical','重大错误',[['0','否'],['1','是']]),choice('cause','归因',['待查','工作方法','资料错误','检索遗漏','程序缺陷','调度','无']),
    field('issue','问题摘要',2,400,false),field('evidence','复核依据与定位',2,500)];
  if(r.role==='S')fields.push(field('should_call','应调用的专家',0,90,false),field('actual_call','实际调用的专家',0,90,false),
    choice('returned','专家已返回',yesno),choice('included','关键意见已采纳',yesno));
  fields.push(fold('可选 · 试验环境和用量',
    ...Object.entries({model:'模型',reasoning:'推理配置',materials:'允许的资料',corrections:'纠正轮次',seconds:'处理秒数',calls:'调用次数',review_seconds:'复核秒数'})
    .map(([key,label])=>field(key,label,0,100,false))));
  openForm('登记工作 · '+r.name,'保存复核记录',fields,async d=>{
    for(const k of ['corrections','seconds','review_seconds','calls','score']){
      if(d[k]&&!/^\d+(\.\d+)?$/.test(d[k]))throw Error('请使用非负数字或留空');
      d[k]=d[k]===''?null:Number(d[k])
    }
    for(const k of ['returned','included','critical'])if(k in d)d[k]=d[k]===''?null:d[k]==='1';
    for(const k of ['model','reasoning','materials'])if(!d[k])delete d[k];
    const res=await action('expert_record',{role:r.role,...d});return '已保存工作记录 '+res.id;
  });
}
function createTrial(role='B',rule='',evidence=''){
  const extra=field('rule','只增加一项工作方法',3,500);extra.lastChild.value=rule;
  const basis=field('evidence','依据及问题定位',2,500);basis.lastChild.value=evidence;
  const questions=field('questions','试题 · 每行一题，字段间用 | 分隔',6,22000);
  questions.lastChild.placeholder='题号 | 主题 | 变体 | 题面 | 独立评分标准';
  const repeats=field('repeats','每组每题作答轮次',0,2);repeats.lastChild.value='3';
  const fields=[div('notice','冻结题目与判据后，在隔离会话分别作答。不会付费调用模型或替换已安装技能。'),
    choice('role','角色',db.roles.map(r=>[r.role,r.name]),role),field('title','试验名称',0,100),field('actor','创建人',0,80),
    field('reason','改进目标',2),basis,extra,field('model','模型',0,100),field('reasoning','推理配置',0,100),
    field('materials','允许资料',2),field('permissions','允许操作',2),repeats,questions,
    div('muted','场景可选原题、变体、对照、生产反馈。每题独占一行，题号唯一。')];
  openForm('建立隔离 A/B 试验','冻结题单',fields,async d=>{
    d.repeats=Number(d.repeats);
    d.questions=d.questions.trim().split(/\r?\n/).map((s,i)=>{
      const a=s.split('|').map(v=>v.trim());
      if(a.length!==5||a.includes(''))throw Error('第 '+(i+1)+' 行请填写全部五个字段');
      const [id,family,kind,prompt,rubric]=a;return {id,family,kind,prompt,rubric}
    });
    const res=await action('expert_trial',d);selected=res.id;mode.value='trials';$('search').value='';
    return '已建试验 E'+res.id+'，可导出作答包。';
  });
}
async function take(t,blind){
  try{
    const {rows}=await action(blind?'expert_blind':'expert_packet',{id:t.id});
    const name='E'+t.id+(blind?'-匿名评分':'-隔离作答')+'.json';
    const data=rows.map(r=>blind?{token:r.token,prompt:r.prompt,answer:r.answer,rubric:r.rubric,score:null,critical:false,evidence:''}:
      {token:r.token,skill:r.skill,prompt:r.prompt,answer:'',seconds:null,calls:null});
    const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
    const a=node('a');a.download=name;a.href=url;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
    message('已导出 '+data.length+' 份'+(blind?'匿名答卷。请单独交给复核人。':'题面。每次仅向独立会话提供一份技能及对应题目。'),'ok')
  }catch(e){message(e.message)}
}
function enter(t,grade){
  const input=field('rows','填写后的 JSON 数组',8,180000);
  input.lastChild.placeholder=grade?'[{"token":"…","score":2,"critical":false,"evidence":"…"}]':'[{"token":"…","answer":"…"}]';
  const file=node('input');file.type='file';file.accept='.json';
  file.onchange=async()=>{if(file.files[0])input.lastChild.value=await file.files[0].text()};
  const fields=[div('muted','可分批导入，每行沿用导出包的匿名码。只保存脱敏摘要，已保存的结果不会被覆盖。'),file,input];
  if(grade)fields.unshift(field('reviewer','独立复核人',0,80));
  openForm(grade?'录入独立盲评':'录入隔离答卷','追加记录',fields,async d=>{
    const raw=JSON.parse(d.rows);
    if(!Array.isArray(raw))throw Error('需要 JSON 数组');
    const rows=raw.map(r=>grade?{token:r.token,score:r.score,critical:r.critical,evidence:r.evidence}:
      {token:r.token,answer:r.answer,seconds:r.seconds??null,calls:r.calls??null});
    await action(grade?'expert_scores':'expert_answers',{id:t.id,reviewer:d.reviewer,rows});
    return '已追加 '+rows.length+' 条记录。'
  })
}
function showRole(p,r){
  const old=db.context.prior[r.role];
  p.append(line(tag(r.skill),div('meta','安装指纹 '+short(r.skill_hash))),node('h2','',r.name),
    line(btn('登记工作',()=>record(r),'primary'),btn('发起 A/B',()=>createTrial(r.role))));
  const trials=db.trials.filter(t=>t.role===r.role);
  if(trials.length){
    const box=add(p,'技能试验');
    for(const t of trials)box.append(btn('E'+t.id+' · '+t.title+' · '+t.decision,()=>{selected=t.id;mode.value='trials';$('search').value='';render()}))
  }
  if(old)add(p,'首轮历史题库',line(tag(old.points+' / '+old.max_tested_points+' 分','ok'),div('meta',old.tested+' 道 · 需改进 '+(old.gaps.join('、')||'无'))),
    div('muted','2026-12-14 · 已知题 AI 评审，未设置技能对照。'));
  const gaps=db.context.gaps.filter(g=>g.skill===r.skill);
  if(gaps.length){
    const gap=add(p,'相关复测缺项',div('muted','按关联技能定位，不计入该角色的工作分数。'));
    for(const g of gaps)gap.append(fold('R'+g.run+' · '+g.id+' '+g.title,pre(g.evidence),pre('预期　'+g.expected)));
    gap.append(btn('据此拟试验',()=>createTrial(r.role,'',gaps.map(g=>'R'+g.run+' '+g.id).join('、'))));
  }
  for(const s of r.suggestions){
    const suggestion=add(p,s.family+' · '+s.cause+' '+s.count+' 次',pre(s.rule||s.action),div('muted',s.projects.join('、')),
      fold('查看问题与依据',...s.examples.map(pre),...s.evidence.map(pre)));
    if(s.rule)suggestion.append(div('muted',s.rollback),btn('用建议做对照',()=>createTrial(r.role,s.rule,s.evidence.join('、').slice(0,470))));
  }
  const work=add(p,'工作复核 · '+r.metrics.total+' 条',r.metrics.total?metric(r.metrics):div('muted','暂无已登记工作。未被追问不计为通过。'));
  if(r.role==='S'&&r.metrics.total){
    const m=r.metrics;
    work.append(tiles({'调度匹配':count(m.matched,m.dispatch_samples),'完成回传':count(m.returned,m.return_samples),'意见采纳':count(m.included,m.include_samples)}));
  }
  if(r.versions?.length)work.append(fold('按模型与技能版本拆分',grid(['模型','配置','版本','通过 / 已评'],r.versions.map(v=>[v.model,v.reasoning,short(v.skill_hash),ratio(v.metrics)]))));
  if(r.metrics.time_samples)work.append(fold('实测处理时间（秒）',pre(r.metrics.seconds.join('、'))));
  for(const w of r.records){
    const info=[w.actor,w.scope,w.kind,w.model,w.reasoning,w.materials,w.created_at].filter(Boolean);
    if(r.role==='S')info.push('应调 '+(w.should_call||'—'),'实调 '+(w.actual_call||'—'),'返回 '+(w.returned??'—'),'采纳 '+(w.included??'—'));
    work.append(fold(w.family+' · '+(w.score==null?'未评分':w.score+'/2')+' · '+w.status,div('meta',info.join(' · ')),pre(w.issue),pre(w.evidence)));
  }
  const match=v=>v==null?'未核对':v?'一致':'待复核';
  add(p,'技能版本',line(tag('模板 '+match(r.template_match)),tag('安装快照 '+match(r.snapshot_match))),...Object.entries({'本机安装':r.skill_hash,'仓库模板':r.template_hash,'安装快照':r.snapshot_hash}).map(([k,v])=>div('muted',k+'　'+(v||'未读取'))));
}
async function showTrial(p,t,ticket){
  p.append(line(tag('E'+t.id),tag(roleName(t.role)),tag(t.decision,'warn')),node('h2','',t.title),
    div('meta',[t.model,t.reasoning,t.created_at].join(' · ')),
    tiles({'独立题目':t.count,'各组轮次':t.repeats,'作答 / 计划':count(t.answered,t.planned),'已评 / 计划':count(t.scored,t.planned)}));
  const controls=line();p.append(controls);
  if(t.answered<t.planned)controls.append(btn('导出作答包',()=>take(t,false),'primary'),btn('录入答卷',()=>enter(t,false)));
  else controls.append(btn('导出盲评包',()=>take(t,true)),btn('登记盲评',()=>enter(t,true)));
  if(t.blocks?.length)p.append(div('notice',t.blocks.join(' · ')));
  if(t.scored===t.planned&&t.A&&t.B&&!t.disagreements){
    const pair=div('pair');
    for(const k of ['A','B']){
      const box=div('card');box.append(node('b','',k==='A'?'A · 现行技能':'B · 候选技能'),metric(t[k]));pair.append(box)
    }
    p.append(pair);
    if(t.scored===t.planned&&t.A.by_kind)p.append(fold('按题型查看通过 / 已评',grid(['场景','A 现行','B 候选'],statuses.map(k=>[k,ratio(t.A.by_kind[k]),ratio(t.B.by_kind[k])]))));
  }
  add(p,'拟改进的工作方法',pre(t.rule),div('muted',[t.reason,t.evidence].join(' · ')),
    fold('技能差异与恢复',pre(t.diff),pre('A　'+t.hash_a+'\nB　'+t.hash_b),pre('仅在隔离目录试用。停止使用候选版即可回到现行技能，正式切换需另行审核。')));
  try{
    const full=await api('/api/experts/trial/'+t.id);
    if(stamp!==ticket)return;
    if(full.pairs?.length)add(p,'逐题对照',grid(['题目','场景','轮次','A','B'],full.pairs.map(r=>[r.qid,r.kind,r.round,r.A,r.B])));
    if(full.pairs?.length)p.append(fold('逐题评审依据',...full.pairs.map(row=>pre(row.qid+' · '+row.round+'　A '+row.evidence_a+'　B '+row.evidence_b))));
    if(full.materials)add(p,'试验条件',pre([full.materials,full.permissions,full.actor].join(' · ')));
  }catch(e){if(stamp===ticket)message(e.message)}
}
function render(){
  const ticket=++stamp;
  const trials=mode.value==='trials',q=$('search').value.toLowerCase().trim();
  const rows=(trials?db.trials:db.roles).filter(r=>[r.title,r.name,r.skill,roleName(r.role)].join(' ').toLowerCase().includes(q));
  const key=r=>trials?r.id:r.role;
  const cur=rows.find(r=>key(r)===selected)||rows[0];
  const list=$('list'),p=$('detail');list.replaceChildren();p.replaceChildren();
  if(!cur){list.append(div('empty','暂无匹配项'));p.append(div('empty','可以新建 A/B 试验，或调整检索条件。'));return}
  selected=key(cur);
  for(const r of rows){
    const b=btn('',()=>{selected=key(r);render();focusDetail()},'row');
    b.setAttribute('aria-pressed',String(selected===key(r)));
    const flags=db.context.gaps.filter(g=>g.skill===r.skill).length;
    b.append(node('b','',trials?'E'+r.id+' · '+r.title:r.name),
      line(tag(trials?r.decision:r.skill),div('meta',trials?'已评 '+r.scored+'/'+r.planned:flags?'相关缺项 '+flags:'登记 '+r.metrics.total+' 条')));
    list.append(b)
  }
  if(trials)showTrial(p,cur,ticket);else showRole(p,cur)
}
async function reload(){
  db=await api('/api/experts');
  const prior=Object.values(db.context.prior);
  $('metrics').replaceChildren(tiles({'首轮历史得分':prior.length?prior.reduce((s,r)=>s+r.points,0)+' / '+prior.reduce((s,r)=>s+r.max_tested_points,0):'—',
    '已核工作':db.roles.reduce((s,r)=>s+r.metrics.scored,0),'相关盲评缺项':db.context.gaps.length,'技能试验':db.trials.length},'stats'));
  if(db.context.warnings.length)message(db.context.warnings.join(' · '));render()
}
$('controls').append(btn('新建 A/B 试验',()=>createTrial(mode.value==='roles'?selected:'B'),'primary'));
mode.onchange=()=>{$('search').value='';render()};$('search').oninput=render;
