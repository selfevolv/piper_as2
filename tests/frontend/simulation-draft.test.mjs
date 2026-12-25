import test from 'node:test'
import assert from 'node:assert/strict'
import {useSimulationDraft,fromPlace} from '../../frontend/simulation/session/useSimulationDraft.js'
import {arena,sceneTargets} from '../../frontend/simulation/scenes/scenes.js'

const defaults=sceneTargets(arena)

test('simulation retains fractional headings and reference metadata only in the editor',()=>{
  const draft=useSimulationDraft(defaults)
  const place={pointId:'hall',x:1,y:2,yaw:33.25,action:'arrive'}
  draft.select(fromPlace(place))
  draft.syncDrafts(new Map([['hall',place]]),new Map([['hall',{...place,x:9}]]))
  const result=draft.places.value[0]
  assert.equal(result.pointId,'hall')
  assert.equal(result.action,'arrive')
  assert.ok(Math.abs(result.yaw-place.yaw)<1e-8)
  assert.deepEqual(Object.keys(draft.planTarget()),['x','y','yaw'])
  const frame={waypoints:[[1,2,0],[3,4,0]]}
  draft.restoreTask(frame)
  frame.waypoints[0][0]=9
  assert.equal(draft.places.value[0].x,1)
})

test('catalog updates reach both drafts without replacing task-specific poses',()=>{
  const draft=useSimulationDraft(defaults)
  const p={pointId:'door',x:1,y:2,yaw:45}
  draft.select(fromPlace(p))
  draft.edit.stops=[fromPlace({...p,yaw:null}),fromPlace({...p,x:8}),fromPlace({...p,pointId:'other'})]
  draft.syncDrafts(new Map([['door',p]]),new Map([['door',{x:3,y:4,yaw:90}]]))
  assert.deepEqual(draft.planTarget(),{x:3,y:4,yaw:90})
  draft.edit.patrol=true
  assert.deepEqual(draft.planTarget().waypoints,[{x:3,y:4,yaw:null},{x:8,y:2,yaw:90},{x:1,y:2,yaw:45}])
})

test('executor restore preserves free headings, order and loop count when matching a preview',()=>{
  const draft=useSimulationDraft(defaults)
  const task={waypoints:[[1,2,.42],[3,4,Math.PI/2]],auto_yaw:[true,false],loops:3}
  draft.restoreTask(task)
  assert.equal(draft.total.value,6)
  assert.deepEqual(draft.planTarget(),{waypoints:[{x:1,y:2,yaw:null},{x:3,y:4,yaw:90}],loops:3})
  assert.equal(draft.matchesTask(task),true)
  assert.equal(draft.matchesTask({...task,loops:2}),false)
  assert.equal(draft.matchesTask({...task,auto_yaw:[false,false]}),false)
  assert.equal(draft.matchesTask({...task,waypoints:[...task.waypoints].reverse()}),false)
  assert.equal(task.waypoints[0][2],.42)
})

test('reopening the draft keeps point IDs locally, map reset clears route and selection',()=>{
  const saved=useSimulationDraft(defaults)
  saved.select(fromPlace({x:1,y:2,yaw:45,pointId:'door'}))
  saved.edit.route='tour'
  const draft=useSimulationDraft(defaults,{...saved.edit})
  assert.equal(draft.places.value[0].yaw,45)
  assert.equal(draft.places.value[0].pointId,'door')
  assert.deepEqual(draft.planTarget(),{x:1,y:2,yaw:45})
  assert.equal(draft.reset(sceneTargets({geometry:true})),true)
  assert.deepEqual(draft.planTarget(),{x:0,y:0,yaw:0})
  assert.equal(draft.edit.route,null)
  assert.equal(draft.places.value[0].yaw,0)
  assert.equal(saved.edit.route,'tour')
  assert.equal(draft.reset(defaults),false)
})

test('single free goal stays distinct from an explicit zero; scan planner uses its own goal',()=>{
  const draft=useSimulationDraft(defaults)
  const task={goal:[1,2,0],auto_yaw:[true]}
  draft.restoreTask(task)
  assert.equal(draft.places.value[0].yaw,null)
  assert.equal(draft.matchesTask(task),true)
  assert.equal(draft.matchesTask({goal:task.goal}),false)
  assert.equal(draft.matchesTask({scanPlanner:true,goal:[0,0,0]}),true)
})
