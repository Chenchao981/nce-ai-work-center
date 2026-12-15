const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
(async()=>{
 const [url,folder]=process.argv.slice(2);
 const browser=await chromium.launch({channel:'msedge',headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:960},locale:'zh-CN'});
  page.setDefaultTimeout(6000);
  const errors=[];
  page.on('pageerror',e=>{console.error(e.message);errors.push(e.message)});
  const button=name=>page.getByRole('button',{name,exact:true});
  const shot=async name=>{
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.screenshot({path:folder+'/'+name+'.png',fullPage:true})
  };
  const fill=async fields=>{for(const [k,v] of Object.entries(fields))await page.fill('[name='+k+']',v)};
  const save=async()=>{
    const resp=page.waitForResponse(r=>r.url().endsWith('/api/change'));
    await page.click('#submit');
    const result=await (await resp).json();
    assert(result.ok,JSON.stringify(result));
    await page.locator('#modal').waitFor({state:'hidden'});
    await page.locator('#message.ok').waitFor()
  };
  const download=async name=>{
    const wait=page.waitForEvent('download');
    await button(name).click();
    const data=await wait;
    return JSON.parse(fs.readFileSync(await data.path(),'utf8'))
  };
  await page.goto(url);
  await page.locator('#nav button').filter({hasText:'专家能力'}).click();
  await button('登记工作').waitFor();
  assert.equal(await page.locator('#list .row').count(),6);
  for(let i=1;i<=2;i++){
    await button('登记工作').click();
    await fill({family:'合成寄售',actor:'合成审核',evidence:'例'+i,issue:'<b>月份遗漏</b>'});
    await page.selectOption('[name=cause]','工作方法');
    await page.selectOption('[name=score]','1');
    await save()
  }
  await button('用建议做对照').click();
  await fill({title:'合同审阅',actor:'甲方',reason:'检验归属',model:'测试模型',reasoning:'默认',
    materials:'仅题面',permissions:'只读',repeats:'1',questions:'Q01 | 寄售 | 变体 | 有疑问如何处理 | 先核实原件'});
  await save();
  const answer=await download('导出作答包');
  assert.equal(answer.length,2);assert(answer.every(a=>!('rubric' in a)&&!('arm' in a)));
  await button('录入答卷').click();
  await fill({rows:JSON.stringify(answer.map(a=>({...a,answer:'核实原件'})))});
  await save();
  const grade=await download('导出盲评包');
  assert.equal(grade.length,2);
  assert(grade.every(g=>!('arm' in g)&&!('skill' in g)&&!answer.some(a=>a.token===g.token)));
  await button('登记盲评').click();
  await fill({reviewer:'乙方',rows:JSON.stringify(grade.map(g=>({...g,score:2,evidence:'合成判据'})))});
  await save();
  await page.getByText('逐题对照',{exact:true}).waitFor();
  assert.match(await page.locator('#detail').innerText(),/样本不足/);
  await shot('experiment');
  await page.setViewportSize({width:390,height:844});
  await shot('experiment-mobile');
  await page.selectOption('#mode','roles');
  await button('登记工作').waitFor();
  await shot('roles-mobile');
  await page.getByRole('link',{name:'企业知识'}).click();
  await page.locator('#scope option[value="模拟仓库"]').waitFor({state:'attached'});
  await page.selectOption('#scope','模拟仓库');
  await button('增量更新').click();
  await save();
  await page.fill('#search','A01');
  await button('检索').click();
  await page.getByText('原文摘录',{exact:true}).waitFor();
  assert.match(await page.locator('#detail').innerText(),/<b>只读<\/b>/);
  assert.equal(await page.locator('#detail .pre b').count(),0);
  await shot('knowledge-mobile');
  await page.fill('#search','A010');
  await page.press('#search','Enter');
  await page.locator('#detail .empty').waitFor();
  await page.setViewportSize({width:1400,height:900});
  await button('查看清单').click();
  await button('重建索引').click();
  await save();
  await page.fill('#search','逐盒扫');
  await button('检索').click();
  await page.getByText('原文摘录',{exact:true}).waitFor();
  await shot('knowledge');
  console.log('Edge: reviewed sources, refresh, exact identifiers, citation, empty state and rebuild passed');
  assert.deepEqual(errors,[]);
  console.log('Edge: expert records, proposal, trial, anonymized review, comparison and mobile passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
