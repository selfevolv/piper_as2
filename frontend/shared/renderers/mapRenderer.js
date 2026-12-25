import {watch} from 'vue'
import {darkView,viewBackground} from './viewTheme.js'
import * as T from 'three'
import {gridTransform,mapTile,gridTrack,drawTrack} from '../../mapping/viewer/surface.js'
import {stage,dragView,groundGrid,orbit,mapLayer,trajectory} from './scene.js'

export function renderer(scaleLabel,cut,{canvas,cloud:container,viewport,scale:scaleBar}){
  const ctx=canvas.getContext('2d')
  let tile,showTrack=true
  let grid,dim=2,tx=0,ty=0,scene3d,cloud,route,reference
  const controls=orbit(container,draw,{home:[-1.08,.8,1],tilt:[.02,1.56],range:[1/12,4],step:.008})
  function draw(){
    const w=canvas.clientWidth,h=canvas.clientHeight
    if(dim===3){
      if(!scene3d)return
      const {camera,dom}=scene3d
      const [x,y,z,r]=reference||[0,0,0,5],d=r*controls.radius*Math.max(1,dom.clientHeight/Math.max(1,dom.clientWidth))
      camera.position.set(x,y,z).add(controls.offset(d))
      camera.lookAt(x,y,z)
      return scene3d.draw()
    }
    if(!w||!h)return
    const dpr=Math.min(2,window.devicePixelRatio)
    canvas.width=w*dpr;canvas.height=h*dpr
    ctx.scale(dpr,dpr)
    const cx=w/2+tx,cy=h/2+ty
    const scale=(grid?Math.min((w-64)/grid.width,(h-90)/grid.height):24)/controls.radius
    const step=grid?scale/grid.resolution:48
    const unit=2**Math.floor(Math.log2(90/step)),spacing=unit*step
    ctx.strokeStyle=darkView.value?'#26374a':'#dae5f1';ctx.beginPath()
    for(let x=cx%spacing;x<w;x+=spacing){ctx.moveTo(x,0);ctx.lineTo(x,h)}
    for(let y=cy%spacing;y<h;y+=spacing){ctx.moveTo(0,y);ctx.lineTo(w,y)}
    ctx.stroke()
    if(!grid){scaleLabel.value='';return}
    const left=cx-grid.width*scale/2,top=cy-grid.height*scale/2
    ctx.imageSmoothingEnabled=false
    ctx.drawImage(tile,left,top,grid.width*scale,grid.height*scale)
    if(showTrack){
      const transform=gridTransform(grid,left,top+grid.height*scale,step)
      drawTrack(ctx,gridTrack(grid,2),transform.toCanvas,darkView.value?'#79afff':'#2562d0')
    }
    const length=[.01,.02,.05,.1,.2,.5,1,2,5,10,20,50].filter(n=>n*step<=110).pop()||.01
    scaleBar.style.setProperty('--scale',length*step+'px')
    scaleLabel.value=length>=1?length+' m':Math.round(length*100)+' cm'
  }
  function reset(){tx=ty=0;controls.reset()}
  dragView(canvas,(dx,dy)=>{tx+=dx;ty+=dy;draw()},delta=>controls.zoom(Math.exp(delta)))
  const resize=new ResizeObserver(draw)
  resize.observe(viewport)
  resize.observe(container) // The first preview can arrive before Vue reveals the 3D canvas.
  function clip(){
    cloud?.cut(cut.value?1.6:null)
    draw()
  }
  function renderCloud(points,step=0){
    if(!scene3d){
      scene3d=stage(container,{bg:viewBackground.value})
      const {scene}=scene3d
      groundGrid(scene,60,60,0x42607e,0x243852,-.035)
      cloud=mapLayer(scene3d)
      cloud.cut(cut.value?1.6:null)
      route=trajectory(scene,0x57e4ff)
    }
    cloud.paint(points,step)
    const path=gridTrack(grid,3)
    route(showTrack?path:[])
    const box=new T.Box3().setFromArray(points).expandByScalar(step/2)
    const point=new T.Vector3()
    for(const xyz of path)box.expandByPoint(point.fromArray(xyz))
    const center=box.getCenter(new T.Vector3()),size=box.getSize(new T.Vector3())
    reference=[center.x,center.y,center.z,Math.max(2,size.x,size.y,size.z)*1.56]
    draw()
  }
  function release(){
    cloud?.paint()
    route?.()
    reference=null
  }
  function paintTile(){
    return mapTile(grid,darkView.value)
  }
  const stopTheme=watch(darkView,()=>{
    if(grid)tile=paintTile()
    scene3d?.renderer.setClearColor(viewBackground.value)
    draw()
  })
  function setGrid(data){
    grid=data
    if(!data){tile=null;release();reset();return}
    tile=paintTile()
    track(showTrack)
  }
  function track(on){
    showTrack=on
    if(dim===3&&reference)route(on?gridTrack(grid,3):[])
    draw()
  }
  function dimension(n){
    if(n===2)release()
    dim=n
    reset()
  }
  function dispose(){
    stopTheme()
    resize.disconnect()
    scene3d?.dispose()
  }
  return {setGrid,renderCloud,clip,track,reset,zoom:controls.zoom,dimension,dispose}
}
