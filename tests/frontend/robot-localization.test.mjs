import test from 'node:test'
import assert from 'node:assert/strict'
import {createSSRApp,h} from 'vue'
import {renderToString} from 'vue/server-renderer'
import RobotLocalization,{mapObservation} from '../../frontend/navigation/mission/RobotLocalization.js'

const loc={mapId:'A',localized:true,tracking:'GICP',odometry:'robot_pose',score:.8432,globalMatch:{frames:10,search:'FFT'}}
const render=(patch={},changes={})=>{
  const state={connected:true,age:.2,mapId:'A',phase:'idle',runtime:{phase:'ready',odometryFilter:'EKF',localization:{...loc,...changes}},...patch}
  return renderToString(createSSRApp({render:()=>h(RobotLocalization,{state,mapId:'A'})}))
}

test('robot uses reported odometry, tracking and last global result',async()=>{
  const result=await render()
  for(const label of ['跟踪中','宇树 robot_pose + EKF','GICP','FFT · 10 帧','0.843'])assert.ok(result.includes(label))
  const legacy=await render({runtime:{phase:'ready',localization:{...loc,globalMatch:{frames:10}}}})
  assert.doesNotMatch(legacy,/FFT|EKF/)
  const pending=await render({mapId:null,phase:'localizing'},{odometry:'fastlio',globalMatch:null})
  assert.match(pending,/FAST-LIO2/)
  assert.doesNotMatch(pending,/robot_pose|跟踪中|10 帧/)
  assert.match(await render({},{error:'TF unavailable'}),/异常.*TF unavailable/)
})

test('stale, missing and mismatched snapshots cannot label the selected map',async()=>{
  for(const patch of [{connected:false},{age:3},{runtime:{}},{phase:'loading'},{mapId:'B'}])
    assert.doesNotMatch(await render(patch),/跟踪中|robot_pose|GICP/)
  assert.doesNotMatch(await render({},{mapId:'B'}),/跟踪中|robot_pose|GICP/)
})

test('planner outage keeps only current matching localization and never enables navigation',async()=>{
  const localization={...loc,pose:[3,2,1]}
  const state={connected:true,mapId:null,desiredMap:{id:'A'},phase:'interrupted',available:false,
    path:[[4,1]],runtime:{phase:'error',error:'SCAN exited',localization}}
  assert.match(await render(state),/定位跟踪中/)
  const view=mapObservation(state,'A')
  assert.deepEqual(view.pose,localization.pose)
  assert.deepEqual(view.path,[])
  assert.equal(view.available,false)
  assert.equal(mapObservation(state,'B'),null)
  assert.equal(mapObservation({...state,stale:true},'A').pose,null)
  localization.localized=false
  assert.equal(mapObservation(state,'A').pose,null)
})
