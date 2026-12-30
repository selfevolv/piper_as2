// Inline in the offline GLB viewer. CAD X, Y, Z (mm) map to X, Z, -Y (m).
const meshes = [];
gltf.scene.traverse(n => {
  if (!n.isMesh) return;
  n.material=n.material.clone();
  n.material.roughness=.61;
  n.userData.solid=n.material;
  if(/^(deck|piper_base|battery_tray)$/.test(n.name)){
    n.userData.inspect=new THREE.MeshBasicMaterial({
      color:0x386280,transparent:true,opacity:.14,depthWrite:false
    });
  }else if(n.name.startsWith('rear_plug_')){
    n.userData.inspect=new THREE.MeshStandardMaterial({color:0x008b86,roughness:.55});
  }
  if(n.name==='gas_shell') n.material.roughness=.87;
  n.castShadow=n.receiveShadow=true;
  meshes.push(n);
});
const bg = document.createElement('canvas');
bg.width=8; bg.height=512;
const paint=bg.getContext('2d'), fade=paint.createLinearGradient(0,0,0,512);
fade.addColorStop(0,'#f6f8f9'); fade.addColorStop(1,'#dbe3e9');
paint.fillStyle=fade; paint.fillRect(0,0,8,512);
scene.background=new THREE.CanvasTexture(bg);
tracklight.intensity=.23;
scene.add(new THREE.HemisphereLight(0xfffcf7,0xc3d4e8,.66));
const key=new THREE.DirectionalLight(0xfffbf4,.71);
key.position.set(.48,1.25,.56);
Object.assign(key.shadow.camera,{left:-.56,right:.56,bottom:-.62,top:.62,near:.08,far:2.6});
key.shadow.mapSize.set(2048,2048);
key.shadow.bias=-.00017; key.shadow.normalBias=.0007;
key.castShadow=true; scene.add(key);
renderer.shadowMap.enabled=true;
renderer.shadowMap.type=THREE.PCFSoftShadowMap;
const rim=new THREE.DirectionalLight(0xdbeaff,.72);
rim.position.set(-.6,.64,-.85); scene.add(rim);
const floor=new THREE.Mesh(new THREE.PlaneGeometry(3,3),new THREE.ShadowMaterial({opacity:.115}));
floor.rotation.x=-Math.PI/2; floor.position.y=-.406; floor.receiveShadow=true;
scene.add(floor);
camera.near=.001; camera.far=8;

// The two battery parts use their actual STL orientations, 10 mm apart.
const bed=new THREE.Mesh(new THREE.BoxGeometry(.256,.004,.256),
    new THREE.MeshStandardMaterial({color:0x354756,roughness:.88}));
bed.position.y=-.002;
bed.receiveShadow=true;
const grid=new THREE.GridHelper(.256,16,0x71818f,0x52616e);
grid.position.y=.0001;
scene.add(bed,grid);
const specs=[
  ['整机','巡检样机 · 紧凑背舱','350 mm 导轨  ·  机头向右  ·  PiPER 六轴零位',[-.35,.42,1.8],[.018,-.067,0],31],
  ['内部布局','横置电池','保留臂座插头后拔空间和 Orin 两端走线。',[.025,.746,.412],[-.085,.055,0],26.3],
  ['电池盒','两件式电池盒','上盖与底托共用四颗 M5 × 20，线束从右端开口引出。',[-.535,.304,.325],[-.137,.062,0],26],
  ['打印摆放','256 × 256 mm 热床','左侧上盖顶面贴床，右侧底托的电池承托面贴床。',[.116,.64,.38],[0,.025,0],30],
  ['插头避让','插头与走线空间','拖动下方滑块，查看臂座和 Orin 后端插头的拔出路径。',[-.047,.584,.295],[-.025,.042,0],29],
];
const ui=document.createElement('main');
ui.id='power12';
ui.innerHTML=`<style>
#power12{position:fixed;inset:0;color:#162e3d;pointer-events:none;user-select:none;font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}
#power12 header{position:absolute;left:3.1%;top:4%;letter-spacing:.15px}
#power12 small{color:#437278;font-size:12px;font-weight:700;letter-spacing:1.7px}
#power12 h1{font-size:clamp(21px,2.1vw,32px);margin:4px 0 2px;letter-spacing:.6px}
#power12 header div{color:#526a78}
#power12 nav,#power12 footer{position:absolute;display:flex;align-items:center;gap:3px;pointer-events:auto;background:#ffffffed;box-shadow:0 4px 18px #243b5011;border-radius:15px;padding:5px}
#power12 nav{right:3.1%;top:4%}
#power12 button{border:0;border-radius:11px;font:inherit;cursor:pointer;color:#304856;background:none;padding:8px 16px}
#power12 button:hover{background:#eaf0f1}
#power12 button[aria-pressed=true]{background:#173b47;color:white}
#power12 footer{bottom:4%;left:50%;transform:translateX(-50%);white-space:nowrap}
#power12 input{accent-color:#007c7b;cursor:pointer;width:145px}
#power12 aside{position:absolute;bottom:4.9%;left:3.1%;font-size:12px;color:#526875}
#power12 svg{position:absolute;width:100%;height:100%;overflow:visible}
#power12 .pin{position:absolute;transform:translate(-50%,-50%);border-radius:9px;background:#fffffff5;padding:7px 12px;box-shadow:0 2px 9px #163d4a0e;white-space:nowrap;font-size:13px}
#power12 .pin b{margin-right:8px;color:#096c70}
@media(max-width:915px){#power12 button{padding:7px 9px}#power12 aside{display:none}#power12 nav{top:2%}#power12 header{top:2%}#power12 .pin{font-size:11px;padding:5px 8px}}
</style>
<header><small>AS2 × PiPER　 /　12 Ah</small><h1></h1><div></div></header>
<nav></nav><section><svg></svg></section><footer></footer>
<aside>装配预览　·　线束仅示意</aside>`;
document.body.append(ui);
document.title='AS2 × PiPER · 12 Ah 巡检样机';
const info=ui.querySelector('section'), bar=ui.querySelector('footer');
const marks=[
  ['气体检测舱','',[-232,92,0],[.14,.308]],
  ['电池','185 × 76 × 64.5 mm',[-137,108,15],[.388,.16]],
  ['底托','',[-161,39,-96],[.315,.82]],
  ['臂座插头','占位示意',[-23,70,0],[.615,.16]],
  ['Orin 后端','',[-106,14,11],[.122,.39]],
  ['PiPER','臂座插头',[-23,70,0],[.44,.2]],
  ['Orin 前端','', [100,36,19],[.853,.265]],
];
const pins=marks.map(([title,sub,[x,z,y]])=>{
  const pin=document.createElement('div');
  pin.className='pin'; pin.innerHTML='<b>'+title+'</b>'+sub;
  info.appendChild(pin);
  const svg=info.querySelector('svg');
  const line=document.createElementNS(svg.namespaceURI,'path');
  line.setAttribute('stroke','#20757c'); line.setAttribute('stroke-width','1.3');
  line.setAttribute('fill','none'); svg.appendChild(line);
  const dot=document.createElementNS(svg.namespaceURI,'circle');
  dot.setAttribute('r',4); dot.setAttribute('stroke','white');
  dot.setAttribute('stroke-width','1.5'); dot.setAttribute('fill','#058083'); svg.appendChild(dot);
  return {pin,line,dot,point:new THREE.Vector3(x/1000,z/1000,-y/1000)};
});
function label(){
  if(info.hidden) return;
  camera.updateMatrixWorld();
  const w=innerWidth,h=innerHeight;
  pins.forEach(({pin,point,line,dot},i)=>{
    const active=page===1?i<4:i>=4;
    pin.hidden=!active;
    line.style.display=dot.style.display=active?'':'none';
    if(!active)return;
    const p=point.clone();
    if(i===4||i===5) p.x-=.02*open;
    p.project(camera);
    const x=(1+p.x)*w/2,y=(1-p.y)*h/2;
    const [u,v]=marks[i][3],a=w*u,b=h*v;
    pin.style.left=a+'px'; pin.style.top=b+'px';
    dot.setAttribute('cx',x);dot.setAttribute('cy',y);
    line.setAttribute('d','M'+x+' '+y+' L'+x+' '+(b+(y-b)*.34)+' L'+a+' '+b);
  });
}
function button(parent,text,action){
  const b=document.createElement('button');
  b.textContent=text; b.onclick=action; parent.appendChild(b); return b;
}
const nav=specs.map(([name],i)=>button(ui.querySelector('nav'),name,()=>show(i)));
let page=0,open=0,skin=true,slider;
function draw(){
  const t=open;
  for(const n of meshes){
    const k=n.name, cover=k.startsWith('skin_'), pack=/^(battery_|cell_|pad_)/.test(k);
    const lid=k==='battery_cap'||/^pad_(stop|end|top)_/.test(k);
    n.rotation.x=0;
    n.position.set(0,0,0);
    if(n.userData.inspect){
      n.material=page===4?n.userData.inspect:n.userData.solid;
      n.castShadow=!n.material.transparent;
    }
    if(page===0) n.visible=!k.startsWith('gauge_')&&(!cover||skin);
    if(page===1) n.visible=!cover&&!lid&&!/^(dog_|fold_)/.test(k);
    if(page===2){
      n.visible=pack;
      if(k.startsWith('battery_rail_')&&!k.includes('_nut_')){
        n.position.z=(k.endsWith('_-1')?1:-1)*.032*Math.min(1,t*4);
      }else if(lid) n.position.y=.14*Math.max(0,(t-.25)/.75);
      else if(k.startsWith('cell_')) n.position.y=.026*Math.max(0,(t-.85)/.15);
    }
    if(page===3){
      n.visible=k==='battery_cap'||k==='battery_tray';
      if(n.visible){
        n.rotation.x=Math.PI;
        n.position.set(.137+(lid?-.048:.048),lid?.1122:.0415,0);
      }
    }
    if(page===4){
      n.visible=/^(gauge_|front_|rear_(plug|band)_|cover$|deck$|piper_base$|battery_tray$)/.test(k);
      if(/^(gauge_|rear_(plug|band)_)/.test(k)) n.position.x=-.02*t;
    }
  }
  floor.visible=page===0;
  bed.visible=grid.visible=page===3;
  camera.zoom=1;
  if(page===2){
    const lift=.07*Math.max(0,(t-.25)/.75);
    camera.position.y+=.062+lift-controls.target.y;
    controls.target.y=.062+lift;
    camera.zoom=1/(1+lift*8.5);
    camera.updateMatrixWorld();
  }
  camera.updateProjectionMatrix();
  label(); render();
}
function view(top=false){
  const [,,,eye,target,fov]=specs[page];
  controls.target.fromArray(target);
  camera.position.fromArray(eye); camera.up.set(0,1,0);
  if(top) {
    const distance=camera.position.distanceTo(controls.target);
    camera.position.copy(controls.target).add(new THREE.Vector3(0,distance,.0001));
  }
  camera.fov=fov*Math.max(1,1.49/camera.aspect);
  camera.updateProjectionMatrix(); camera.lookAt(controls.target); controls.update();draw();
}
function show(i){
  page=i; open=0; skin=true;
  nav.forEach((b,j)=>b.setAttribute('aria-pressed',i===j));
  ui.querySelector('h1').textContent=specs[i][1];
  ui.querySelector('header div').textContent=specs[i][2];
  ui.querySelector('aside').textContent=['装配预览　·　线束仅示意','装配预览　·　线束仅示意',
    '检修前移开机械臂，断电并拆下侧罩','占地 182 × 200 mm · 未计裙边','示意行程 · 插头尺寸待实测'][i];
  info.hidden=i!==1&&i!==4; bar.replaceChildren();
  if(i===0){
    const b=button(bar,'隐藏外壳',()=>{skin=!skin;b.textContent=skin?'隐藏外壳':'显示外壳';draw()});
  }else if(i===1){
    const b=button(bar,'隐藏标注',()=>{info.hidden=!info.hidden;b.textContent=info.hidden?'显示标注':'隐藏标注';draw()});
  }else if(i!==3){
    const set=t=>{open=t;slider.value=t;draw()};
    button(bar,i===4?'插入':'合拢',()=>set(0));
    slider=document.createElement('input');
    slider.type='range';slider.min=0;slider.max=1;slider.step=.01;slider.value=open;
    slider.setAttribute('aria-label',i===4?'臂座和 Orin 后插头拔出行程':'装配分解程度');
    slider.oninput=()=>set(Number(slider.value));bar.appendChild(slider);
    button(bar,i===4?'后拔 20 mm':'分解',()=>set(1));
  }
  button(bar,'俯视',()=>view(true));button(bar,'复位视角',()=>view());
  view();
}
controls.addEventListener('change',label);
window.addEventListener('resize',()=>requestAnimationFrame(label));
show(0);
