const assert = require('node:assert/strict');
const {chromium} = require('playwright');
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true});
  const errors=[];
  try{
    const page=await browser.newPage({viewport:{width:1400,height:930}});
    page.setDefaultTimeout(4500);
    page.on('pageerror',error=>errors.push(error.message));
    await page.goto(process.argv[2]);
    await page.locator('#nav button').filter({hasText:'工作观察'}).click();
    const click=name=>page.getByRole('button',{name,exact:true}).first().click();
    const fill=async()=>{
      await page.fill('[name=reviewer]','隔离验收');
      await page.fill('[name=note]','比对样例记录');
      await page.click('#submit');
      await page.locator('dialog').waitFor({state:'hidden'});
      await page.waitForSelector('#refresh:enabled');
    };
    await page.waitForSelector('#list .row');
    assert((await page.innerText('#detail')).includes('<b>原文</b>'));
    const res=await page.request.post(process.argv[2]+'/api/change',{data:{op:'learn_review'}});
    assert.equal(res.status(),403);
    await page.click('#view-weekly');
    await click('独立抽查');
    assert(!(await page.innerText('dialog')).includes('错批号'));
    await page.selectOption('[name=verdict]','有问题');
    await page.selectOption('[name=first]','未通过');
    await page.fill('[name=minutes]','3');
    await fill();
    await page.click('#view-issues');
    await click('更新进展');
    await page.selectOption('[name=state]','已确认');
    await fill();
    await page.locator('#list').getByText('已确认',{exact:true}).waitFor();
    await page.setViewportSize({width:390,height:844});
    for(const id of ['issues','weekly','tasks']){
      await page.click('#view-'+id);
      assert(await page.evaluate(()=>document.body.scrollWidth<=window.innerWidth));
    }
    await click('复核任务');
    await page.fill('[name=reviewer]','隔离验收');
    await page.fill('[name=note]','内部地址 10.20.30.40');
    await page.click('#submit');
    await page.waitForSelector('#alert:not([hidden])');
    assert.equal(errors.length,0,errors.join());
    console.log('Edge: observation, blinded review, issue decision, input limits, CSRF and 390px passed');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
