import {workspaceLinks, workspaceRoute, patrolMap, patrolGrid} from '../../frontend/app/workspaceRoutes.js'
import {test} from 'node:test'
import {reactive,ref} from 'vue'
import {setImmediate as flush} from 'node:timers/promises'
import {useRoutePreview} from '../../frontend/navigation/map/routePreview.js'
import assert from 'node:assert/strict'
import {startPatrol} from '../../frontend/navigation/patrol/livePatrol.js'
import {captureExecution,matchesExecution} from '../../frontend/navigation/mission/executionSnapshot.js'
import {asStop,fromStop,matchesRoute} from '../../frontend/navigation/patrol/routeModel.js'
import {sameBinding} from '../../frontend/navigation/patrol/patrolStore.js'

test('only valid bindings for the same map revision match, independent of name',()=>{
  const map={kind:'grid',id:'hall',frame:'map',version:'a'.repeat(64)}
  assert.ok(sameBinding(map,{...map,name:'renamed'}))
  for(const change of [{kind:'scene'},{id:'lab'},{frame:'odom'},{version:'b'.repeat(64)}])
    assert.equal(sameBinding(map,{...map,...change}),false)
  const invalid={...map,version:''}
  assert.equal(sameBinding(invalid,invalid),false)
})

test('live commands distinguish zero from free heading and omit defaults',()=>{
  const points=[[1,2,''],[3,4,null],[5,6,'0'],[7,8,'-90']]
  const pose=[2,3,1]
  assert.deepEqual(startPatrol('hall',points,1,{pose}),{
    op:'start',mapId:'hall',waypoints:[[1,2,null],[3,4,null],[5,6,0],[7,8,-Math.PI/2]]
  })
  const command=startPatrol('hall',points,9,{returnHome:true,pose})
  assert.equal(command.loops,9)
  assert.deepEqual(command.returnPose,pose)
  pose[0]=99
  assert.equal(command.returnPose[0],2)
})

test('submitted labels and actions stay with the selected references, not coincident poses',()=>{
  const binding={id:'hall',version:'v1',frame:'map'}
  const route={id:'r',name:'Morning'}
  const catalog=[{id:'a',name:'A'},{id:'b',name:'B'}]
  const places=[{pointId:'b',x:2,y:3,yaw:null,action:'arrive'},{x:2,y:3,yaw:null,action:'wait'}]
  const snapshot=captureExecution(binding,route,places,2,catalog)
  binding.version='v2'
  route.name='Evening'
  catalog[1].name='renamed'
  places[1].x=6
  places[1].action='arrive'
  assert.equal(snapshot.route.name,'Morning')
  assert.equal(snapshot.stations[0].name,'B')
  assert.equal(snapshot.stations[1].name,undefined)
  assert.equal(snapshot.stations[1].action,'wait')
  const state={mapId:'hall',version:'v1',loops:2,waypoints:[[2,3,null],[2,3,null],[0,0,0]],returnHome:true}
  assert.ok(matchesExecution(snapshot,state))
  assert.equal(matchesExecution(snapshot,{...state,version:'v2'}),false)
  assert.equal(matchesExecution(snapshot,{...state,waypoints:[[2,3,0],...state.waypoints.slice(1)]}),false)
  const sim={mapId:'v1',loops:2,waypoints:[[2,3,1],[2,3,2]],auto_yaw:[true,true]}
  assert.ok(matchesExecution(snapshot,sim,true))
  assert.equal(matchesExecution(snapshot,{...sim,loops:1},true),false)
})

test('reject invalid live drafts before sending',()=>{
  const points=[[1,2,null]]
  for(const loops of [0,-1,1.5])assert.throws(()=>startPatrol('hall',points,loops,{}),/圈数/)
  assert.throws(()=>startPatrol('hall',points,1,{returnHome:true}),/定位/)
  assert.throws(()=>startPatrol('hall',[],1,{}),/巡检点/)
  for(const p of [[1,NaN,null],[1,2,'x']])assert.throws(()=>startPatrol('hall',[p],1,{}),/坐标/)
})

test('navigation links select the executor without sending a task',()=>{
  const real=workspaceLinks('real',false)
  const sim=workspaceLinks('sim',false)
  assert.equal(real.map,'/real#patrol')
  assert.equal(sim.map,'/simulation#nav')
  assert.equal(patrolMap(real,'hall #1'),'/real?mapId=hall%20%231#patrol')
  assert.equal(patrolMap(workspaceLinks('real',true),'hall'),'http://127.0.0.1:8765/real?mapId=hall#patrol')
  assert.ok(patrolGrid({id:'walk',mode:'reference'}))
  for(const m of [{source:'sim-recording'},{simulation:true},{mode:'slam'},{mode:'pcd'},{hasGrid:false}])
    assert.equal(patrolGrid(m),false)
})

test('navigation shares one workspace while the URL selects the executor',()=>{
  const real={env:'real',page:'patrol',active:'map'}
  const sim={...real,env:'sim'}
  assert.deepEqual(workspaceRoute({name:'driving',hash:'#patrol',query:{env:'sim'}}),real)
  assert.deepEqual(workspaceRoute({name:'navigation',hash:'#nav',query:{env:'real'}}),sim)
  assert.deepEqual(workspaceRoute({name:'navigation',path:'/lab',query:{}}),sim)
  for(const standalone of [false,true]){
    for(const {env,active} of [real,sim]){
      const url=new URL(workspaceLinks(env,standalone)[active],'http://localhost')
      assert.equal(url.search,'')
      assert.equal(url.pathname+url.hash,env==='real'?'/real#patrol':'/simulation#nav')
    }
  }
})

test('driving, simulation capture and physics keep their own surfaces',()=>{
  assert.deepEqual(workspaceRoute({name:'driving',query:{env:'sim'}}),
    {env:'real',page:'driving',active:'operate'})
  const route={name:'navigation',path:'/simulation',query:{}}
  assert.deepEqual(workspaceRoute(route),{env:'sim',page:'navigation',active:'operate'})
  assert.deepEqual(workspaceRoute({...route,hash:'#capture'}),{env:'sim',page:'navigation',active:'collect'})
  assert.deepEqual(workspaceRoute({...route,hash:'#nav',query:{mode:'mujoco'}}),
    {env:'sim',page:'physics',active:'operate'})
})

test('route edits discard late plans and chain free arrival headings on the current map',async t=>{
  const requests=[]
  t.mock.method(globalThis,'fetch',(_,options)=>new Promise(resolve=>{
    requests.push({...JSON.parse(options.body),reply:path=>resolve({ok:true,json:()=>({path,yaw:1.2})})})
  }))
  const props=reactive({state:{available:true,pathPreview:true,mapId:'hall'},grid:{},pose:[0,0,0]})
  const stops=ref([[0,0,null],[1,1,null]])
  const {paths}=useRoutePreview(props,stops)
  await flush()
  stops.value=[[0,0,null],[2,2,null]]
  await flush()
  requests[0].reply([[0,0],[1,1]])
  await flush()
  assert.deepEqual(paths.value,[])
  assert.deepEqual(requests[1].goal,[2,2,null])
  stops.value=[...stops.value,[3,3,0]]
  await flush()
  const segment=[[0,0],[0,2],[2,2]]
  requests[1].reply(segment)
  await flush()
  assert.deepEqual(paths.value,[segment])
  assert.deepEqual(requests[2].start,[2,2,1.2])
  props.state.mapId='lab'
  await flush()
  requests[2].reply([[2,2],[3,3]])
  await flush()
  assert.deepEqual(paths.value,[])
  assert.equal(requests[3].mapId,'lab')
  stops.value=[]
  requests[3].reply(segment)
})

test('mixed routes preserve link identity and local edits never change the source point',()=>{
  const pose={x:1,y:2,yaw:0}
  const catalog=new Map([['desk',{...pose,name:'前台'}]])
  const route={stops:[{pointId:'desk',action:'arrive'},{temporary:{...pose},action:'wait'}]}
  const list=route.stops.map(s=>fromStop(s,catalog))
  assert.equal(matchesRoute(route,list,catalog),true)
  assert.deepEqual(list.map(p=>asStop(p,catalog)),route.stops)
  list[0].yaw=null
  assert.equal(matchesRoute(route,list,catalog),false)
  assert.deepEqual(asStop(list[0],catalog),{temporary:{...pose,yaw:null},action:'arrive'})
  assert.equal(catalog.get('desk').yaw,0)
  catalog.get('desk').x=4
  assert.deepEqual(route.stops.map(s=>fromStop(s,catalog).x),[4,1])
})
