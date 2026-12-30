import * as T from 'three'
import {orbit,stage} from '../../shared/renderers/scene.js'
import {driveCamera,driveFov,driveHome,driveModel} from '../../shared/renderers/rig.js'
import {loadRig} from '../../shared/renderers/twin.js'
import {posture} from '../../shared/renderers/gait.js'

// Pure view: no subscription, polling or controller calls.
export async function init(signal, source, host){
  const rig = await loadRig()
  if (signal.aborted) return
  const neutral = posture({truth:[0,0,0], motion:{vx:0,vy:0,w:0,down:0,phase:0,hz:1}}).joints
  const {onResize,canvas,scene,camera,draw:render,dispose} = stage(host,{fov:driveFov,far:12,pixels:1.5})
  const view=driveModel(T,scene,rig)
  let last = ''
  const controls = orbit(canvas,draw,{home:driveHome,tilt:[-1.45,1.55],range:[.55,2.4]})
  function draw(){
    if (!signal.aborted && !document.hidden) render(positionCamera)
  }
  function positionCamera(){
    driveCamera(camera,[controls.azimuth,controls.elevation,controls.radius])
  }
  onResize(draw)
  signal.addEventListener('abort', dispose, {once:true})
  document.addEventListener('visibilitychange',draw,{signal})
  function update(data) {
    const low = data.lowstate
    const joints = data.connected && low?.fresh && !low.paused ? low.joints_rad : null
    const angles = data.connected && (data.state?.rpy_deg || (low?.fresh && !low.paused && low.rpy_deg))
    const tag = !data.connected ? '' :
      joints ? (angles ? '' : '仅关节') : angles ? '机身姿态 · 关节示意' : '等待数据'
    const mark = JSON.stringify([tag,angles,joints])
    if (last === mark) return
    last = mark
    source.value = tag
    view.update(angles?angles.map(T.MathUtils.degToRad):null,joints || neutral)
    draw()
  }
  return {update, setDark(on){view.setDark(on);draw()}, reset:() => controls.reset()}
}
