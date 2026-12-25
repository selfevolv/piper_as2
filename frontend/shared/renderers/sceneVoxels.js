// Render-only grid cell centers in map coordinates. Never modify the PCD.
export const cellSize = .065

export function voxelGrid() {
  const cells = new Set()
  let centers = new Float32Array(3072)
  function accumulate(points, height = 0, onInsert) {
    for (let i = 0; i < points.length; i += 3) {
      const x = Math.floor(points[i] / cellSize)
      const y = Math.floor(points[i+1] / cellSize)
      const z = Math.floor((points[i+2] + height) / cellSize)
      if (!Number.isFinite(x+y+z)) continue
      const key = x+'/'+y+'/'+z
      if (cells.has(key)) continue
      const offset = cells.size * 3
      if (offset === centers.length) {
        const larger = new Float32Array(offset * 2)
        larger.set(centers)
        centers = larger
      }
      cells.add(key)
      centers[offset] = (x+.5)*cellSize
      centers[offset+1] = (y+.5)*cellSize
      centers[offset+2] = (z+.5)*cellSize
      onInsert?.(offset,i)
    }
  }
  return {
    accumulate,
    clear:()=>cells.clear(),
    get length(){return cells.size*3},
    get xyz(){return centers.subarray(0,cells.size*3)}
  }
}

export function sceneCloud() {
  const history=voxelGrid(), single=voxelGrid()
  let run, saved, last, height, time, cumulative, latest
  return (s, showHistory) => {
    const id = [s.scene,s.sceneVersion,s.run,s.phase==='mapping'?'mapping':s.id,s.elapsed!=null].join('/')
    const frame = s.previewXYZ
    const now = s.elapsed??s.t
    const reset = run!==id || saved!==s.cloud || height!==s.lidarHeight || now<time || frame?.seq<last
    const switched = cumulative!==showHistory
    time=now
    cumulative=showHistory
    if(reset){
      history.clear()
      if(s.cloud)history.accumulate(s.cloud,s.lidarHeight??.342)
      run=id
      saved=s.cloud
      height=s.lidarHeight
      last=latest=undefined
    }
    const fresh=frame&&frame.seq!==last
    if(!reset&&!switched&&!fresh)return
    const offset=reset||switched?0:history.length
    if(fresh){
      const raw=atob(frame.data)
      const bytes=new Uint8Array(raw.length)
      for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i)
      latest=new Float32Array(bytes.buffer)
      history.accumulate(latest)
      last=frame.seq
    }
    if(!showHistory&&latest){
      single.clear()
      if(s.cloud)single.accumulate(s.cloud,s.lidarHeight??.342)
      single.accumulate(latest)
      return {xyz:single.xyz,offset:0}
    }
    if(!reset&&!switched&&offset===history.length)return
    return {xyz:history.xyz,offset}
  }
}
