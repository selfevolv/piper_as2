// Uses only loopback and existing local test bags. Does not start a DDS participant.
const assert = require('node:assert/strict')
const offlineBrowser = require('../fixtures/offline-browser.cjs')

offlineBrowser({
  port: process.argv[2] || 8780,
  allow: method => method === 'GET'
}, async (p, base) => {
  const prefix = process.argv[3] || ""
  base += prefix
  await p.route(base+'/patrols',route=>route.request().method()==='GET'?route.fallback():
    route.fulfill({json:{id:'test'}}))
  await p.route('**/live/status',route=>route.fulfill({json:{connected:false}}))
  await p.route('**/api/storage/scan/local', route => route.fulfill({
    json: {free: 500, total: 1000, rows: [], details: {}, groups: {}}
  }))
  let task={phase:'idle'}
  await p.route('**/api/storage/recording/lookup',r=>r.fulfill({json:{dataset:null}}))
  await p.route('**/slam',route=>route.fulfill({json:task}))
  if(prefix)await testMappingChannel(p,base)
  await p.goto(base + '/')
  assert.equal(await p.locator('#captureMode,#previewHead,#captureDesk').count(),0)
  await p.locator('#taskDesk').waitFor()
  if(!prefix)await p.locator('#taskNote').filter({hasText:'请升级 Orin'}).waitFor()
  assert.ok(await p.isDisabled('#taskStart'))
  task={phase:'idle',captureOptions:true,liveMapping:true}
  await p.locator(prefix?'#taskStart:disabled':'#taskStart:enabled').waitFor()
  await p.locator('#taskStart').filter({hasText:'开始建图'}).waitFor()
  await p.uncheck('#buildMap')
  assert.equal(await p.innerText('#taskStart'),'开始采集')
  await p.check('#buildMap')
  task={phase:'recording',captureOptions:true,liveMapping:true,build:true,frames:6,imu:400,seconds:2,limit:10,preview:'A'.repeat(16),track:[[0,0,0],[.1,.1,0]]}
  await p.locator('#taskStop:enabled').waitFor()
  await p.locator('.taskCloud canvas').waitFor()
  assert.equal(await p.innerText('#taskFrames'),'6')
  const cloudTools=p.locator('#captureStage .cloudTools')
  await cloudTools.getByText('2D',{exact:true}).click()
  await cloudTools.getByRole('button',{name:'跟随机器人'}).click()
  await p.locator('.cloudTrace .cloudRobot').waitFor({state:'attached'})
  await cloudTools.getByRole('button',{name:'图层'}).click()
  await cloudTools.getByLabel('轨迹').uncheck()
  assert.equal(await p.locator('.cloudTrace>g:first-child:not(.cloudRobot)').count(),0)
  await cloudTools.getByText('3D',{exact:true}).click()
  if(prefix){
    const camera=await p.waitForSelector('#camera-frame',{state:'attached'})
    const cloud=await p.waitForSelector('.taskCloud canvas')
    const divider=p.getByRole('separator',{name:'前置相机宽度'})
    const videoPane=p.locator('#captureStage .cameraPane')
    const livePane=p.locator('#captureStage .liveScan canvas')
    const mapPane=p.locator('#captureStage .reconstruction')
    const initial=await videoPane.boundingBox()
    const live=await livePane.boundingBox(),map=await mapPane.boundingBox()
    assert.ok(initial.x+initial.width<=live.x+1)
    assert.ok(live.y+live.height<=map.y+1)
    await divider.press('ArrowRight')
    assert.ok((await videoPane.boundingBox()).width>initial.width)
    await divider.dblclick()
    assert.equal(await divider.getAttribute('aria-valuenow'),'60')
    for(const main of ['前置相机','实时点云','累计点云']){
      await p.getByTitle('放大'+main,{exact:true}).click()
      assert.equal(await videoPane.isVisible(),main==='前置相机')
      assert.equal(await livePane.isVisible(),main==='实时点云')
      assert.equal(await mapPane.isVisible(),main==='累计点云')
      await p.getByRole('button',{name:'恢复布局',exact:true}).click()
      await divider.waitFor()
      assert.ok(await camera.evaluate(el=>el.isConnected))
      assert.ok(await cloud.evaluate(el=>el.isConnected))
    }
  }
  task={...task,error:'FAST-LIO2 已退出'}
  await p.locator('#taskNote').filter({hasText:task.error}).waitFor()
  assert.equal(await p.innerText('#taskPhase'),'建图中断，仍在录制')
  assert.equal(await p.innerText('#taskStop:enabled'),'结束采集')
  task={phase:'syncing',size:100,received:50}
  await p.locator('#taskProgress').waitFor()
  assert.equal(await p.locator('.taskCloud').count(),0)
  assert.equal(await p.locator('#taskProgress').evaluate(node=>node.value),.5)
  assert.ok(await p.isDisabled('#captureDuration'))
  // Wireless sync can produce a verified point cloud without a local recording.
  const synced='pcd-'+'b'.repeat(64),requests=[]
  await p.route(base+'/maps/list',r=>r.fulfill({json:[{id:synced,mode:'pcd',name:'机载点云'}]}))
  await p.route(base+'/maps/action',r=>{
    const body=r.request().postDataJSON()
    requests.push(body)
    return requests.length===1?r.fulfill({status:400,json:{error:'保存失败，请重试'}}):
      r.fulfill({json:{id:body.id,name:body.name,named:true}})
  })
  task={phase:'synced',id:synced,job:'record-aaaaaaaaaaaa'}
  const captureUrl=p.url()
  await p.locator('#mapSave:enabled').waitFor()
  await p.fill('#mapName','  ')
  assert.ok(await p.isDisabled('#mapSave'))
  assert.equal(requests.length,0)
  await p.fill('#mapName','北区点云')
  await p.dispatchEvent('#mapName','keydown',{key:'Enter',isComposing:true})
  assert.equal(requests.length,0)
  await p.click('#mapSave')
  await p.locator('.saveError').filter({hasText:'保存失败'}).waitFor()
  await p.press('#mapName','Enter')
  await p.locator('.mapSaveRow [role=status]').filter({hasText:'已保存'}).waitFor()
  assert.deepEqual(requests[1],{op:'save_capture',id:synced,source:synced,name:'北区点云'})
  assert.equal(p.url(),captureUrl)
  assert.equal(await p.locator('#taskPlan,#taskDesk [href*="map/plan"]').count(),0)
  assert.equal(await p.inputValue('#mapName'),'北区点云')
  await p.unroute(base+'/maps/action')
  await p.unroute(base+'/maps/list')
  task={phase:'idle',captureOptions:true,liveMapping:true}
  const recording = () => p.waitForResponse(r => new URL(r.url()).pathname === prefix + '/replay',{timeout:45000})
  await p.goto(base+'/?replay=latest#library')
  const bags=p.locator('.resource.bag')
  await bags.first().waitFor()
  const count=await bags.count()
  assert.equal(await p.getAttribute('#libraryScroll','data-layout'),'list')
  await p.click('#resourceOrigins [data-origin=real]')
  assert.equal(await p.locator('.envSwitch').count(),0)
  assert.equal(await p.getAttribute('#resourceOrigins [aria-pressed=true]','data-origin'),'real')
  await p.click('#resourceOrigins [data-origin=sim]')
  assert.equal(new URL(p.url()).searchParams.get('env'),null)
  assert.equal(await p.locator('.resource .resourceOrigin:not([data-origin=sim])').count(),0)
  await p.click('#resourceOrigins [data-origin=all]')
  await p.selectOption('#resourceScene','@none')
  await p.selectOption('#resourceTime','unknown')
  assert.equal(await p.locator('.resource[data-scene]:not([data-scene=""])').count(),0)
  await p.selectOption('#resourceTime','all')
  await p.selectOption('#resourceScene','all')
  const dataset=await bags.nth(1).getAttribute('data-id')
  await p.fill('#resourceSearch',dataset)
  assert.equal(await bags.count(),1)
  await bags.first().click()
  await p.locator('#resourceDetail #quickView canvas').waitFor()
  assert.ok(p.url().endsWith('#library'))
  if(prefix){
    const preview=await p.waitForSelector('#resourceDetail #quickView canvas')
    await p.click('.preferences')
    await p.locator('dialog.preferences-modal[open]').waitFor()
    await p.keyboard.press('Escape')
    await p.locator('dialog.preferences-modal[open]').waitFor({state:'hidden'})
    assert.equal(await p.inputValue('#resourceSearch'),dataset)
    assert.equal(await p.getAttribute('#resourceList .chosen','data-id'),dataset)
    assert.ok(await preview.evaluate(el=>el.isConnected))
  }
  await p.locator('#resourceDetail details').filter({hasText:'传感器话题'}).locator('summary').click()
  assert.ok(await p.locator('#resourceDetail details[open] small').count()>0)
  await p.click('[aria-label=收起资源详情]')
  assert.equal(await p.locator('#resourceList .chosen').count(),1)
  await p.click('.togglePreview')
  await p.fill('#resourceSearch','')
  await p.click('#resourceTypes [data-type=map]')
  assert.equal(await bags.count(),0)
  const native=p.locator('.resource.map[data-id^="pcd-"]').first()
  if(await native.count()){
    await native.click()
    assert.equal(await p.locator('#resourceDetail [aria-label="重命名"]').count(),0)
    await p.click('#detailActions .dcPrimary')
    await p.locator('#localReview [download]').waitFor()
    // A standalone PCD can offer a local projection but never a navigation grid.
    const gridTab=p.getByRole('button',{name:'二维栅格',exact:true})
    const plan=p.getByRole('button',{name:'离线平面图',exact:true})
    await p.locator('#localReview .planInfo,#localReview [role=alert]').first().waitFor()
    if(await plan.count()){
      await plan.click()
      await p.getByRole('button',{name:'仅看地面',exact:true}).click()
      await p.getByRole('button',{name:'显示结构',exact:true}).click()
      await p.getByRole('button',{name:'三维点云',exact:true}).click()
    }else assert.ok(await gridTab.isDisabled())
    assert.equal(await p.getAttribute('#localReview .ws-switch button:last-child','aria-pressed'),'true')
    await p.click('#showLibrary')
    await p.locator('#resourceTypes').waitFor()
  }
  const grid=p.locator('.resource.map[data-grid=true]').first()
  if(await grid.count()){
    const mapName=await grid.locator('.resourceMain b').innerText()
    await grid.click()
    const top=await p.locator('#libraryScroll').evaluate(el=>el.scrollTop)
    await grid.dblclick()
    await p.locator('#localReview dd').first().waitFor()
    assert.equal(await p.innerText('.platform-head h1'),mapName)
    await p.getByRole('button',{name:'测距',exact:true}).click()
    await p.getByRole('button',{name:'复位',exact:true}).click()
    assert.equal(await p.getAttribute('.rail [data-page=replay]','aria-current'),'page')
    await p.waitForFunction(()=>{
      const c=document.querySelector('.mapReview canvas')
      if(!c?.width||!c.height)return false
      return c.getContext('2d').getImageData(0,0,c.width,c.height).data.some(x=>x!==0)
    })
    await p.click('#showLibrary')
    await p.locator('#resourceTypes').waitFor()
    assert.equal(await p.locator('.platform-head .ws-trail,#showLibrary').count(),0)
    assert.equal(await p.inputValue('#resourceScene'),'all')
    assert.equal(await p.getAttribute('#resourceTypes [aria-pressed=true]','data-type'),'map')
    assert.equal(await p.locator('.resource.chosen .resourceMain b').innerText(),mapName)
    assert.equal(await p.locator('#libraryScroll').evaluate(el=>el.scrollTop),top)
  }
  await p.click('#trash')
  await p.locator('#showLibrary').waitFor()
  await p.click('#showLibrary')
  await p.click('#resourceTypes [data-type=all]')
  assert.equal(await bags.count(),count)
  const lab=p.locator('.resource.sim:not([data-mode=grid])')
  if(await lab.count()){
    const openSim=async(resume=false)=>{
      await lab.first().dblclick()
      await p.locator('#localReview dd').first().waitFor()
      await p.locator('#localReview #world #three').waitFor()
      assert.equal(await p.getAttribute('#localReview #play','aria-label'),resume?'重播':'播放')
      if(resume)await p.locator('#localReview #seek').press('Home')
      await p.click('#localReview #nextScan')
      await p.waitForFunction(()=>!document.querySelector('#localReview #elapsed').textContent.startsWith('0.00 '))
      await p.getByRole('button',{name:'二维地图',exact:true}).click()
      await p.locator('#simMap').waitFor()
      await p.locator('#localReview #seek').press('End')
      assert.equal(await p.getAttribute('#localReview #play','aria-label'),'重播')
      await p.click('#showLibrary')
    }
    await openSim()
    await bags.first().dblclick()
    await p.locator('#recordingPanel #play').waitFor()
    await p.click('#showLibrary')
    await openSim(true)
  }
  await p.click('#resourceLayout [data-layout=cards]')
  await p.locator('.resource.bag canvas').first().waitFor()
  await p.click('#resourceLayout [data-layout=list]')
  await bags.first().click()
  await bags.nth(1).click({modifiers:['Control']})
  assert.ok(await p.isVisible('#bulk'))
  await p.getByRole('button',{name:'运行对比',exact:true}).click()
  await p.locator('#runCompare .runAlignment').waitFor({timeout:30000})
  assert.equal(await p.locator('#runCompare select[aria-label^=对比记录]').count(),2)
  await p.click('[aria-label=关闭运行对比]')
  await p.keyboard.press('Escape')
  let response=recording()
  await bags.first().dblclick()
  for(const [i,width] of [1360,390].entries()){
    await p.setViewportSize({width,height:840})
    if(i){
      response=recording()
      await p.selectOption('#bag',dataset)
      await p.waitForURL('**#view/'+dataset)
    }
    await p.locator('#play').waitFor()
    assert.equal(await p.getAttribute('#play','aria-label'),'播放')
    assert.equal(await p.innerText('.platform-head h1'),await p.locator('#bag option:checked').textContent())
    assert.ok(await p.locator('#ws-toggle').isVisible())
    const bar=p.locator('#recordingPanel #transportBar')
    const play=bar.locator('#play')
    await bar.locator('#playbackRate').click()
    await bar.getByRole('button',{name:'2×',exact:true}).click()
    assert.equal(await bar.locator('#playbackRate').innerText(),'2×')
    await bar.locator('#playbackRate').click()
    await p.keyboard.press('Escape')
    assert.equal(await bar.locator('#playbackRate').getAttribute('aria-expanded'),'false')
    await bar.locator('#seek').press('End')
    assert.equal(await play.getAttribute('aria-label'),'重播')
    await play.click()
    assert.equal(await play.getAttribute('aria-label'),'暂停')
    await play.click()
    assert.equal(await play.getAttribute('aria-label'),'播放')
    const loop=bar.getByRole('button',{name:'循环播放'})
    await loop.click()
    assert.equal(await loop.getAttribute('aria-pressed'),'true')
    await loop.click()
    const tracks=bar.getByRole('button',{name:'多轨时间轴'})
    await tracks.click()
    assert.ok(await bar.locator('.trackPane').isVisible())
    await tracks.click()
    await p.click('#analysisTabs button:nth-child(3)')
    const issue=p.locator('#issue button').first()
    assert.ok(await issue.isVisible())
    await issue.click()
    assert.equal(await issue.getAttribute('aria-current'),'true')
    const {quality}=await (await response).json()
    const gap=quality.issues.find(i=>i.stream==='cloud'&&i.reasons.includes('device_gap'))
    assert.ok(gap,'Expected a recording with a point cloud timestamp gap')
    assert.equal(await p.innerText('#qDevice'),quality.cloud.frames[gap.index-1].device_delta_ms.toFixed(2)+' ms')
    await p.click('#qMore')
    assert.ok(await p.isVisible('#qExtra'))
    assert.ok(await p.locator('#playSide').evaluate(el=>el.scrollWidth<=el.clientWidth))
    await p.click('#qMore')
    assert.ok(await p.isHidden('#qExtra'))
    if(!i){
      await p.setViewportSize({width:1280,height:720})
      assert.ok(await p.locator('#playSide').evaluate(el=>el.scrollHeight<=el.clientHeight))
      await p.setViewportSize({width,height:840})
    }
    assert.equal(await p.getAttribute('#play','aria-label'),'播放')
    assert.match(await p.innerText('#continuity'),/不连续/)
    await p.waitForFunction(()=>document.getElementById('qFrame').textContent===(
      '点云 #'+document.getElementById('cloud').dataset.frame) &&
      document.getElementById('cloudInfo').textContent.includes('pts'))
    await p.evaluate(()=>window.scrollTo(0,0))
    await p.screenshot({path:'.cache/replay-'+width+'.png'})
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    console.log(width,await p.innerText('#coverage'),await p.innerText('#scanTime'))
    const frame=await p.innerText('#scanTime')
    await p.click('#nextScan')
    assert.notEqual(await p.innerText('#scanTime'),frame)
    await p.click('#previousScan')
    assert.equal(await p.innerText('#scanTime'),frame)
    await p.click('#analysisTabs button:nth-child(2)')
    await p.locator('#topicPane #search').waitFor()
    await p.click('#showLibrary')
    await p.locator('.resource.bag').first().waitFor()
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await bags.nth(i).dblclick()
    await p.locator('#play').waitFor()
    await p.click('#analysisTabs button:nth-child(3)')
    assert.equal(await p.innerText('#scanTime'),frame)
  }
  await p.setViewportSize({width:1360,height:840})
  await p.goto(base+'/')
  await p.locator('#captureDuration').waitFor()
  assert.equal(await p.getAttribute('.rail [aria-current=page]','data-page'),'collect')
  assert.equal(await p.locator('#captureSource').count(),0)
  assert.equal(await p.inputValue('#captureDuration'),'0')
  await p.locator('#buildMap:checked').waitFor()
  await p.goto(base+'/?replay=latest#map/live')
  await p.locator('#taskStart').waitFor()
  // Exercise the PCD decoder and grid viewer even when no maps are installed.
  const onboardId='pcd-'+'a'.repeat(64)
  await p.route(base+'/maps/list',r=>r.fulfill({json:[
    {id:'points',mode:'pcd',name:'离线测试'},
    {id:onboardId,mode:'pcd',name:'机载室内点云'},
    {id:'walk',mode:'reference',name:'栅格地图',hasGrid:true,hasCloud:false},
  ]}))
  // Two horizontal planes in AS2 camera_init, where +Y is approximately up.
  const room=[]
  for(let x=-20;x<=20;x++)for(let z=-10;z<=10;z++){
    for(const y of [-.4,2.6])room.push([x/10,y,z/10].join(' '))
  }
  await p.route(base+'/maps/cloud?id='+onboardId,r=>r.fulfill({
    contentType:'application/vnd.pointcloud.pcd',
    body:'VERSION 0.7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\nWIDTH '+room.length+
      '\nHEIGHT 1\nPOINTS '+room.length+'\nDATA ascii\n'+room.join('\n')+'\n',
  }))
  await p.route(base+'/maps/cloud?id=points',r=>r.fulfill({
    contentType:'application/vnd.pointcloud.pcd',
    body:'VERSION 0.7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\nWIDTH 2\nHEIGHT 1\nPOINTS 2\nDATA ascii\n0 0 0\n1 1 1\n',
  }))
  await p.route(base+'/maps/grid?id=walk',r=>r.fulfill({json:{
    version:'test',origin:[0,0],resolution:.1,width:40,height:40,
    pixels:Array(1600).fill(254),cells:{free:1600,occupied:0},
  }}))
  await p.goto(base+'/?replay=latest#map/points')
  await p.locator('#mapCloud canvas').waitFor()
  assert.equal(await p.getAttribute('.rail [aria-current=page]','data-page'),'replay')
  await p.locator('#mapPlan').waitFor({state:'hidden'})
  await p.locator('#mapStats b',{hasText:'2'}).waitFor()
  await p.click('#mapCut')
  assert.equal(await p.getAttribute('#mapCut','aria-pressed'),'true')
  await p.selectOption('#mapChoice',onboardId)
  const showAll=p.getByRole('button',{name:'显示全部',exact:true})
  await showAll.waitFor()
  assert.ok(await p.locator('#mapCut').isHidden())
  await showAll.click()
  await p.getByRole('button',{name:'自动去顶',exact:true}).waitFor()
  await p.getByRole('button',{name:'内部视角',exact:true}).click()
  await p.getByRole('button',{name:'外部视角',exact:true}).waitFor()
  await p.click('#mapZoom [aria-label="重置视角"]')
  await showAll.waitFor()
  await p.selectOption('#mapChoice','walk')
  await p.waitForURL(base+'/?replay=latest#map/walk')
  await p.locator('[data-dim="2"][aria-pressed="true"]').waitFor()
  assert.ok(await p.locator('[data-dim="3"]').isDisabled())
  await p.locator('#mapPatrol').waitFor()
  const patrol=new URL(await p.getAttribute('#mapPatrol','href'),base)
  assert.equal(patrol.pathname,'/real')
  assert.equal(patrol.hash,'#patrol')
  assert.equal(patrol.searchParams.get('mapId'),'walk')
  assert.equal(await p.locator('#routePlanner,#mapPlanner').count(),0)
  assert.match(await p.getAttribute('.rail [data-page=map]','href'),/\/real#patrol$/)
  // The data views share a route, so changing only its hash must close the narrow rail too.
  await p.setViewportSize({width:820,height:680})
  await p.click('#ws-toggle')
  await p.click('.rail [data-page=replay]')
  await p.locator('#resourceImport').waitFor()
  assert.ok(await p.locator('.rail').isHidden())
})


// Two local Chrome peers. No signaling request can leave this page.
async function testMappingChannel(p,base){
  await p.route('**/live/status',route=>route.fulfill({json:{connected:false}}))
  await p.goto(new URL('/real',base).href)
  await p.locator('#live-form').waitFor({state:'attached'})
  await p.locator('.rail [data-page=collect]').click()
  await p.locator('#device-link').waitFor({state:'attached'})
  const session=()=>p.evaluate(async()=>{
    // Inspect the same Pinia instance as the UI without adding a production test hook.
    const rtc=document.body.__vue_app__.config.globalProperties.$pinia._s.get('rtc')
    const remote=new RTCPeerConnection({iceServers:[]})
    const log=[]
    let finish, command
    const result=new Promise(resolve=>{finish=resolve})
    remote.ondatachannel=({channel})=>{
      channel.onopen=()=>channel.send(JSON.stringify({type:'validation',data:'test'}))
      channel.onmessage=({data})=>{
        const m=JSON.parse(data)
        log.push([m.type,m.topic])
        if(m.type==='heartbeat')channel.send(data)
        if(m.type==='validation')channel.send(JSON.stringify({type:'validation',data:'Validation Ok.'}))
        if(m.type==='msg')channel.send(JSON.stringify({type:'msg',topic:'rt/uslam/server_log',data:'AS2MAP {}'}))
      }
    }
    // Invalid SDP must fail on loopback before any device discovery or signaling.
    await new Promise((resolve,reject)=>{
      const socket=new WebSocket('ws://'+location.host+'/rtc')
      socket.onopen=()=>socket.send(JSON.stringify({sdp:'invalid'}))
      socket.onmessage=({data})=>JSON.parse(data).error?resolve():reject(Error('invalid offer accepted'))
      socket.onerror=reject
      socket.onclose=()=>reject(Error('missing signaling response'))
    })
    const original=window.WebSocket
    window.WebSocket=class {
      constructor(){queueMicrotask(()=>this.onopen())}
      close(){}
      async send(body){
      const req=JSON.parse(body)
      const reply=data=>this.onmessage({data:JSON.stringify(data)})
      if(req.sdp){
        await remote.setRemoteDescription({type:'offer',sdp:req.sdp})
        await remote.setLocalDescription(await remote.createAnswer())
        if(remote.iceGatheringState!=='complete')await new Promise(resolve=>{
          remote.onicegatheringstatechange=()=>{if(remote.iceGatheringState==='complete')resolve()}
        })
        return reply({answer:remote.localDescription.toJSON()})
      }
      if(req.challenge)return reply({response:'test'})
      if(req.validated){
        reply({connected:true})
        reply({time:Date.now(),frames:[{type:'subscribe',topic:'rt/uslam/server_log'}]})
        command=()=>reply({time:Date.now(),frames:[{type:'msg',topic:'rt/uslam/client_command',data:'as2map/status'}]})
      }
      if(req.frames?.some(f=>f.data==='AS2MAP {}'))finish('ready')
      }
    }
    const timeout=setTimeout(()=>finish('timeout'),12000)
    try{
      await rtc.connect()
      await rtc.play(new AudioBuffer({length:1600,sampleRate:16000}))
      rtc.stopAudio()
      const topic='rt/uslam/server_log', received=[]
      const off=rtc.subscribe(topic,()=>received.push('removed'))
      const stop=rtc.subscribe(topic,frame=>received.push(frame.data))
      off()
      command()
      const status=await result
      stop()
      async function wait(selector){
        const start=performance.now()
        while(!document.querySelector(selector)){
          if(performance.now()-start>5000)throw Error('missing '+selector)
          await new Promise(requestAnimationFrame)
        }
      }
      for(let i=0;i<2;i++){
        document.querySelector('.rail [data-page=replay]').click()
        await wait('#resourceTypes')
        document.querySelector('.rail [data-page=collect]').click()
        await wait('#device-link')
        if(!rtc.connected)throw Error('route switch dropped WebRTC')
      }
      return [status,log,received]
    }finally{
      clearTimeout(timeout)
      rtc.close()
      remote.close()
      window.WebSocket=original
    }
  })
  const seen=await session()
  assert.equal(seen[0],'ready')
  assert.deepEqual(seen[1].filter(([,topic])=>topic==='rt/uslam/server_log'),[['subscribe','rt/uslam/server_log']])
  assert.deepEqual(seen[2],['AS2MAP {}'])
  assert.equal((await session())[0],'ready')
  assert.ok(seen[1].filter(([type])=>type==='msg').every(([,topic])=>topic==='rt/uslam/client_command'))
}
