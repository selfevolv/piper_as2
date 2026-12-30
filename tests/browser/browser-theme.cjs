const assert = require('node:assert/strict')
const offlineBrowser = require('../fixtures/offline-browser.cjs')

offlineBrowser({port:process.argv[2] || 8780, allow:method=>method==='GET'}, async (page,base)=>{
  await page.route('**/live/status',r=>r.fulfill({json:{connected:false}}))
  await page.route('**/sensors/slam',r=>r.fulfill({json:{phase:'idle'}}))
  await page.route('**/api/navigation/state',r=>r.fulfill({json:{connected:false,phase:'offline'}}))
  await page.route('**/sensors/maps/list',r=>r.fulfill({json:[]}))
  await page.route('**/api/storage/scan/local',r=>r.fulfill({json:{free:500,total:1000,rows:[],details:{},groups:{}}}))
  const settings=page.getByRole('dialog',{name:'系统设置'})
  const mode=name=>settings.getByRole('button',{name,exact:true})
  async function checkTheme(dark){
    await page.waitForFunction(value=>getComputedStyle(document.body).colorScheme===value,dark?'dark':'normal')
  }
  await page.goto(base+'/?settings')
  await mode('深色').waitFor()
  await checkTheme(true)
  await mode('浅色').click()
  await checkTheme(false)
  await page.reload()
  await mode('浅色').waitFor()
  assert.equal(await mode('浅色').getAttribute('aria-pressed'),'true')
  await checkTheme(false)
  await mode('深色').click()
  await checkTheme(true)
  await settings.getByRole('button',{name:'关闭',exact:true}).click()
  for(const key of ['operate','collect','map','replay']){
    const link=`.rail a[data-page="${key}"]`
    await page.locator(link).click()
    await page.locator(link+'[aria-current="page"]').waitFor()
    await checkTheme(true)
  }
})
