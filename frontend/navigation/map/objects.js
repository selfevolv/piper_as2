export const wallStrokeMetres=.105

// Planar object proposals in canvas cells. Keep all returns above free
// cells: an elevated surface and a clear floor can share the same XY.
export function horizontalObjects(grid,bands,step,lines){
  const {width,height,pixels,resolution:res}=grid
  // Display-scale heuristics only, never occupancy or planning inputs.
  const candidates=[]
  const radius=Math.max(1,Math.round(.1/res))
  const cell=k=>pixels[(height-1-Math.floor(k/width))*width+k%width]
  // The ceiling can have more returns than the floor. Use the median
  // lowest return in known free cells as the ground reference.
  const levels=[...bands.keys()].sort((a,b)=>a-b)
  const lowest=new Map(),highest=new Map()
  for(const z of levels)for(const k of bands.get(z))if(cell(k)===254){
    if(!lowest.has(k))lowest.set(k,z)
    highest.set(k,z)
  }
  if(!lowest.size)return []
  // Insertion order is ascending because levels are traversed bottom up.
  const floor=[...lowest.values()][Math.floor(lowest.size/2)]
  const top=[...highest.values()].sort((a,b)=>a-b)[Math.floor(highest.size/2)]
  const ceiling=(top-floor)*step>1.8?top:Infinity
  for(const z of levels){
    if((z-floor)*step<=.2||(ceiling-z)*step<=.2)continue
    const patch=new Set()
    for(let i=z-1;i<=z+1;i++)for(const k of bands.get(i)||[]){
      if(patch.has(k))continue
      // Discount vertical faces running through the same height band.
      if((bands.get(z-3)?.has(k)||bands.get(z-4)?.has(k))&&
         (bands.get(z+3)?.has(k)||bands.get(z+4)?.has(k)))continue
      patch.add(k)
    }
    if(patch.size*res*res<.12)continue
    const core=new Set()
    for(const k of patch){
      const x=k%width,y=Math.floor(k/width)
      let count=0
      for(let j=Math.max(0,y-radius);j<=Math.min(height-1,y+radius);j++)
        for(let i=Math.max(0,x-radius);i<=Math.min(width-1,x+radius);i++)if(patch.has(j*width+i))count++
      if(count>=.68*(2*radius+1)**2)core.add(k)
    }
    for(const seed of core){
      const cells=[seed]
      core.delete(seed)
      for(const k of cells){
        for(const n of [k-1,k+1,k-width,k+width]){
          if(Math.abs(k%width-n%width)<=1&&core.delete(n))cells.push(n)
        }
      }
      if(cells.length*res*res<.12||cells.filter(k=>cell(k)===0).length<cells.length*.45)continue
      const rect=fitSurface(cells,width)
      if(rect.w*res<.25||rect.h*res<.25||cells.length<rect.w*rect.h*.65)continue
      if(lines.some(line=>crossesWall(rect,line,wallStrokeMetres/res)))continue
      const footprint=interior(rect,width,height)
      const supported=footprint.filter(k=>patch.has(k))
      if(!supported.length||supported.length<footprint.length*.75)continue
      // Measure the median observed surface, not the centre of the search band.
      const heights=[]
      for(let i=z-1;i<=z+1;i++)for(const k of supported)if(bands.get(i)?.has(k))heights.push(i)
      const elevation=(heights[Math.floor(heights.length/2)]-floor)*step
      candidates.push({rect,footprint,support:supported.length,elevation})
    }
  }
  // Suppress duplicates by footprint, even when separate height slices
  // contain different samples of the same surface.
  const objects=[],used=new Set()
  for(const {rect,footprint,elevation} of candidates.sort((a,b)=>b.support-a.support)){
    if(footprint.some(k=>used.has(k)))continue
    for(const k of footprint)used.add(k)
    objects.push({...rect,elevation})
  }
  return objects
}

function interior({x,y,w,h,angle},width,height){
  const r=Math.hypot(w,h)/2,c=Math.cos(angle),s=Math.sin(angle)
  const keys=[]
  for(let j=Math.max(0,Math.floor(y-r));j<Math.min(height,y+r);j++)
    for(let i=Math.max(0,Math.floor(x-r));i<Math.min(width,x+r);i++){
      const dx=i+.5-x,dy=j+.5-y
      if(Math.abs(dx*c+dy*s)<=w/2&&Math.abs(dy*c-dx*s)<=h/2)keys.push(j*width+i)
    }
  return keys
}

// Separating axes of an oriented rectangle and a wall segment.
function crossesWall({x,y,w,h,angle},[a,b,u,v],thickness){
  w+=thickness;h+=thickness
  const c=Math.cos(angle),s=Math.sin(angle)
  const dx=(u-a)/2,dy=(v-b)/2,mx=a+dx-x,my=b+dy-y
  return Math.abs(c*mx+s*my)<=w/2+Math.abs(c*dx+s*dy)
    &&Math.abs(c*my-s*mx)<=h/2+Math.abs(c*dy-s*dx)
    &&Math.abs(dx*my-dy*mx)<=w/2*Math.abs(c*dy-s*dx)+h/2*Math.abs(c*dx+s*dy)
}

// Fit the minimum-area frame after trimming isolated edge outliers.
function fitSurface(cells,width){
  let best
  for(let deg=-45;deg<45;deg+=3){
    const angle=deg*Math.PI/180,c=Math.cos(angle),s=Math.sin(angle)
    const u=[],v=[]
    for(const k of cells){
      const x=k%width+.5,y=Math.floor(k/width)+.5
      u.push(x*c+y*s);v.push(y*c-x*s)
    }
    u.sort((a,b)=>a-b);v.sort((a,b)=>a-b)
    const i=Math.floor(cells.length*.025),j=cells.length-1-i
    const a=(u[i]+u[j])/2,b=(v[i]+v[j])/2,w=u[j]-u[i]+1,h=v[j]-v[i]+1
    if(!best||w*h<best.w*best.h)best={x:a*c-b*s,y:a*s+b*c,w,h,angle}
  }
  return best
}
