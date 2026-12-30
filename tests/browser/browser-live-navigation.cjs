// Production UI with mock responses by default; --ros uses the isolated ROS
// simulator through the production HTTP adapter. Never connects to a robot.
const assert = require('node:assert/strict')
const run = require('../fixtures/offline-browser.cjs')

run({port:process.argv[2],allow:method=>method==='GET'},async(original,base)=>{
  const real=process.argv.includes('--ros')
  const catalog=process.argv.includes('--catalog')
  const context=await original.context().browser().newContext({viewport:{width:1440,height:1000}})
  const requests=[],errors=[]
  const mapId=real?(await (await fetch(base+'/api/navigation/state')).json()).mapId:
    catalog?(await (await fetch(base+'/sensors/maps/list')).json()).find(map=>map.source==='offline-fixture').id:'a'.repeat(32)
  const version=catalog?(await (await fetch(base+'/sensors/maps/grid?id='+mapId)).json()).version:'b'.repeat(64),binding={kind:'grid',id:mapId,version,frame:'map'}
  const points=[{id:'east',name:'东门',x:2,y:1,yaw:90,binding},{id:'west',name:'西门',x:1,y:3,yaw:null,binding}]
  const routeAsset={id:'loop',name:'巡检路线',binding,loops:3,stops:[{pointId:'east',action:'wait'},{pointId:'west',action:'snapshot'}]}
  const saved=[]
  let state={epoch:'browser-probe',mapId,frame:'map',phase:'idle',available:true,connected:true,
    pose:[0,0,0],waypoints:[],completed:0,path:[],freeHeading:true}
  context.on('page',page=>page.on('pageerror',error=>errors.push(error.message)))
  await context.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname
    if(url.origin!==base){errors.push(request.url());return route.abort()}
    if(path==='/live/status')return route.fulfill({json:{connected:false,armed:false}})
    if(path==='/api/navigation/inspect')return route.fulfill({json:url.searchParams.has('source')?
      {text:'sample log',modified:1700000000}:
      {load:1,free:1024,memory:1024,clock:1700000000,uptime:80,total:1,logs:['nav_localization'],
       maps:[{id:mapId,name:'sample map',bytes:42,missing:[]}]}})
    if(path==='/api/navigation/state')return real?route.continue():route.fulfill({json:state})
    if(path==='/sensors/patrols'&&request.method()==='GET'){
      const entry=(id,x,y,yaw)=>({id,name:id,x,y,yaw,binding})
      const stops=real?[entry('A',0,.85,null),entry('B',0,1.65,90)]:[entry('A',1,0,null),entry('B',0,2,90)]
      return route.fulfill({json:{revision:1,points:[...points,...stops],routes:[routeAsset]}})
    }
    if(path==='/sensors/patrols'&&!catalog&&!real){
      const data={revision:1,points,routes:[routeAsset]}
      if(request.method()==='POST'){
        const item=request.postDataJSON().item
        saved.push(item)
        data.saved={...item,id:'saved'}
        data.routes.push(data.saved)
      }
      return route.fulfill({json:data})
    }
    if(path==='/sensors/maps/list'&&!catalog)return route.fulfill({json:[{id:mapId,name:'浏览器验证地图',hasGrid:true},{id:'c'.repeat(32),name:'另一张地图',hasGrid:true}]})
    if(path==='/sensors/maps/grid'&&!catalog)return route.fulfill({json:{width:80,height:80,version,resolution:.05,origin:real?[0,0]:[4,0],yaw:real?0:Math.PI/2,pixels:Array(6400).fill(254)}})
    if(path==='/api/navigation/control'){
      const data=request.postDataJSON()
      requests.push(data)
      if(real)return route.continue()
      if(data.op==='start')state={...state,pending:'browser-command',phase:'running',waypoints:data.waypoints,loops:data.loops||1,total:data.waypoints.length*(data.loops||1),completed:0}
      else if(data.op==='pause')state={...state,phase:'paused'}
      else if(data.op==='resume')state={...state,phase:'running'}
      else if(data.op==='stop')state={...state,phase:'stopped',waypoints:[]}
      else {errors.push('unexpected navigation command '+data.op);return route.abort()}
      return route.fulfill({json:state})
    }
    if(request.method()==='GET')return route.continue()
    errors.push(request.method()+' '+path)
    return route.abort()
  })
  try{
    let page=await context.newPage()
    await page.goto(base+'/real')
    await page.locator('#driver').waitFor()
    assert.equal(await page.locator('.live-navigation').count(),0)
    await page.locator('.rail [data-page=map]').click()
    if(!catalog&&!real){
      state.mapId=''
      await page.goto(base+'/real#patrol')
      await page.getByRole('button',{name:'选择地图',exact:true}).waitFor()
      assert.equal(await page.locator('.live-navigation .picker').count(),0)
      await page.locator('.live-navigation .navTabs').waitFor()
      assert.ok(await page.locator('#patrolMode').isDisabled())
      await page.getByRole('button',{name:'选择地图',exact:true}).click()
      await page.getByRole('button',{name:'浏览器验证地图'}).click()
      await page.getByRole('button',{name:'使用地图'}).click()
      await page.locator('.map-name').waitFor()
      await page.locator('canvas[data-tool="pick"]').waitFor()
      const canvasBox=await page.locator('canvas[data-grid-width]').boundingBox()
      const cx=canvasBox.x+canvasBox.width/2,cy=canvasBox.y+canvasBox.height/2
      await page.mouse.move(cx,cy)
      await page.mouse.down()
      await page.mouse.move(cx+50,cy)
      await page.locator('.heading-ring.expanded .handle.preview').waitFor()
      await page.mouse.move(cx,cy)
      await page.locator('.heading-ring.expanded').waitFor({state:'hidden'})
      await page.mouse.up()
      await page.locator('.pin.free').waitFor()
      const chosen=page.locator('.overlay .pin[aria-pressed=true]')
      assert.equal(await chosen.innerText(),'1')
      await page.locator('select[aria-label="引用点位"] option[value="east"]').waitFor({state:'attached'})
      assert.equal(await page.locator('.overlay .reference').count(),0)
      await page.mouse.click(cx+80,cy)
      assert.equal(await chosen.innerText(),'2')
      await page.mouse.down()
      await page.mouse.move(cx+92,cy)
      await page.mouse.up()
      assert.equal(await chosen.innerText(),'2')
      await chosen.click()
      assert.equal(await chosen.count(),0)
      assert.equal(await page.locator('#patrolList .station[aria-pressed=true]').count(),0)
      await page.mouse.click(cx-80,cy)
      await page.keyboard.down('Shift')
      await page.mouse.move(cx-35,cy-40)
      await page.mouse.down()
      await page.mouse.move(cx+115,cy+40)
      await page.mouse.up()
      await page.keyboard.up('Shift')
      assert.equal(await page.locator('#patrolList input:checked').count(),2)
      assert.equal(await page.locator('.pin.chosen').count(),2)
      await page.mouse.move(cx,cy)
      await page.mouse.down()
      await page.mouse.move(cx,cy+36)
      await page.mouse.up()
      const moved=await page.locator('.pin').evaluateAll(nodes=>nodes.map(n=>n.getBoundingClientRect().top))
      assert.ok(Math.abs(moved[0]-moved[2]-36)<1&&moved[0]===moved[1])
      await page.getByRole('button',{name:'统一朝向'}).click()
      await page.getByLabel('朝向角度').fill('90')
      await page.getByRole('button',{name:'应用',exact:true}).click()
      assert.equal(await page.locator('.pin.free').count(),1)
      await page.keyboard.press('Control+a')
      assert.equal(await page.locator('#patrolList input:checked').count(),3)
      await page.getByLabel('选择第3站').uncheck()
      await page.getByRole('button',{name:'从路线移除'}).click()
      assert.equal(await page.locator('#patrolList li').count(),1)
      assert.equal(await page.getByRole('button',{name:'追加站点'}).count(),0)
      await page.mouse.click(cx+80,cy)
      assert.equal(await page.locator('#patrolList li').count(),2)
      assert.equal(requests.length,0)
      state.mapId=mapId
      await page.goto(base+'/real?mapId='+mapId+'&patrolPoint=east#patrol')
      const marker=page.getByRole('button',{name:'地图第1站',exact:true})
      const heading=()=>marker.locator('svg').evaluate(svg=>parseFloat(svg.style.transform.slice(7)))
      await page.locator('#patrolList').getByText('东门').waitFor()
      assert.equal(await heading(),-90)
      // Browsing a saved route must leave the single-goal draft untouched.
      const tabs=page.locator('.navTabs')
      await tabs.getByText('路线',{exact:true}).click()
      await page.locator('.routeLibrary').getByText('巡检路线',{exact:true}).click()
      await page.locator('.overlay .pin:disabled').nth(1).waitFor()
      assert.equal(await page.locator('.overlay .links line').count(),0)
      assert.equal(await page.locator('.overlay .pin:disabled').count(),2)
      await tabs.getByText('任务',{exact:true}).click()
      assert.equal(await page.locator('#patrolList li').count(),1)
      assert.equal(await heading(),-90)
      assert.equal(requests.length,0)
      // The rotated grid spans [0,4]² in map coordinates. At x=2 the
      // existing station and the map centre share a screen column.
      await marker.click()
      await page.locator('.mapZoom #plus').click()
      const box=await page.locator('canvas[data-grid-width]').boundingBox()
      const east=await marker.boundingBox()
      const x=east.x+east.width/2,y=box.y+box.height/2
      const drag=async (x,y,dx,dy)=>{
        await page.mouse.move(x,y)
        await page.mouse.down()
        await page.mouse.move(x+dx,y+dy)
        await page.mouse.up()
      }
      assert.equal(await page.getByRole('switch',{name:'添加点位'}).count(),0)
      await drag(x,y,40,20)
      await page.getByRole('button',{name:'单点导航',exact:true}).click()
      await drag(x+40,y+20,0,40)
      assert.equal(await heading(),90)
      // Editing a marker must preserve the route length and its heading.
      const center=async locator=>{
        const rect=await locator.boundingBox()
        return [rect.x+rect.width/2,rect.y+rect.height/2]
      }
      const before=await center(marker)
      await drag(...before,44,-32)
      const after=await center(marker)
      assert.ok(Math.abs(after[0]-before[0]-44)<1&&Math.abs(after[1]-before[1]+32)<1)
      assert.equal(await heading(),90)
      const handle=await center(page.getByRole('button',{name:'调整朝向',exact:true}))
      await drag(...handle,after[0]+60-handle[0],after[1]-handle[1])
      assert.ok(Math.abs(await heading())<=1)
      await page.locator('#patrolList .more').click()
      await page.getByRole('button',{name:'恢复自由朝向',exact:true}).click()
      assert.equal(await marker.locator('svg').count(),0)
      // Pull from the rim to assign a heading, then drag the handle back to clear it.
      await drag(after[0]+15,after[1],-15,-55)
      assert.equal(await heading(),-90)
      const tip=await center(page.getByRole('button',{name:'调整朝向',exact:true}))
      await drag(...tip,after[0]-tip[0],after[1]-tip[1])
      assert.equal(await marker.locator('svg').count(),0)
      assert.deepEqual(await center(marker),after)
      assert.equal(await page.locator('[data-waypoint]').count(),1)
      assert.equal(requests.length,0)
      await page.locator('.mapZoom #fit').click()
      points.push({id:'north',name:'北门',x:3,y:3,yaw:null,binding})
      await page.goto(base+'/real?mapId='+mapId+'&patrolRoute=loop#patrol')
      await page.getByText(/真机不执行停留和快照动作/).waitFor()
      assert.equal(await page.getByLabel('巡检圈数',{exact:true}).inputValue(),'3')
      assert.equal(await page.locator('#patrolList .more').count(),0)
      assert.equal(await chosen.count(),0)
      await page.getByRole('button',{name:'编辑当前路线'}).click()
      await page.locator('select[aria-label="引用点位"] option[value="north"]').waitFor({state:'attached'})
      await page.locator('.overlay .pin').nth(1).waitFor()
      assert.equal(await page.locator('.overlay .pin, .overlay .reference').count(),2)
      points.pop()
      const rows=page.locator('#patrolList .station')
      assert.equal(await chosen.count(),0)
      await marker.click()
      await page.locator('.heading-ring.expanded').waitFor()
      await page.keyboard.press('Escape')
      assert.equal(await chosen.count(),0)
      assert.equal(await page.locator('.heading-ring').count(),0)
      await rows.first().click()
      assert.equal(await chosen.innerText(),'1')
      await rows.first().click()
      assert.equal(await chosen.count(),0)
      await rows.last().dragTo(rows.first())
      await rows.first().getByText('西门').waitFor()
      await page.locator('#nameRoute').click()
      await page.locator('#patrolName').fill('反向巡检')
      await page.locator('.patrolNaming button[type=submit]').click()
      await page.getByRole('button',{name:/巡检路线，反向巡检/}).waitFor()
      assert.deepEqual(saved[0].stops,[...routeAsset.stops].reverse())
      assert.equal(saved[0].binding.version,version)
      assert.equal(requests.length,0)
      await page.goto(base+'/real#patrol')
    }
    let panel=page.getByRole('region',{name:'真机导航巡检',exact:true})
    const sheet=page.getByRole('dialog',{name:'机载诊断'})
    const inspect=async name=>{
      await page.getByRole('button',{name:'机载诊断',exact:true}).click()
      await sheet.getByRole('tab',{name,exact:true}).click()
    }
    await inspect('系统与日志')
    await sheet.getByText('sample map',{exact:false}).first().waitFor()
    await sheet.getByRole('button',{name:'读取所选地图日志'}).click()
    await sheet.getByText('sample log').waitFor({timeout:3000})
    await sheet.getByRole('button',{name:'关闭诊断'}).click()
    assert.equal(requests.length,0)
    if(catalog){
      await panel.locator('canvas[data-grid-width="3"][data-grid-height="2"]').waitFor()
      await panel.getByRole('button',{name:/^巡检地图/}).click()
      assert.equal(await panel.getByRole('dialog',{name:'选择地图'}).locator('[data-map-id]:has([aria-pressed=true])').getAttribute('data-map-id'),mapId)
      await panel.getByRole('button',{name:'关闭地图选择'}).click()
    }
    async function cancelMapSwitch(){
      await panel.locator('.map-select').click()
      await panel.getByRole('button',{name:'另一张地图'}).click()
      await panel.locator('.switch-map').click()
      await page.locator('#keepCurrent').click()
      await panel.getByRole('button',{name:'关闭地图选择'}).click()
    }
    async function addPair(){
      const fixed=()=>panel.locator('#patrolMode,.navTabs,.navCycles,.return,#go').evaluateAll(nodes=>nodes.map(el=>el.getBoundingClientRect().top))
      const before=await fixed()
      await panel.getByRole('button',{name:'点位',exact:true}).click()
      await panel.getByRole('button',{name:'多选',exact:true}).click()
      for(const value of ['A','B'])await panel.getByLabel('选择点位：'+value,{exact:true}).check()
      await panel.getByRole('button',{name:'创建路线',exact:true}).click()
      await panel.getByRole('button',{name:'用于任务',exact:true}).click()
      assert.deepEqual(await fixed(),before)
    }
    if(!real&&!catalog){
      await panel.getByRole('button',{name:'点位',exact:true}).click()
      await panel.getByRole('button',{name:'地图第1站',exact:true}).click()
      assert.equal(await panel.getByPlaceholder('点位名称').inputValue(),'东门')
      assert.ok(await panel.getByRole('button',{name:'删除点位'}).isDisabled())
      await panel.getByPlaceholder('点位名称').fill('未保存的修改')
      await cancelMapSwitch()
      assert.equal(await panel.getByPlaceholder('点位名称').inputValue(),'未保存的修改')
      await panel.getByRole('button',{name:'取消',exact:true}).click()
      await panel.getByRole('button',{name:'前往此点：东门'}).waitFor()
      await panel.getByRole('button',{name:'任务',exact:true}).click()
      assert.equal(await panel.locator('#patrolList li').count(),0)
    }
    await addPair()
    if(!real&&!catalog){
      await panel.locator('#singleMode').click()
      await cancelMapSwitch()
      await panel.locator('#patrolMode').click()
      assert.equal(await panel.locator('#patrolList li').count(),2)
    }
    await panel.getByRole('switch').uncheck()
    await panel.getByRole('button',{name:'开始巡检',exact:true}).click()
    if(!real){
      if(!catalog){
        assert.equal(await panel.locator('.telemetry').count(),0)
        state={...state,path:[[1,1],[3,1]]}
        await inspect('导航')
        await sheet.getByText('2 点',{exact:true}).waitFor()
        await page.getByRole('button',{name:'关闭诊断'}).click()
        // A responsive canvas is sized in device pixels. Detect the measured
        // path colour in the southern/northern half of the 4 m map.
        const pathPixels=()=>panel.locator('canvas[data-grid-width]').evaluate(c=>{
          const pixels=c.getContext('2d').getImageData(0,0,c.width,c.height).data
          const count=[0,0]
          for(let i=0;i<pixels.length;i+=4){
            if(pixels[i]===112&&pixels[i+1]===166&&pixels[i+2]===255)count[+(i>=pixels.length/2)]++
          }
          return count.map(n=>n>10)
        })
        assert.deepEqual(await pathPixels(),[false,true])
        state={...state,path:[[1,3],[3,3]],pose:[2,2,0],runtime:{phase:'ready',
          localization:{mapId,localized:true,odometry:'robot_pose',tracking:'GICP'}}}
        await inspect('导航')
        await sheet.getByText(/2.00, 2.00/).waitFor()
        const location=sheet.locator('.robotLocation:visible')
        await location.getByText('定位跟踪中').waitFor()
        assert.doesNotMatch(await location.innerText(),/GICP/)
        await location.locator('summary').click()
        await location.getByText('地图匹配 GICP').waitFor()
        await location.locator('summary').click()
        await page.getByRole('button',{name:'关闭诊断'}).click()
        assert.deepEqual(await pathPixels(),[true,false])
        const cells=require('node:zlib').deflateSync(Buffer.from([3,2,1,4])).toString('base64')
        const grid={origin:[.4,.4],res:.25,w:2,h:2,yaw:0,cells,age:.1}
        const trajectory={age:.1,points:[[1,2],[3,2]]}
        const cloud={ageAtRead:.1,format:'delta16cm',data:Buffer.from([0,0,0,0,0,0,20,0,20,0,16,0]).toString('base64')}
        const fan={age:.1,data:Buffer.from([0,255,0,2,0,0,0,0,100,0,30,0]).toString('base64')}
        state={...state,age:.1,localView:{grid,trajectory,cloud,fan}}
        await panel.getByRole('button',{name:'图层',exact:true}).click()
        await page.getByText(/障碍 1 格 · 未知 25%/).waitFor()
        await page.keyboard.press('Escape')
        const local=panel.getByLabel('三维点云与 MPPI 候选轨迹')
        await local.waitFor()
        await panel.getByText('2 点 · 1 条候选').waitFor()
        const colors=()=>panel.locator('canvas[data-grid-width]').evaluate(c=>{
          const data=c.getContext('2d').getImageData(0,0,c.width,c.height).data
          const seen=[false,false]
          for(let i=0;i<data.length;i+=4){
            if(data[i]===255&&data[i+1]===71&&data[i+2]===85)seen[0]=true
            if(data[i]===67&&data[i+1]===236&&data[i+2]===157)seen[1]=true
          }
          return seen
        })
        assert.deepEqual(await colors(),[true,true])
        await page.getByRole('button',{name:'视图',exact:true}).click()
        await page.getByRole('checkbox',{name:'局部规划',exact:true}).uncheck()
        await page.keyboard.press('Escape')
        await local.waitFor({state:'hidden'})
        assert.equal(await local.count(),1)
        await panel.getByTitle('放大全局规划',{exact:true}).click()
        const layers=panel.getByRole('button',{name:'图层',exact:true})
        await layers.click()
        await panel.getByRole('button',{name:'局部障碍'}).click()
        assert.deepEqual(await colors(),[false,true])
        await panel.getByRole('button',{name:'局部障碍'}).click()
        await page.keyboard.press('Escape')
        assert.equal(await layers.getAttribute('aria-expanded'),'false')
        state={...state,localView:{grid:{...grid,age:4},trajectory:{...trajectory,age:4}}}
        await panel.getByText(/局部图已过期/).waitFor()
        state={...state,age:4}
        await panel.getByText('等待机载状态',{exact:true}).waitFor()
        assert.deepEqual(await colors(),[false,false])
        state={...state,age:.1,localView:{grid,trajectory,cloud,fan}}
        await panel.getByTitle('恢复布局',{exact:true}).click()
        await page.getByRole('button',{name:'视图',exact:true}).click()
        await page.getByRole('checkbox',{name:'局部规划',exact:true}).check()
        await page.keyboard.press('Escape')
        await local.waitFor()
        state={...state,path:[],pose:null,localView:null,age:0}
        await inspect('导航')
        await sheet.getByText('位置与朝向',{exact:true}).waitFor({state:'hidden'})
        await sheet.getByText('规划路径',{exact:true}).waitFor({state:'hidden'})
        await page.getByRole('button',{name:'关闭诊断'}).click()
        // The canvas redraw follows the diagnostic DOM update on the next frame.
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
        assert.deepEqual(await pathPixels(),[false,false])
        state={...state,pose:[0,0,0]}
      }
      const acknowledgement=panel.getByText('等待机载确认',{exact:true})
      await acknowledgement.waitFor()
      await inspect('运动')
      const diagnostics=sheet.getByRole('region',{name:'速度诊断'})
      assert.equal(await panel.getByRole('table',{name:'各层速度'}).count(),0)
      await panel.getByRole('button',{name:'停止',exact:true}).click({trial:true})
      await diagnostics.getByText('当前机载版本未提供速度诊断').waitFor()
      const sample={age:.1,count:12,nonzero:9,v:[.12,0,0]}
      const motion={nav:sample,smooth:sample,output:{...sample,v:[0,0,0]},published:null,
        drive:{age:.1,enabled:true,matched:true},collision:{age:4,zone:'CheckBase',action:'stop'}}
      state={...state,motion,age:.1,bodyVelocity:{age:.1,v:[.002,0,null]},
        lastMotion:{...motion,phase:'stopped',completedAt:'2026-01-02T10:20:30Z'}}
      await diagnostics.getByText('防碰撞后当前为零').waitFor()
      await diagnostics.getByRole('table',{name:'各层速度'}).waitFor()
      assert.match(await diagnostics.innerText(),/停车 · CheckBase/)
      await diagnostics.getByText('采样说明').click()
      assert.match(await diagnostics.innerText(),/9\/12/)
      state={...state,motion:{...motion,collision:{...motion.collision,age:.1}}}
      await diagnostics.getByText(/近期停车事件 CheckBase/).waitFor()
      state={...state,motion:{nav:sample,smooth:sample,drive:motion.drive,published:sample}}
      await diagnostics.getByText('底盘请求已发布').waitFor()
      assert.doesNotMatch(await diagnostics.innerText(),/防碰撞后|防碰撞事件/)
      state={...state,age:5}
      await diagnostics.getByText('机载快照已过期').waitFor()
      assert.match(await diagnostics.innerText(),/0\.002/)
      await diagnostics.getByRole('button',{name:'上次快照'}).click()
      assert.match(await diagnostics.innerText(),/冻结快照/)
      assert.equal(await diagnostics.locator('th[scope=row]').filter({hasText:'机身实测'}).count(),0)
      state={...state,age:.1}
      await panel.getByText('等待机载状态',{exact:true}).waitFor({state:'hidden'})
      assert.equal(await panel.locator('[role=alert]').count(),0)
      // Only this session can associate the original point IDs with executor poses.
      await panel.locator('.live-route').getByText('A',{exact:true}).waitFor()
      await page.reload()
      await acknowledgement.waitFor()
      assert.equal(requests.length,1)
      state={...state,pending:undefined,ack:'browser-command'}
      await acknowledgement.waitFor({state:'hidden'})
    }
    await panel.getByRole('region',{name:'执行端巡检路线'}).waitFor()
    if(!real)await panel.locator('.live-route').getByText('站点 1',{exact:true}).waitFor()
    assert.deepEqual(requests,[{op:'start',mapId,waypoints:real?[[0,.85,null],[0,1.65,Math.PI/2]]:[[1,0,null],[0,2,Math.PI/2]]}])
    await page.close()
    // Observe executor progress while no browser page exists. Only mock mode
    // advances the fixture here; ROS mode waits for the independent simulator.
    if(real){
      const deadline=Date.now()+45000
      let progress
      do{
        progress=await (await fetch(base+'/api/navigation/state')).json()
        if(Date.now()>deadline)throw Error('Executor did not progress with browser closed: '+JSON.stringify(progress))
        if(progress.completed<1)await new Promise(resolve=>setTimeout(resolve,100))
      }while(progress.completed<1)
      assert.equal(progress.completed,1)
      assert.equal(progress.phase,'running')
    }else state={...state,completed:1}
    page=await context.newPage()
    await page.goto(base+'/real#patrol')
    panel=page.getByRole('region',{name:'真机导航巡检',exact:true})
    const execution=panel.getByRole('region',{name:'执行端巡检路线'})
    await execution.getByText('1 / 2',{exact:true}).waitFor({timeout:60000})
    assert.ok(await panel.getByRole('button',{name:'返航',exact:true}).isDisabled())
    assert.ok(await panel.getByRole('button',{name:'停止',exact:true}).isEnabled())
    assert.equal(await execution.locator('[aria-current=step]').count(),1)
    const station=execution.locator('[aria-current=step] button')
    assert.equal(await station.getAttribute('aria-expanded'),'false')
    await station.click()
    assert.match(await execution.locator('[aria-current=step]').innerText(),real?/0\.00, 1\.65 m/:/0\.00, 2\.00 m/)
    assert.equal(requests.length,1)
    await panel.getByRole('button',{name:'暂停',exact:true}).click()
    const resume=panel.getByRole('button',{name:'继续',exact:true})
    await resume.waitFor()
    if(real)await page.waitForFunction(async()=>!(await (await fetch('/api/navigation/state')).json()).cancelling)
    await resume.click()
    assert.deepEqual(requests.map(request=>request.op),['start','pause','resume'])
    if(!real){assert.equal(state.completed,1);state={...state,phase:'arrived',completed:2}}
    await execution.getByText('执行端路线 · 已完成 2 / 2 站',{exact:true}).waitFor({timeout:60000})
    assert.equal(await execution.locator('[aria-current=step]').count(),0)
    if(!real){
      await addPair()
      await panel.getByRole('switch').uncheck()
      await panel.getByLabel('巡检圈数',{exact:true}).fill('1.5')
      await panel.getByRole('button',{name:'开始巡检',exact:true}).click()
      await panel.getByRole('alert').getByText('巡检圈数必须为正整数',{exact:true}).waitFor()
      assert.equal(requests.length,3)
      await panel.getByLabel('巡检圈数',{exact:true}).fill('2')
      await panel.getByRole('button',{name:'开始巡检',exact:true}).click()
      await execution.getByText('0 / 4',{exact:true}).waitFor()
      assert.equal(requests.at(-1).loops,2)
      assert.equal(requests.at(-1).waypoints.length,2)
      await panel.getByRole('button',{name:/^巡检地图/}).click()
      const chooser=page.getByRole('dialog',{name:'选择地图'})
      await chooser.getByRole('button',{name:'停止',exact:true}).click()
      await chooser.waitFor({state:'hidden'})
      await panel.getByRole('button',{name:'开始巡检',exact:true}).waitFor()
      assert.equal(requests.at(-1).op,'stop')
    }
    assert.deepEqual(errors,[])
    console.log('Production browser UI: submit, close/reopen, executor progress, pause/resume passed ('+(real?'real isolated Nav2 simulation':'mock device responses')+')')
  }finally{await context.close()}
})
