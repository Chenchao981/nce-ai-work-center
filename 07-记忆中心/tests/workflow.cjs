const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const [url,dir]=process.argv.slice(2);
 const browser=await chromium.launch({channel:'msedge',headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1400,height:900},locale:'zh-CN'});
  page.setDefaultTimeout(5000);
  const errors=[];
  page.on('pageerror',e=>{console.error(e.message);errors.push(e.message)});
  const button=name=>page.getByRole('button',{name,exact:true});
  const shot=async name=>{
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.screenshot({path:dir+'/'+name+'.png',fullPage:true});
  };
  await page.goto(url);
  await page.locator('#nav button').filter({hasText:'候选记忆'}).click();
  await page.getByText('查看冲突 D1',{exact:true}).waitFor();
  assert.equal(await button('审核入库').count(),0);
  await button('查看冲突 D1').click();
  await page.locator('#detail .pair').waitFor();
  assert.match(await page.locator('#detail').innerText(),/去除前导零/);
  await shot('conflict');
  const decide=async name=>{
    await button(name).scrollIntoViewIfNeeded();
    await button(name).focus();
    await button(name).click();
    if(!await page.locator('#modal').isVisible())console.log('dialog not visible',name,await page.locator('#detail').innerText(),await page.inputValue('#search'));
    await page.fill('[name=actor]','模拟复核');
    await page.fill('[name=reason]','合成案例的依据');
    const res=page.waitForResponse(r=>r.url().endsWith('/api/change'));
    await page.click('#submit');
    assert((await (await res).json()).ok);
    await page.locator('#modal').waitFor({state:'hidden'});
    await page.locator('#message.ok').waitFor();
  };
  await decide('待补证');
  await page.getByText('待补证',{exact:true}).first().waitFor();
  await decide('替代原规则');
  assert.match(await page.locator('#detail').innerText(),/裁决历史/);
  await page.setViewportSize({width:390,height:844});
  await page.fill('#search','D2');
  await page.locator('#detail h2').filter({hasText:'批次展示'}).waitFor();
  await button('维持原结论').waitFor();
  await shot('mobile-conflict');
  await decide('维持原结论');
  assert.match(await page.locator('#detail').innerText(),/已裁决/);
  assert.deepEqual(errors,[]);
  console.log('Edge: frozen candidate, issue deep link, wait, replace, keep and mobile audit passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
