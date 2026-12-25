import {horizontalObjects} from './objects.js'
import {blur2} from 'd3-array'
import {contours} from 'd3-contour'
import {gridTransform} from '../../mapping/viewer/surface.js'

// Vertical coverage, in metres. Count distinct height slices so repeated
// observations of a tabletop or widely separated floor/ceiling returns
// cannot give them the same weight as a continuous upright surface.
export function structureContours(grid,xyz){
  const {width,height,pixels,resolution}=grid
  const {toCanvas}=gridTransform(grid)
  const columns=new Map(),slice=.2,bands=new Map(),step=.05
  for(let i=0;i<xyz.length;i+=3){
    const [u,v]=toCanvas([xyz[i],xyz[i+1]])
    const x=Math.floor(u),y=height-1-Math.floor(height-v)
    if(x<0||x>=width||y<0||y>=height)continue
    const k=y*width+x
    const z=Math.floor(xyz[i+2]/step)
    if(!bands.has(z))bands.set(z,new Set())
    bands.get(z).add(k)
    if(pixels[(height-1-y)*width+x]!==0)continue
    let heights=columns.get(k)
    if(!heights)columns.set(k,heights=new Set())
    heights.add(Math.floor(xyz[i+2]/slice))
  }
  const values=new Float32Array(pixels.length)
  for(const [k,heights] of columns)values[k]=heights.size*slice
  const lines=wallSegments(values,width,resolution)
  const objects=horizontalObjects(grid,bands,step,lines)
  // These are cartographic scales only. The occupancy mask is reapplied
  // when painting, including at openings narrower than the smoothing kernel.
  blur2({data:values,width,height},.05/resolution)
  const areas=contours().size([width,height]).contour(values,.8).coordinates
  // Soften the luminance within each class, keeping the classes distinct.
  const density=Float32Array.from(pixels,v=>v===0?1:0)
  blur2({data:density,width,height},.09/resolution)
  return {lines,areas,density,objects}
}

// Hough voting over tall columns only. Split each peak along its tangent,
// then prefer the longest supported runs over nearby duplicate fits.
function wallSegments(values,width,res){
  const points=[]
  for(let i=0;i<values.length;i++)if(values[i]>=1.6)
    points.push([i%width+.5,Math.floor(i/width)+.5])
  const radius=Math.max(1,.08/res),span=Math.max(4,.8/res)
  const candidates=[]
  for(let angle=0;angle<180;angle+=2){
    const c=Math.cos(angle*Math.PI/180),s=Math.sin(angle*Math.PI/180)
    const bins=new Map()
    for(const [x,y] of points){
      const d=Math.round((y*c-x*s)/radius)
      if(!bins.has(d))bins.set(d,[])
      bins.get(d).push(x*c+y*s)
    }
    for(const [d,ts] of bins){
      if(ts.length<span)continue
      ts.sort((a,b)=>a-b)
      for(let i=0,j=1;j<=ts.length;j++){
        if(j<ts.length&&ts[j]-ts[j-1]<=2*radius)continue
        const a=ts[i],b=ts[j-1],offset=d*radius
        if(b-a>=span&&j-i>=.8*(b-a))candidates.push({a,b,c,s,offset,score:(b-a)*(j-i)})
        i=j
      }
    }
  }
  candidates.sort((u,v)=>v.score-u.score)
  const lines=[],used=new Set()
  const stride=Math.ceil(width/radius)+10
  const key=(x,y)=>Math.floor(y/radius)*stride+Math.floor(x/radius)
  for(const {a,b,c,s,offset} of candidates){
    const xy=t=>[t*c-offset*s,t*s+offset*c]
    let covered=0
    for(let t=a;t<=b;t++){
      const [x,y]=xy(t)
      if(used.has(key(x,y)))covered++
    }
    if(covered>(b-a)/3)continue
    lines.push([...xy(a),...xy(b)])
    for(let t=a;t<=b;t++){
      const [x,y]=xy(t)
      const center=key(x,y)
      for(let j=-2;j<=2;j++)for(let i=-2;i<=2;i++)used.add(center+j*stride+i)
    }
  }
  return lines
}
