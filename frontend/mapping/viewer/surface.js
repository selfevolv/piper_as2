import {knownArea} from '../../shared/renderers/mapView.js'

// ROS map origin is the lower-left corner. Canvas Y increases downwards.
export function gridTransform(grid,left=0,bottom=grid.height,scale=1/grid.resolution){
  const [x,y]=grid.origin, yaw=grid.yaw||0
  const c=Math.cos(yaw),s=Math.sin(yaw)
  return {
    toCanvas([u,v]){
      return [left+((u-x)*c+(v-y)*s)*scale,bottom-((v-y)*c-(u-x)*s)*scale]
    },
    toMap(u,v){
      const a=(u-left)/scale,b=(bottom-v)/scale
      return [x+a*c-b*s,y+a*s+b*c]
    }
  }
}

// The map server sends XY and XYZ in map coordinates. Grid yaw belongs
// only to the raster transform. A missing Z is not a ground measurement.
export function gridTrack(grid,dimension){
  const points=dimension===3?grid?.track3d:grid?.track
  return Array.isArray(points)&&points.every(p=>Array.isArray(p)&&p.length===dimension&&p.every(Number.isFinite))?points:[]
}

// Count lidar samples, including repeated visits. This is not a clearance test.
export function trackOccupancy(grid){
  const points=gridTrack(grid,2)
  if(!points.length||grid.pixels?.length!==grid.width*grid.height)return null
  const {toCanvas}=gridTransform(grid,0,0)
  let occupied=0,inside=0
  for(const point of points){
    const [u,v]=toCanvas(point),x=Math.floor(u),y=Math.floor(-v)
    if(x<0||x>=grid.width||y<0||y>=grid.height)continue
    inside++
    if(grid.pixels[y*grid.width+x]===0)occupied++
  }
  return inside?{occupied,inside}:null
}

export function drawTrack(ctx,points,project,color){
  if(!points.length)return
  ctx.strokeStyle=color;ctx.lineWidth=2.5;ctx.beginPath()
  let last
  for(const point of points){
    last=project(point)
    ctx.lineTo(...last)
  }
  ctx.stroke()
  ctx.fillStyle=color;ctx.strokeStyle='#fff';ctx.beginPath()
  ctx.arc(...last,4,0,Math.PI*2);ctx.fill();ctx.stroke()
}

export function gridTile({width,height,pixels,offline},occupied,unknown,free=0xffffffff,object=unknown){
  const tile=document.createElement('canvas'),ctx=tile.getContext('2d')
  tile.width=width;tile.height=height
  const image=ctx.createImageData(width,height),out=new Uint32Array(image.data.buffer)
  for(let y=0;y<height;y++)for(let x=0;x<width;x++){
    const v=pixels[(height-1-y)*width+x]
    out[y*width+x]=v===0?occupied:v===254?free:v===64?object:offline&&v===192?0xffbdb342:offline&&v===96?0xff468bef:unknown
  }
  ctx.putImageData(image,0,0)
  return tile
}

// Canvas ImageData packed as little-endian RGBA. Transparent margins for cards.
export function mapTile(grid,dark,transparent=false){
  if(grid.offline)return gridTile(grid,0xff493122,0xffd9d3cb,0xfffaffff,0xffad9370)
  return dark?gridTile(grid,0xffe5d0b9,transparent?0:0xff372313,0xff4f3921)
    :gridTile(grid,0xff684326,transparent?0:0xffede6dd)
}
export function surface(dom,canvas,label,interactive,thumbnail=false,dark=false){
  const ctx=canvas.getContext('2d')
  let z=1,x=0,y=0,orbitView={azimuth:.49-Math.PI/2,elevation:.58},drag,grid,data,box,measuring=false,marks=[],track=true,dim=2,dead=false
  function draw(){
    const w=dom.clientWidth,h=dom.clientHeight
    if(dead||!w||!h)return
    const d=Math.min(2,devicePixelRatio)
    canvas.width=w*d;canvas.height=h*d;ctx.scale(d,d)
    const cx=w/2+x,cy=h/2+y
    if(dim===2&&grid){
      const g=grid,frame=g.framePixels
      const margin=thumbnail?16:30
      const s=Math.min(Math.max(1,w-margin)/frame.width,Math.max(1,h-margin)/frame.height)*z
      const l=cx-frame.cx*s,b=cy+frame.cy*s,k=s/g.resolution
      box=gridTransform(g,l,b,k)
      ctx.imageSmoothingEnabled=false
      ctx.drawImage(g.tile,l,b-g.height*s,g.width*s,g.height*s)
      if(track)drawTrack(ctx,gridTrack(g,2),box.toCanvas,dark?'#79afff':'#2063e1')
      const ruler=marks.map(box.toCanvas)
      ctx.beginPath();ctx.strokeStyle=ctx.fillStyle='#e27512';ctx.lineWidth=2
      for(const [u,v] of ruler)ctx.lineTo(u,v)
      ctx.stroke()
      for(const [u,v] of ruler){ctx.beginPath();ctx.arc(u,v,4,0,Math.PI*2);ctx.fill()}
      if(marks.length===2)label.value='距离 '+Math.hypot(marks[1][0]-marks[0][0],marks[1][1]-marks[0][1]).toFixed(3)+' m'
      return
    }
    if(!data?.length)return
    const az=orbitView.azimuth+Math.PI/2,tilt=orbitView.elevation
    const co=Math.cos(az),si=Math.sin(az),st=Math.sin(tilt),ct=Math.cos(tilt),pts=[]
    const project=(a,b,c)=>[co*a+si*b,st*(si*a-co*b)-ct*c,c]
    for(let i=0;i<data.length;i+=3){
      const a=data[i],b=data[i+1],c=data[i+2]
      if(Number.isFinite(a+b+c))pts.push(project(a,b,c))
    }
    if(!pts.length)return
    const route=gridTrack(grid,3).map(p=>project(...p))
    // Toggling the overlay must not move the camera.
    const ranges=[0,1,2].map(j=>{
      const vs=pts.map(p=>p[j])
      if(j!==2)for(const p of route)vs.push(p[j])
      vs.sort((a,b)=>a-b)
      const n=grid?0:Math.floor(vs.length*.005)
      return [(vs[n]+vs[vs.length-1-n])/2,Math.max(.01,vs[vs.length-1-n]-vs[n])]
    })
    const [[a,dx],[b,dy],[c,dz]]=ranges,k=.83*z*Math.min(w/dx,h/dy)
    const palette=Array.from({length:64},(_,j)=>'hsl('+(201-j*1.9)+' 90% 63%)')
    const screen=([u,v])=>[cx+(u-a)*k,cy+(v-b)*k]
    for(const [u,v,t] of pts){
      ctx.fillStyle=palette[Math.min(63,Math.max(0,Math.floor(32+(t-c)/dz*63)))]
      ctx.fillRect(cx+(u-a)*k,cy+(v-b)*k,1.8,1.8)
    }
    if(track)drawTrack(ctx,route,screen,dark?'#57e4ff':'#006e97')
  }
  function reset(){
    z=1;x=y=0;marks=[];label.value=''
    orbitView={azimuth:.49-Math.PI/2,elevation:.58}
    draw()
  }
  const resize=new ResizeObserver(draw)
  resize.observe(dom)
  if(interactive){
    const xy=e=>box.toMap(e.offsetX,e.offsetY)
    canvas.onwheel=e=>{e.preventDefault();z=Math.max(.1,Math.min(30,z*Math.exp(-e.deltaY*.001)));draw()}
    canvas.onpointerdown=e=>{
      if(dim===2&&measuring&&box){if(marks.length===2)marks=[];marks.push(xy(e));draw();return}
      drag=[e.clientX,e.clientY];canvas.setPointerCapture(e.pointerId)
    }
    canvas.onlostpointercapture=canvas.onpointerup=()=>{drag=null}
    canvas.onpointermove=e=>{
      if(drag){
        const dx=e.clientX-drag[0],dy=e.clientY-drag[1]
        if(dim===3&&!e.shiftKey){
          orbitView.azimuth-=dx*.009
          orbitView.elevation=Math.max(-1.57,Math.min(1.57,orbitView.elevation+dy*.009))
        }else{x+=dx;y+=dy}
        drag=[e.clientX,e.clientY];draw()
      }
      if(dim===2&&box&&marks.length!==2)label.value=xy(e).map((n,i)=>'XY'[i]+' '+n.toFixed(2)).join('　')+' m　'+Math.round(z*100)+'%'
    }
    canvas.ondblclick=reset
  }
  return {
    theme(value){
      dark=value
      if(grid)grid.tile=mapTile(grid,dark,thumbnail)
      draw()
    },
    grid(g){
      // Fit all known cells, including walls beyond the traversable floor, in the picker.
      const tile=mapTile(g,dark,thumbnail)
      const {width,height}=g
      const area=thumbnail&&knownArea(width,height,1,[0,0],0,i=>g.pixels[i]===254||g.pixels[i]===0)
      const framePixels=area||{width,height,cx:width/2,cy:height/2}
      grid={yaw:0,...g,tile,framePixels};draw()
    },
    cloud(points){
      data=sample(points);dim=3;reset()
    },
    dimension(n){dim=n;measuring=false;reset()},
    track(on){track=on;draw()},measure(on){measuring=on;marks=[];label.value='';draw()},
    reset,dispose(){dead=true;resize.disconnect()}
  }
}
function sample(raw){
  const stride=Math.max(1,Math.ceil(raw.length/180000))*3
  if(stride===3)return raw
  const points=new Float32Array(Math.ceil(raw.length/stride)*3)
  for(let i=0,j=0;i<raw.length;i+=stride,j+=3)points.set(raw.subarray(i,i+3),j)
  return points
}
