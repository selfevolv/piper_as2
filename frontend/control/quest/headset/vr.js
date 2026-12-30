import {bindings,surround} from './surround.js'
import {createVrControl} from './vr-peer.js'
import {viewGesture,colors,shell} from '../cloud.js'
import {chaseView,mapWidth,mapHeight,sideWidth,sideHeight,atlasWidth,atlasHeight} from './chase.js'

const view=chaseView()
view.preload()
const byId = id => document.getElementById(id)
const canvas = byId('vrPanel'), ctx = canvas.getContext('2d',{alpha:true})
ctx.setTransform(canvas.width/1440,0,0,canvas.height/900,0,0)
if (location.origin==='http://127.0.0.1:8792') {
  document.title='AS2 · 无线驾驶'
  document.querySelector('.vrtools span').textContent='无线驾驶 · 单目前视'
}
const enter = byId('vrEnter'), status = byId('vrStatus'), guide = byId('vrGuide')
const viewButton=byId('vrView'), mapButton=byId('vrMap')
let session, space, startCloud=false, previous = '', gesture=viewGesture()
const visible = () => session ? session.visibilityState === 'visible' : !document.hidden
const control = createVrControl({
  canInteract: () => Boolean(session && visible()),
  onCloud:view.attach,
  onChange: paint,
})
const liveFront=()=>visible() && control.telemetry?.connected && control.videoReady
function toggleView() {
  view.toggle(liveFront())
  paint()
}
function toggleGuide() {
  const show = guide.getAttribute('aria-pressed') !== 'true'
  guide.setAttribute('aria-pressed',String(show))
  guide.textContent = show ? '隐藏按键' : '显示按键'
  localStorage.setItem('as2.vrGuide',show?'on':'off')
  paint()
}

function paint() {
  const info = control.telemetry
  const live = info?.connected && visible()
  const age = live && Number.isFinite(info.age_ms) ? info.age_ms : Infinity
  const angles = age < 650 ? info.rpy_deg : null
  const frame = control.video, show = live && control.videoReady
  if (view.requested && !show) view.cancel('等待实时前视')
  view.update(info,session)
  if (session) {
    if (!show) startCloud=true
    if (startCloud && show && view.available) {
      startCloud=false
      if (!view.requested) view.toggle(true)
    }
    return
  }
  const chase=view.canvas, message=view.label
  const input = control.snapshot()
  const state = !visible() ? '已暂停' : !info ? input.label : !live ? '等待电脑端连接 AS2' : '等待新画面'
  const showGuide = guide.getAttribute('aria-pressed')==='true'
  const dual = control.layout==='dual'
  const key = JSON.stringify([live, state, show ? control.imageAt : null, angles, showGuide, dual,
    Math.round(age / 100), live && info.mode,input.enabled,input.label,view.revision,message,chase&&view.joints])
  if (previous === key) return
  previous = key
  if (viewButton.getAttribute('aria-pressed')!==String(view.requested)) {
    viewButton.setAttribute('aria-pressed',String(view.requested))
  }
  const action=view.recovering?'取消重连':view.requested?'返回第一人称':'切至第三人称'
  if (viewButton.textContent!==action) viewButton.textContent=action
  const nearMode=view.colored?'近景 · RGB 映射':'近景 · 高度着色'
  const mode=(location.port==='8792'?'无线驾驶 · ':'')+(chase?(view.nearby?nearMode:'RGB 跟随'):'单目前视')
  const badge=document.querySelector('.vrtools span')
  if (badge.textContent!==mode) badge.textContent=mode
  function label(text,x,y,size=28,color='#ebf4ff',align='left') {
    ctx.font = '500 ' + size + 'px system-ui'
    ctx.textAlign = align
    ctx.fillStyle = color
    ctx.fillText(text,x,y,align==='right'?455:align==='center'?1360:1440-x)
  }
  ctx.fillStyle = '#0c1c31'
  ctx.fillRect(0,0,1440,900)
  ctx.fillStyle = '#071322'
  ctx.fillRect(0,78,1440,700)
  if (show) {
    const width = frame.videoWidth || frame.width, height = frame.videoHeight || frame.height
    if (chase) {
      const sx=chase.width/atlasWidth, sy=chase.height/atlasHeight
      ctx.drawImage(chase,0,0,mapWidth*sx,mapHeight*sy,0,132,mapWidth,mapHeight)
      ctx.drawImage(chase,0,mapHeight*sy,sideWidth*sx,sideHeight*sy,820,448,sideWidth,sideHeight)
      label('三维姿态',837,480,23)
      label(view.joints,1422,480,21,'#adcce4','right')
      const scale=Math.min(620/width,349/height)
      const w=width*scale,h=height*scale
      ctx.drawImage(frame,1130-w/2,252.5-h/2,w,h)
      ctx.fillStyle='rgba(4,15,27,.85)'
      ctx.fillRect(832,90,122,36)
      ctx.fillRect(0,78,mapWidth,54)
      ctx.fillRect(0,672,mapWidth,50)
      label('实时前视',846,116,22,'#8bffdf')
      const risk=view.risk, front=risk?.nearest.front
      const warning=!risk ? (view.legacy?'请刷新电脑驾驶页':'雷达滞后 · 距离未知') :
        risk.conflict?'预测路径有障碍':risk.focus?.level===3?'近处有障碍':
        risk.path.length?'指令预测 '+shell.horizon+' s':view.empty?'近处暂无点云':view.nearby?'':'正前方观察区'
      if (warning) {
        label(warning,18,114,25,!risk?'#ffc779':risk.conflict || risk.focus?.level===3 ? colors[3]:'#c1eaff')
      } else if (view.palette) {
        // Use the voxel ramp directly, without a first-use gradient shader.
        for (let i=0;i<5;i++) {
          ctx.fillStyle=view.palette[i]
          ctx.fillRect(50+21*i,102,20,8)
        }
        label('低',18,114,20)
        label('高',165,114,20)
        label(view.colored?'未着色区域':'累计点云',207,114,20,'#abcbe3')
      }
      label(message,792,114,21,'#abcbe3','right')
      const distance=p=>p?'≈ '+p.d.toFixed(2)+' m':'未知'
      for (const [i,[key,title]] of [['front','前'],['left','左'],['right','右'],['rear','后']].entries()) {
        const p=risk?.nearest[key], x=19+i*198
        label(title,x,705,22,'#bfcee2')
        label(distance(p),x+36,705,24,colors[p?.level||0])
      }
      ctx.fillStyle='rgba(4,15,27,.9)'
      ctx.fillRect(1196,90,231,37)
      label('前方  '+distance(front),1414,116,23,colors[front?.level||0],'right')
      const noteX=front?.pixel!=null && front.pixel%320<180 ? 1094 : 832
      ctx.fillStyle='rgba(4,15,27,.88)'
      ctx.fillRect(noteX,382,334,36)
      label(front?.pixel!=null?'圆环为估算投影 · 注意盲区':'空白区域可能有障碍',noteX+14,408,20,'#ffcf89')
      if (front?.pixel!=null) {
        // A projected return, not an object outline. Keep its center visible.
        const u=1130-w/2+(front.pixel%320+.5)*w/320
        const v=252.5-h/2+(Math.floor(front.pixel/320)+.5)*h/180
        ctx.save()
        ctx.beginPath()
        ctx.rect(1130-w/2,252.5-h/2,w,h)
        ctx.clip()
        ctx.beginPath()
        ctx.arc(u,v,18,0,Math.PI*2)
        ctx.strokeStyle='#101827'
        ctx.lineWidth=7
        ctx.stroke()
        ctx.strokeStyle=colors[front.level]
        ctx.lineWidth=4
        ctx.stroke()
        ctx.restore()
      }
    } else {
      const scale=Math.min(1440/width,700/height)
      const w=width*scale,h=height*scale
      ctx.drawImage(frame,720-w/2,428-h/2,w,h)
    }
    if (message && !chase) {
      ctx.fillStyle='rgba(6,17,31,.88)'
      ctx.fillRect(24,98,428,51)
      label(message,40,132,24,'#ffcf87')
    }
  } else {
    ctx.strokeStyle = '#1b3049'
    ctx.lineWidth = 2
    for (const radius of [86,152,220]) {
      ctx.beginPath()
      ctx.arc(720,428,radius,0,Math.PI*2)
      ctx.stroke()
    }
    label(state,720,420,40,'#daebff','center')
    label('AS2   /   单目前视',720,478,24,'#8faac7','center')
  }
  label((dual?'双臂':'单臂')+'   /   '+(chase?(view.nearby?'第三人称 · 近景':'第三人称 · RGB'):'第一人称'),36,51,30)
  label(live ? '已连接' : info ? '电脑已连接' : '离线',1400,51,28,live?'#52e0be':'#ffbf73','right')
  label('手柄输入仅在头显内显示',720,50,24,'#a9c1e0','center')
  ;['横滚','俯仰','偏航'].forEach((name,i)=>{
    const x = 36 + i*258
    label(name,x,820,23,'#91afcf')
    label(Number.isFinite(angles?.[i]) ? angles[i].toFixed(1)+'°' : '—',x,868,34)
  })
  label('运动模式',820,820,23,'#91afcf')
  label(age < 1000 && info.mode != null ? 'FSM '+info.mode : '—',820,868,32)
  label('运动反馈距今（估算）',1090,820,23,'#91afcf')
  label(Number.isFinite(age) ? Math.round(age)+' ms' : '—',1090,868,32)
  if (showGuide) {
    ctx.save()
    ctx.font = '600 22px system-ui'
    ctx.textAlign = 'center'
    ctx.lineJoin = 'round'
    ctx.lineWidth = 5
    ctx.strokeStyle = 'rgba(0, 0, 0, .78)'
    const {turn,stand,balance,recover,brake,stick}=bindings(dual)
    const labels=[[96,'左杆 ↕ 前后'],[262,turn+' ↔ 转向'],[408,stand+' 起立'],[522,'X 趴下'],
      [702,balance+' 平衡站立'],[952,recover+' 恢复站立'],[1144,brake+' 制动'],
      [1318,'短按'+stick+' 收起'],[1318,'长按'+stick+' 复位镜头']]
    for (const [x,text] of labels) {
      const y=text.startsWith('长按')?(chase?741:712):chase?767:750
      ctx.strokeText(text,x,y)
      ctx.fillStyle = text.endsWith('制动')?'#ffab98':'#fff'
      ctx.fillText(text,x,y)
    }
    ctx.restore()
  }
}

function visibility() {
  // Frames presented behind the system menu cannot authorize a new gesture.
  gesture=viewGesture()
  space?.reset()
  startCloud=Boolean(session)
  previous=null
  view.cancel()
  control.pause()
  if (visible()) void control.poll()
  paint()
}
document.addEventListener('visibilitychange',visibility)
window.addEventListener('pagehide',()=>{view.cancel();control.pause()})
viewButton.onclick=toggleView
mapButton.onclick=()=>{
  view.toggleMap()
  mapButton.setAttribute('aria-pressed',String(view.nearby))
  mapButton.textContent=view.nearby?'近景点云':'RGB 跟随'
  paint()
}
guide.onclick = toggleGuide
if (localStorage.getItem('as2.vrGuide')==='off') toggleGuide()
visibility()
setInterval(()=>{ if (visible()) void control.poll(); view.tick(liveFront()); paint() },200)

async function initXR() {
  const supported=async mode=>{
    try {return !!await navigator.xr?.isSessionSupported(mode)} catch {return false}
  }
  const [ar,vr]=await Promise.all([supported('immersive-ar'),supported('immersive-vr')])
  if (!ar && !vr) {
    status.textContent = '当前浏览器可用二维监看。请在支持 WebXR 的头显浏览器进入 VR。'
    return
  }
  const T = await import('/three.module.min.js')
  const renderer = new T.WebGLRenderer({antialias:true,alpha:true})
  // Three clears the entire view to transparent in alpha-blend sessions.
  // Start opaque. Only the movable passthrough window may reveal the room.
  renderer.autoClear=false
  const backdrop=new T.Color(0x060e18)
  renderer.xr.enabled = true
  renderer.xr.setReferenceSpaceType('local')
  space=surround(T)
  const plain=byId('vrPlain')
  const title=ar?'进入第三人称 · 实景':'进入第三人称 · 普通 VR'
  const intro=(ar?'右扳机拖动机载前视或头显实景。':'未检测到头显透视支持，请检查浏览器的混合现实权限。')+
    '单臂用左扳机制动，双臂用右手 B 制动。进入后先松键并将摇杆回中。'
  enter.disabled=false
  enter.textContent=title
  status.textContent=intro
  enter.onclick=()=>start(ar?'immersive-ar':'immersive-vr')
  plain.onclick=()=>start('immersive-vr')
  async function start(mode) {
    enter.disabled=plain.disabled=true
    // The preview has its own saved preference. Always show the controls
    // on entry, including after a previous session with a collapsed guide.
    let showKeys=true
    try {
      session = await navigator.xr.requestSession(mode)
      startCloud=true
      space.reset()
      session.addEventListener('visibilitychange',visibility)
      session.addEventListener('end',()=>{
        renderer.setAnimationLoop(null)
        control.endSession()
        session = null
        enter.disabled=plain.disabled=false
        visibility()
      },{once:true})
      const viewer=await session.requestReferenceSpace('viewer')
      await renderer.xr.setSession(session)
      enter.textContent=title
      plain.hidden=true
      status.textContent=intro
      const inputSpace=renderer.xr.getReferenceSpace()
      inputSpace.addEventListener('reset',space.reset)
      renderer.setAnimationLoop((time,frame)=>{
        if (!session || !frame) return
        const dual = control.layout==='dual'
        const sources = Array.from(session.inputSources)
        const find = side=>sources.find(s=>s.handedness===side &&
          s.gamepad?.mapping==='xr-standard' && s.gripSpace && !s.hand)
        const source=find('left'), pointer=find('right'), right=dual?pointer:null
        const leftTracked = Boolean(source && frame.getPose(source.gripSpace,inputSpace))
        const grip=pointer && frame.getPose(pointer.gripSpace,inputSpace)
        const rightTracked=Boolean(right && grip)
        const tracked = leftTracked && (!dual || rightTracked)
        const pad = source?.gamepad
        const pressed = Boolean(tracked && (dual?right.gamepad:pad).buttons[3]?.pressed)
        control.sample({left:pad?.axes,leftButtons:pad?.buttons,tracked,leftTracked,rightTracked,
          right:right?.gamepad.axes,rightButtons:right?.gamepad.buttons})
        const centered=tracked && [pad.axes[3],dual?right.gamepad.axes[2]:pad.axes[2]].every(v=>Math.abs(v)<.2)
          && ![0,1,4,5].some(i=>pad.buttons[i]?.pressed)
          && (!dual || (!pad.buttons[3]?.pressed && !right.gamepad.buttons[4]?.pressed && !right.gamepad.buttons[5]?.pressed))
        const action=gesture({layout:control.layout,tracked,visible:visible(),pressed,centered},time)
        if (action==='guide') showKeys=!showKeys
        if (action==='view') {
          space.recenter()
          if (!view.requested && liveFront() && view.available) view.toggle(true)
        }
        paint()
        const pose=frame.getViewerPose(inputSpace)
        const ray=visible() && pointer?.targetRaySpace && frame.getPose(pointer.targetRaySpace,viewer)
        space.update({pose,ray:ray||null,trigger:pointer?.gamepad.buttons[0]?.pressed,
          grip:visible()?grip:null,squeeze:pointer?.gamepad.buttons[1]?.pressed,
          room:session.environmentBlendMode==='alpha-blend',view,control,live:liveFront(),leftTracked,rightTracked,
          help:showKeys})
        renderer.setClearColor(backdrop,1)
        renderer.clear()
        if (pose) renderer.render(space.scene,space.eye)
      })
    } catch (error) {
      await session?.end().catch(()=>{})
      enter.disabled=plain.disabled=false
      if (mode==='immersive-ar') {
        // A failed AR start must not turn the next attempt into opaque VR.
        enter.textContent='重试第三人称 · 实景'
        plain.hidden=!vr
        status.textContent=error.name==='NotAllowedError'?
          '未获实景授权。请在头显浏览器中允许混合现实访问后重试。':
          '实景未启动。请检查头显权限后重试，普通 VR 无法显示实景。'
      } else status.textContent='普通 VR 未启动，请检查头显权限后重试。'
    }
  }
}
initXR().catch(()=>{status.textContent='WebXR 或三维资源不可用，当前使用二维监看。'})
