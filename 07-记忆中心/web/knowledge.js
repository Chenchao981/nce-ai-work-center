title('企业知识','选择项目后检索正式记忆和已登记原文。历史资料与待核事项分开显示。','输入问题、批号或记忆编号');
const search=$('search');
search.maxLength=240;
const scope=pick('scope',[],'资料范围');
const historyMode=pick('history',[['','仅看当前'],['yes','追溯历史']],'查询模式');
const at=node('input');
at.type='date';at.setAttribute('aria-label','资料日期');at.title='按事件日期及资料有效期过滤，不推断当日生产状态';
const find=btn('检索',()=>query(),'primary');find.id='find';
$('tools').prepend(scope);$('tools').append(at,find);
const statusArea=div('muted');$('tools').after(statusArea);
let catalog,serial=0;
const request=(op,d)=>api('/api/change',{op:'knowledge_'+op,...d});
const reset=()=>{serial++;find.disabled=false;message();statusArea.replaceChildren();$('list').replaceChildren();$('detail').replaceChildren()};
const flags={'已索引':'ok','待索引':'warn','已暂停':'warn','已过期':'warn','未到期':'warn'};
const groups={results:'当前依据',historical:'历史追溯',pending:'待复核'};
const loc=r=>r.record_id?r.source_id:r.filename+' · 第 '+r.line_start+'–'+r.line_end+' 行';
function showMenu(rows,draw,display){
  const list=$('list'),p=$('detail');
  if(!rows.length){list.append(div('empty','暂无匹配资料'));return}
  function select(i){
    p.replaceChildren();
    [...list.children].forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
    display(p,rows[i])
  }
  rows.forEach((r,i)=>{
    const item=btn('',()=>{select(i);focusDetail()},'row');
    item.append(...draw(r));list.append(item)
  });
  select(0)
}
function catalogView(){
  reset();
  const p=$('detail'),selected=scope.value;
  const rows=catalog.sources.filter(r=>!selected||r.scope===selected);
  statusArea.append(line(node('b','','资料清单'),div('meta',(selected||'全部登记范围')+' · '+rows.length+' 份 · 数量不含实时查阅的记忆')));
  if(catalog.warning)message(catalog.warning);
  if(!selected){
    const panel=div('');
    panel.append(node('h2','','从项目开始查找'),div('muted','选择一个范围，或试用下列问题。未登记的目录不会被扫描。'));
    const examples=div('buttons');
    for(const [name,q] of [['仓库标签自动化','视源未混批尾箱'],['DataStudio','华虹 CP 批次识别'],['PYMS','PCM 标准导入格式'],['新洁能','W105 加工费'],['AI工作中心','自动发现']]){
      if(catalog.scopes.includes(name))examples.append(btn(q,()=>{scope.value=name;search.value=q;query()}))
    }
    if(examples.childElementCount)add(panel,'试试这些问题',examples);
    const summary=grid(['可查范围','已索引 / 已登记','原文片段'],catalog.scopes.map(s=>{
      const a=rows.filter(r=>r.scope===s);
      return [s,a.length?a.filter(r=>r.state==='已索引').length+' / '+a.length:'仅记忆',a.reduce((n,r)=>n+r.chunks,0)||'—']
    }));
    add(panel,'已有资料',summary);
    p.append(panel);
    for(const s of catalog.scopes){
      const b=btn('',()=>{scope.value=s;catalogView()},'row');
      const a=rows.filter(r=>r.scope===s);
      b.append(node('b','',s),div('meta',a.length?a.length+' 份资料 · 查看清单':'查阅正式记忆'));$('list').append(b)
    }
    if(!catalog.scopes.length)$('list').append(div('empty','尚无正式记忆或登记资料'));
    return
  }
  if(!rows.length)p.append(div('empty','本范围未登记原文，可按编号或关键词查询正式记忆。'));
  showMenu(rows,r=>[line(tag(r.state,flags[r.state]||'bad'),div('meta',r.kind)),node('b','',r.title),div('meta',r.chunks+' 个片段')],(p,r)=>{
    p.append(line(tag(r.scope),tag(r.state,flags[r.state]||'bad')),node('h2','',r.title),div('muted',r.filename));
    if(r.reason)p.append(div('notice',r.reason));
    if(r.kind==='历史验收')p.append(div('notice','仅在追溯历史时可见。验收记录只证明当时结果。'));
    add(p,'登记信息',grid(['项目','内容'],[['编号',r.id],['资料类型',r.kind],['来源版本',r.version],['资料责任人',r.owner],
      ['生效日期',r.effective||'未登记'],['截止日期',r.expires||'未登记'],['SHA-256',r.sha256]]));
    if(r.state==='已索引')p.append(btn('按此标题检索',()=>{search.value=r.title;if(r.kind==='历史验收')historyMode.value='yes';query()}))
  })
}
function askRefresh(force){
  openForm(force?'重建已登记索引':'核对资料变化','确认执行',[pre(force?'重新解析登记资料。不更改原文、清单或正式记忆。':'仅更新已核对的登记项。来源指纹不符的资料将暂停引用。')],async()=>{
    const res=await request('refresh',{force});
    return '已更新 '+res.updated+' 份，当前已索引 '+res.indexed+' 份。'
  })
}
$('controls').append(btn('查看清单',()=>{search.value='';catalogView()}),btn('增量更新',()=>askRefresh(false)),btn('重建索引',()=>askRefresh(true)));
async function display(p,r,params,ticket){
  const card=div('');p.append(card);
  const cls=r.category==='results'?'ok':'warn';
  card.append(line(tag(groups[r.category],cls),tag(r.kind),div('meta',r.status)),node('h2','',r.title),
     div('meta',[r.scope,r.version,r.event_date,r.reason].filter(Boolean).join(' · ')));
  if(r.use)card.append(div(r.category==='results'?'muted':'notice',r.use));
  for(const id of r.conflict_ids||[]){
    const a=node('a','','查看争议 D'+id);a.href='/conflicts#D'+id;card.append(a)
  }
  if(!r.ref){card.append(div('notice','此项需要复核，不能直接引用。'));return}
  const body=div('muted','正在回查原始依据…');card.append(body);
  try{
    const verify=()=>request('evidence',{...params,ref:r.ref});
    const x=await verify();
    if(ticket!==serial||!card.isConnected)return;
    body.remove();
    const label=x.record_id?'正式记忆正文':'原文摘录';
    const location=[x.scope,loc(x),x.version,x.heading].filter(Boolean).join(' · ');
    add(card,label,div('meta',location),pre(x.text));
    if(x.source_note)add(card,'原始来源',pre(x.source_note),div('meta',x.filename));
    card.append(fold('引用与指纹',pre(x.ref),pre('来源 SHA-256　'+(x.sha256||'未绑定文件')),pre('来源状态　'+x.source_state),div('meta','登记人或责任人　'+x.owner)));
    card.append(btn('复制带出处的摘录',async()=>{
      let latest;
      try{latest=await verify()}catch(e){if(card.isConnected)card.replaceChildren(div('notice',e.message));return}
      if(ticket!==serial||!card.isConnected)return;
      const data=[groups[x.category]+' · '+x.title,latest.text,location,x.source_note,x.use,'引用 '+x.ref].filter(Boolean).join('\n');
      try{await navigator.clipboard.writeText(data);message('已复制摘录、范围和引用编号。','ok')}
      catch{const t=node('textarea');t.rows=7;t.value=data;t.readOnly=true;card.append(t);t.select();message('请复制已选中的摘录。','warn')}
    },'primary'))
  }catch(e){body.className='notice';body.textContent=e.message}
}
async function query(){
  reset();
  if(!scope.value){message('请选择一个明确的资料范围。','warn');scope.focus();return}
  if(!search.value.trim()){catalogView();return}
  const params={scope:scope.value,history:historyMode.value==='yes',at:at.value||null};
  const ticket=serial;
  find.disabled=true;
  try{
    const data=await request('search',{...params,query:search.value.trim()});
    if(ticket!==serial)return;
    statusArea.append(line(...Object.keys(groups).map(k=>tag(groups[k]+' '+data[k].length,k==='results'?'ok':'')),
      div('meta',data.scope+' · '+data.elapsed_ms+' ms · 各类最多显示 10 条')));
    if(data.warnings.length)message(data.warnings.join('　'),'warn');
    const rows=Object.keys(groups).flatMap(k=>data[k]);
    if(!rows.length)$('detail').append(div('empty',data.answer));
    showMenu(rows,r=>[line(tag(groups[r.category],r.category==='results'?'ok':'warn'),div('meta',r.record_id?r.source_id:r.kind)),
      node('b','',r.title),div('meta',r.heading||r.reason)],(p,r)=>display(p,r,params,ticket))
  }catch(e){if(ticket===serial)message(e.message)}
  finally{if(ticket===serial)find.disabled=false}
}
scope.onchange=()=>{search.value='';historyMode.value='';at.value='';catalogView()};
historyMode.onchange=at.onchange=query;
search.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)query()};
search.oninput=()=>{if(!search.value)catalogView();else reset()};
async function reload(){
  reset();
  catalog=await api('/api/knowledge');
  fill(scope,[['','选择资料范围'],...catalog.scopes.map(s=>[s,s])]);
  $('metrics').replaceChildren(tiles({'可查范围':catalog.scopes.length,'登记资料':catalog.sources.length,'已索引':catalog.indexed,
      '原文片段':catalog.chunks,'待处理':catalog.sources.filter(r=>!['已索引','已过期','未到期'].includes(r.state)).length},'stats'));
  if(search.value&&scope.value)await query();else catalogView()
}
