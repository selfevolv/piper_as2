export const arena={id:'arena',name:'室内实验场'}
export const gridResolution=res=>res>0?+(res*100).toFixed(2)+' cm / 格':''
// MuJoCo uses the range limit as the sentinel for a beam without a return.
export const laserHit=r=>r>=.08&&r<15

export async function sceneCatalog(signal){
  const r=await fetch('/api/scenes',{signal:AbortSignal.any([signal,AbortSignal.timeout(5000)]),cache:'no-store'})
  if(!r.ok)throw Error('无法读取场景目录')
  const {scenes}=await r.json()
  return [arena,...scenes.filter(s=>s.id!==arena.id)]
}

export function sceneFor(catalog,frame){
  if(!frame?.scene||frame.scene===arena.id)return arena
  return catalog.find(s=>s.id===frame.scene&&(!frame.sceneVersion||frame.sceneVersion===s.version))
}

const indoorGoals=[
  [[5,0,90],'东侧工位'],[[-1.4,0,180],'西侧入口'],[[3.25,2,0],'北侧通道']
]
export function sceneTargets(scene){
  if(scene.geometry)return {presets:[{value:'0,0,0',label:'初始位置'}],example:[],selected:[0,0,0],preset:'0,0,0'}
  const indoor=scene.id===arena.id
  const goals=indoor?indoorGoals:[[scene.goal,'巷道目标']]
  const presets=[...goals,[[0,0,0],'初始位置']].map(([goal,label])=>({value:goal.join(','),label}))
  const [x,y,yaw]=goals[0][0]
  const patrol=(indoor?[[0,.85],[0,1.65]]:scene.patrol).map(([a,b])=>[a,b,null])
  return {presets,example:patrol,selected:[x,y,yaw*Math.PI/180],preset:presets[0].value}
}

// World coordinates refer to the SW cell corner, values to the cell centre.
// Renormalize at the mine boundary. Never bridge a missing floor with zeroes.
export function elevations({x,y,w,h,res},bytes){
  if(bytes.byteLength!==w*h*4)throw Error('场景高程数据不完整')
  const heights=new Float32Array(bytes)
  return (u,v)=>{
    const a=(u-x)/res-.5,b=(v-y)/res-.5
    const left=Math.floor(a),bottom=Math.floor(b)
    let sum=0,weight=0
    for(let j=bottom;j<=bottom+1;j++)for(let i=left;i<=left+1;i++){
      if(i<0||j<0||i>=w||j>=h)continue
      const z=heights[j*w+i]
      if(!Number.isFinite(z))continue
      const k=(1-Math.abs(a-i))*(1-Math.abs(b-j))
      sum+=z*k;weight+=k
    }
    return weight?sum/weight:undefined
  }
}
