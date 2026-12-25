import {wallStrokeMetres} from './objects.js'
import {computed,ref,shallowRef,watch} from 'vue'
import {mapCloud} from '../../perception/cloud/pcd.js'
import {gridTile,gridTransform} from '../../mapping/viewer/surface.js'
import {darkView} from '../../shared/renderers/viewTheme.js'

export function useStructure(props){
  const frame=shallowRef(null),error=ref(''),retry=ref(0),outline=shallowRef(null)
  watch([()=>props.cloudMap?.id,()=>props.cloudMap?.staticPoints,()=>props.grid,retry],async([id,count,grid],_,cleanup)=>{
    const request=new AbortController()
    let worker
    cleanup(()=>{request.abort();worker?.terminate()})
    error.value=''
    frame.value=null
    outline.value=null
    if(!id)return
    try{
      const xyz=await mapCloud(id,count,request.signal,'/sensors/maps/')
      if(request.signal.aborted)return
      frame.value={xyz,step:count?props.cloudMap.staticStep||0:0,cameraInit:false,mapFrame:true}
      worker=new Worker(new URL('./structure.worker.js',import.meta.url),{type:'module'})
      worker.onmessage=({data})=>{
        worker.terminate()
        if(request.signal.aborted||(!data.areas.length&&!data.lines.length&&!data.objects.length))return
        const path=new Path2D()
        for(const polygon of data.areas)for(const ring of polygon){
          path.moveTo(...ring[0])
          for(let i=1;i<ring.length;i++)path.lineTo(...ring[i])
          path.closePath()
        }
        const walls=new Path2D()
        for(const [x,y,u,v] of data.lines){
          walls.moveTo(x,y)
          walls.lineTo(u,v)
        }
        const objects=new Path2D()
        for(const {x,y,w,h,angle} of data.objects){
          const face=new Path2D()
          face.roundRect(-w/2,-h/2,w,h,Math.min(w/6,h/6,.055/grid.resolution))
          objects.addPath(face,new DOMMatrix().translate(x,y).rotate(angle*180/Math.PI))
        }
        outline.value={path,walls,faces:data.objects,objects:data.objects.length?objects:null,density:data.density}
      }
      worker.onerror=()=>worker.terminate()
      const {width,height,resolution,origin,yaw,pixels}=grid
      const cells=Uint8Array.from(pixels)
      worker.postMessage({grid:{width,height,resolution,origin:Array.from(origin),yaw,pixels:cells},xyz},[cells.buffer])
    }catch(e){if(!request.signal.aborted)error.value=e.message}
  },{immediate:true})

  const structure=computed(()=>{
    if(!outline.value)return null
    const {path,walls,objects,density,faces}=outline.value
    const dark=darkView.value,grid=props.grid
    const tile=dark?gridTile(grid,0xff726354,0,0xff513e30):gridTile(grid,0xffa99985,0,0xffffffff)
    const ctx=tile.getContext('2d')
    const image=ctx.getImageData(0,0,grid.width,grid.height)
    for(let i=0;i<density.length;i++){
      if(grid.pixels[i]===127)continue
      const k=((grid.height-1-Math.floor(i/grid.width))*grid.width+i%grid.width)*4
      const shade=grid.pixels[i]===0?(dark?1:-1)*density[i]*24:-density[i]*32
      for(let channel=0;channel<3;channel++)image.data[k+channel]+=shade
    }
    ctx.putImageData(image,0,0)
    const mask=new Path2D()
    for(let y=0;y<grid.height;y++){
      const row=y*grid.width
      for(let x=0;x<grid.width;x++){
        if(grid.pixels[row+x]!==0)continue
        const start=x
        while(x+1<grid.width&&grid.pixels[row+x+1]===0)x++
        mask.rect(start,grid.height-1-y,x-start+1,1)
      }
    }
    const {toCanvas}=gridTransform(grid)
    function measure(point){
      const [u,v]=toCanvas(point)
      for(const {x,y,w,h,angle,elevation} of faces){
        const c=Math.cos(angle),s=Math.sin(angle),dx=u-x,dy=v-y
        if(Math.abs(dx*c+dy*s)>w/2||Math.abs(dy*c-dx*s)>h/2)continue
        const size=[Math.max(w,h),Math.min(w,h)].map(n=>(n*grid.resolution).toFixed(2))
        return '约 '+size.join(' × ')+' m · 离地约 '+elevation.toFixed(2)+' m'
      }
      return ''
    }
    return {tile,objects,measure,background:dark?null:"#d8e1eb",draw(ctx,scale,showObjects){
      ctx.scale(scale,scale)
      ctx.save()
      ctx.clip(mask)
      ctx.lineJoin='round'
      ctx.fillStyle=dark?'#8799a9':'#62768a'
      ctx.fill(path,'evenodd')
      ctx.strokeStyle=dark?'#a6b6c4':'#516980'
      ctx.lineWidth=Math.min(.65,.9/scale)
      ctx.stroke(path)
      if(showObjects&&objects){
        ctx.fillStyle=dark?'#506977':'#95aab4'
        ctx.fill(objects)
      }
      ctx.strokeStyle=dark?'#e4ecf3':'#20374e'
      ctx.lineWidth=wallStrokeMetres/grid.resolution
      ctx.lineCap='round'
      ctx.stroke(walls)
      ctx.restore()
      // Thin silhouettes follow surfaces above the floor. Their opaque fill
      // remains restricted to occupied cells, like the wall layer.
      if(showObjects&&objects){
        ctx.fillStyle=dark?'rgba(99,158,174,.32)':'rgba(55,132,145,.16)'
        ctx.fill(objects)
        ctx.lineWidth=Math.min(.6,1.45/scale)
        ctx.strokeStyle=dark?'#b1d8dc':'#285e70'
        ctx.stroke(objects)
      }
    }}
  })
  return {frame,error,retry,structure}
}
