// Production navigation UI. Only HTML and static assets may reach the loopback server.
const assert=require('node:assert/strict')
const run=require('../fixtures/offline-browser.cjs')

const allow=(method,path)=>method==='GET'&&(path.startsWith('/assets/')||
  ['/real','/simulation','/as2/rig.json','/as2/model.bin'].includes(path))
run({port:process.argv[2],allow,viewport:{width:1440,height:1000}},async(page,base)=>{
  const realMap='a'.repeat(32),simMap='c'.repeat(64),commands=[]
  let real={epoch:'fixture',mapId:realMap,frame:'map',phase:'idle',available:true,connected:true,
    pose:[0,0,0],waypoints:[],completed:0,path:[],freeHeading:true}
  let sim={navProfile:'onboard',scene:'arena',phase:'ready',run:'offline',revision:1,frame:1,t:0,
    active:true,localized:true,mapId:simMap,mapSaved:true,mapFrame:'map',mapName:'仿真地图',
    map:{x:-4,y:-4,w:100,h:100,res:.1,cells:Buffer.alloc(10000).toString('base64')},
    pose:[0,0,0],cmd:[0,0,0],speed:0,path:[],scan:[],waypoints:[],body:{width:.4,length:.8,height:.5,mass:20}}
  const fixtures={
    '/api/ui':{entry:'dashboard',dashboard:true},'/live/status':{connected:false,armed:false},
    '/api/archive':{tasks:[]},'/sensors/task-status':{},
    '/api/scenes':{scenes:[]},'/api/scene-maps':{items:[]},
    '/sensors/patrols':{points:[],routes:[],revision:1},
    '/sensors/maps/list':[{id:realMap,name:'真机地图',hasGrid:true},{id:simMap,name:'仿真地图',origin:'sim',hasGrid:true}],
    '/sensors/maps/grid':{width:80,height:80,version:'b'.repeat(64),resolution:.05,origin:[0,0],pixels:Array(6400).fill(254)}
  }
  await page.route(base+'/**',route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname
    if(req.method()==='GET'){
      if(path==='/api/navigation/state')return route.fulfill({json:real})
      if(path==='/api/state')return route.fulfill({json:sim})
      if(path==='/api/scene-maps/'+simMap)return route.fulfill({status:404})
      if(Object.hasOwn(fixtures,path))return route.fulfill({json:fixtures[path]})
    }
    if(req.method()==='POST'&&['/api/control','/api/navigation/control'].includes(path)){
      const body=req.postDataJSON()
      commands.push([path,body])
      if(path==='/api/navigation/control'){
        real={...real,phase:body.op==='resume'?'running':'paused'}
        return route.fulfill({json:real})
      }
      sim={...sim,revision:sim.revision+1,frame:sim.frame+1,phase:body.op==='pause'?'paused':'running'}
      return route.fulfill({json:sim})
    }
    return route.fallback()
  })

  const live=page.locator('.live-navigation')
  const route=page.getByRole('region',{name:'执行端巡检路线'})
  async function switchTo(env){
    const button=page.locator('.envSwitch [data-env='+env+']')
    await button.click()
    await page.waitForURL(base+(env==='real'?'/real#patrol':'/simulation#nav'))
    await page.locator('.workspace[data-env='+env+']').getByRole('heading',{name:'自主导航',exact:true,level:1}).waitFor()
    assert.equal(await button.getAttribute('aria-pressed'),'true')
    assert.equal(await page.locator('.rail [data-page=map][aria-current=page]').getAttribute('aria-label'),'自主导航')
  }
  async function progress(count,mapId){
    await route.getByText(mapId===realMap?count:'执行端路线 · 已完成 '+count+' 站',{exact:true}).waitFor()
    assert.equal(await page.locator('.routeExecution').count(),1)
    assert.ok((await route.locator('[title^="地图 "]').getAttribute('title')).includes(mapId))
  }
  await page.goto(base+'/real?mapId='+realMap+'#patrol')
  await live.locator('canvas[data-grid-width]').waitFor()
  assert.equal(await live.locator('option[value="'+simMap+'"]').count(),0)
  await live.locator('canvas[data-grid-width]').click()
  assert.equal(await live.locator('#patrolList li').count(),1)
  await switchTo('sim')
  await page.getByRole('button',{name:'多点巡检',exact:true}).click()
  assert.equal(await live.count(),0)
  assert.equal(await page.locator('#patrolList li').count(),0)
  await page.getByRole('button',{name:'更多任务操作'}).click()
  await page.locator('#patrolExample').click()
  assert.equal(await page.locator('#patrolList li').count(),2)
  await switchTo('real')
  await live.locator('canvas[data-grid-width]').waitFor()
  assert.equal(await live.locator('#patrolList li').count(),0)
  assert.deepEqual(commands,[])

  // An independent executor can advance while its panel is unmounted.
  real={...real,phase:'running',waypoints:[[1,1,null],[2,2,0]],loops:2,total:4,completed:1}
  await progress('1 / 4',realMap)
  await switchTo('sim')
  await page.locator('#patrolList li').nth(1).waitFor()
  assert.deepEqual(commands,[])
  sim={...sim,revision:2,frame:2,phase:'running',goal:[0,1.65,0],waypoints:[[0,.85,.3],[0,1.65,0]],
    completed:3,loops:3,loop:2,waypoint_index:1,auto_yaw:[true,false]}
  await progress('3 / 6',simMap)
  assert.match(await route.locator('[aria-current=step]').innerText(),/1.65/)
  real={...real,phase:'paused',completed:2}
  // Leaving a running simulation pauses only its own session.
  const paused=page.waitForResponse(base+'/api/control')
  await switchTo('real')
  await paused
  await progress('2 / 4',realMap)
  assert.equal(commands.length,1)
  const [path,{sent_ms,...pause}]=commands[0]
  assert.equal(path,'/api/control')
  assert.ok(Number.isFinite(sent_ms))
  assert.deepEqual(pause,{op:'pause',run:'offline',revision:2})
  await live.getByRole('button',{name:'继续',exact:true}).click()
  await live.getByRole('button',{name:'暂停',exact:true}).waitFor()
  await switchTo('sim')
  await progress('3 / 6',simMap)
  await page.getByRole('button',{name:'继续巡检',exact:true}).waitFor()
  assert.deepEqual(commands.slice(1),[['/api/navigation/control',{op:'resume'}]])
  console.log('Navigation environments: isolated drafts, executor snapshots and command routing passed')
})
