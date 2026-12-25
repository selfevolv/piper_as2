import {shallowRef} from 'vue'
import fallback from '../../../workstation/control/teleop/motion.json' with {type:'json'}

export const settled=frame=>[frame.speed,frame.yaw_rate].every(v=>Number.isFinite(v)&&Math.abs(v)<.02)

// Only the next gesture reads these magnitudes. No watcher dispatches a move.
export function createMotionSettings(config = {}) {
  const {defaults, limits} = config?.motion ?? fallback
  const speeds = shallowRef(Object.freeze([...defaults]))
  function setSpeeds(next) {
    if (!Array.isArray(next) || next.length !== 3 || !limits.every((limit,i) =>
      Number.isFinite(next[i]) && next[i] > 0 && next[i] <= limit)) return false
    speeds.value = Object.freeze([...next])
    return true
  }
  return {speeds, limits, defaults, setSpeeds, resetSpeeds:()=>setSpeeds(defaults)}
}

export const motionAxes = [['W','S'],['Q','E'],['A','D']]
// The order here defines both rows on every control surface.
export const directions = {
  Q:{command:'left',label:'左移',path:'M20 12H4m7-7-7 7 7 7'},
  W:{command:'forward',label:'前进',path:'M12 20V4M5 11l7-7 7 7'},
  E:{command:'right',label:'右移',path:'M4 12h16m-7-7 7 7-7 7'},
  A:{command:'turn-left',label:'左转',path:'M4 5v6h6M4 11a8 8 0 1 1 2 7'},
  S:{command:'back',label:'后退',path:'M12 4v16M5 13l7 7 7-7'},
  D:{command:'turn-right',label:'右转',path:'M20 5v6h-6m6 0a8 8 0 1 0-2 7'},
}

export const motionButtons = Object.fromEntries([
  ...Object.entries(directions).map(([key,action])=>['Key'+key,{...action, key, group:'translation'}]),
  ['Space',{command:'stop',label:'停止移动',group:'gripper'}],
])

export const motionCodes = Object.keys(motionButtons)
export const keyCap = code => code==='Space'?'空格':code.replace(/^(Key|Digit)/,'')
