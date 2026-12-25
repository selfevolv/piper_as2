"""Open AS2 inspection rack. All pod dimensions are packaging estimates in mm."""
import cadquery as cq
from trimesh.viewer.notebook import scene_to_html

import orin
from assembly import build
from d2_piper import DOCK_ORIGIN, dock_equipment
from expansion import box, expansion
from rail_angle import supports
from twin_beam import ALLOY, AMBER, BARS, DARK, LIFT, SIDES, TOP, crossbars, screws

BLACK = (0.115, 0.15, 0.20)
SILVER = (0.8, 0.84, 0.88)
BLUE = (0.04, 0.72, 0.74)
BAT, GAS = -103, -180
SEAT = TOP + 6


def skeleton():
    yield from supports()
    for name, part, color in crossbars():
        yield name, part, ALLOY if name.startswith("rack_cross") else color
    plate = box((108, 108, 6), (0, 0, TOP + 3), 14).edges(">Z").chamfer(2)
    holes = [(x, y) for x in BARS for y in (-35, 35)]
    yield "seat_plate", plate.cut(cq.Workplane().pushPoints(holes).circle(2.75).extrude(60)), DARK
    # Two separate transverse supports. Recess the visible bolt heads.
    for i, (x, width) in enumerate(((BAT, 78), (GAS, 48))):
        points = [(x, y) for y in SIDES]
        base = box((width, 172, 8), (x, 0, LIFT+4), 6)
        cuts = cq.Workplane("XY", origin=(0, 0, LIFT))
        base = base.cut(cuts.pushPoints(points).circle(2.75).extrude(8))
        base = base.cut(cuts.workplane(offset=2).pushPoints(points).circle(7.2).extrude(6))
        base = base.cut(box((width-20, 92, 12), (x, 0, LIFT+4), 7))
        yield f"rack_tray_{i}", base, DARK
        yield f"rack_fasteners_{i}", screws(points, LIFT+2), BLACK


def battery():
    # The cartridge leaves to robot right (-Y). Stationary channels remain on the rack.
    for i, sign in enumerate((-1, 1)):
        rail = box((6, 160, 15), (BAT+sign*36, 0, 50.5), 2)
        channel = box((6, 164, 5), (BAT+sign*33, 0, 50))
        yield f"rack_guide_{i}", rail.cut(channel), ALLOY
        yield f"cell_key_{i}", box((3, 146, 4), (BAT+sign*33.5, 0, 50), 1), BLACK
    yield "rack_stop", box((64, 4, 13), (BAT, 79, 49.5), 1), DARK
    shell = box((64, 152, 39), (BAT, 0, 62.5), 3).edges(">Z").chamfer(2)
    shell = shell.cut(box((46, 120, 4), (BAT, 0, 82), 8))
    yield "cell_case", shell, SILVER
    yield "cell_panel", box((44, 118, 1), (BAT, 0, 80.5), 7), ALLOY
    for i in range(3):
        yield f"cell_rib_{i}", box((4, 90, 1.5), (BAT+11*(i-1), 0, 81.75), 1.9), DARK
    face = cq.Workplane().box(62, 7, 36).edges("|Y").fillet(6)
    yield "cell_bezel", face.translate((BAT, -79.5, 62)), BLACK
    handle = cq.Workplane().box(44, 6, 14).edges("|Y").fillet(5)
    handle = handle.cut(cq.Workplane().box(34, 9, 6).edges("|Y").fillet(2))
    yield "cell_pull", handle.translate((BAT, -86, 59)), AMBER
    for i in range(4):
        yield f"cell_mark_{i}", box((5, 1, 2), (BAT-12+i*8, -83.5, 73)), BLUE


def detector():
    # Rear-facing sampling ports only illustrate available space. No sensor selection.
    shell = box((62, 156, 38), (GAS, 0, 62), 9).edges(">Z").chamfer(5)
    for y in range(-48, 49, 8):
        shell = shell.cut(box((34, 4, 7), (GAS, y, 79), 1.9))
    shell = shell.cut(box((38, 104, 2), (GAS, 0, 74.5), 3))
    yield "gas_body", shell, DARK
    yield "gas_grille", box((38, 104, 2), (GAS, 0, 74.5), 3), BLACK
    for i, y in enumerate((-45, 0, 45)):
        port = cq.Workplane("YZ", origin=(GAS-31, y, 61))
        yield f"gas_collar_{i}", port.circle(14).circle(11).extrude(-5), ALLOY
        yield f"gas_inlet_{i}", port.circle(11).extrude(-3), BLACK
        for j in range(-2, 3):
            yield f"gas_fin_{i}_{j+2}", box((1, 18-2*abs(j), 1.3),
                                             (GAS-34.5, y, 61+3.5*j)), DARK
    for i, y in enumerate((-64, 64)):
        hoop = cq.Workplane().box(72, 7, 44).edges("|Y").fillet(9)
        opening = cq.Workplane().box(63, 10, 47).edges("|Y").fillet(5).translate((0, 0, -6))
        yield f"gas_guard_{i}", hoop.cut(opening).translate((GAS, y, 65)), AMBER


def modules():
    yield from dock_equipment()
    yield from skeleton()
    yield from battery()
    yield from detector()


def mount(robot):
    x, y, z = DOCK_ORIGIN
    access = box((40, orin.WIDTH, orin.HEIGHT), (x+orin.FRONT+20, y, z+orin.HEIGHT/2))
    return expansion(robot, True, equipment=modules(), stem="inspection",
                     mount=(0, 0, SEAT), access=access)


def preview(scene):
    html = scene_to_html(scene)
    hook = "scene.add(gltf.scene);"
    if hook not in html:
        raise ValueError("Unexpected trimesh viewer template")
    return html.replace(hook, hook + """
const panel=document.createElement('div');
panel.style.cssText='position:fixed;top:16px;left:16px;background:#f7fafcf5;border:1px solid #d9e3e9;border-radius:14px;padding:14px 16px;font:14px/1.9 system-ui;color:#203343';
panel.innerHTML=`<b>AS2 × PiPER　折弯座巡检背架</b><br>
<button>整机</button><button>侧面</button><button>尾部</button><button>拆分</button><button>裸架</button><br>
<button>连接座</button><button>① 锁垫块</button><button>② 放梁</button><button>③ 侧锁</button><br>
<label><input type="checkbox">机械臂</label>　<label><input type="checkbox">Orin</label><br>
<label><input type="checkbox">电池</label>　<label><input type="checkbox">气体检测舱</label><br>
<label>侧抽 <input type="range" min="0" max="170" value="0"></label><output></output><br>
<small>滑块规格与装入路径待实测</small>`;
document.body.append(panel);
const [arm,dock,cell,gas,slide]=panel.querySelectorAll('input');
let mode=1;
function refresh(){
  slide.disabled=!cell.checked;
  panel.querySelector('output').textContent=slide.value+' mm';
  gltf.scene.traverse(n=>{
    if(n.name==='arm_mount') n.visible=arm.checked;
    if(n.name.startsWith('orin_')) n.visible=dock.checked;
    if(n.name.startsWith('cell_')){
      n.visible=cell.checked;
      n.position.y=-slide.value/1000;
    }
    if(n.name.startsWith('gas_')){
      n.visible=gas.checked;
      n.position.z=mode === 3 ? .082 : 0;
    }
    if(!n.isMesh && n.name.startsWith('rack_R_')){
      const id=n.name.slice(7), lateral=id.startsWith('side_');
      n.visible=mode!==6 || (id!=='beam' && !lateral);
      if(mode===7 && lateral && !id.includes('nut')) n.visible=false;
      const lift=id==='beam'||lateral ? .098 : id==='spacer' ? .016 :
        id.startsWith('down_sleeve') ? .035 : id.startsWith('down_washer') ? .045 :
        id.startsWith('down_bolt') ? .066 : 0;
      n.position.z=mode===5 ? lift : 0;
      n.position.y=mode===5 && lateral && !id.includes('nut') ? -.026 : 0;
    }
    if(n.isMesh && mode>=5){
      n.visible=n.parent.name.startsWith('rack_R_') || n.name==='rail_mid_1';
      return;
    }
    if(n.isMesh) n.visible=true;
    if(n.isMesh && !/^(rack_|seat_|gas_|cell_|orin_|piper_)/.test(n.parent.name))
      n.visible=mode<3;
  });
  render();
}
panel.querySelectorAll('input').forEach(el=>el.oninput=refresh);
requestAnimationFrame(()=>{
  const views=[
    [[.68,.53,1.14],[0,.065,0]],
    [[.05,.344,.411],[-.078,.139,0]],
    [[-.421,.295,.268],[-.102,.138,0]],
    [[-.50,.55,.50],[-.079,.143,.078]],
    [[.126,.428,.306],[-.073,.117,0]],
    [[.124,.297,.315],[-.024,.15,.076]],
    [[.039,.266,.003],[-.010,.095,.076]],
    [[.093,.242,.222],[-.018,.106,.076]],
    [[.078,.157,.241],[-.014,.102,.076]]
  ];
  const buttons=panel.querySelectorAll('button');
  buttons.forEach((b,i)=>{
    b.style.cssText='font:inherit;border:0;border-radius:6px;padding:1px 8px;cursor:pointer;margin:6px 2px';
    b.onclick=()=>{
      mode=i;
      buttons.forEach(el=>{el.style.background=el===b?'#293c51':'#e7eef2';el.style.color=el===b?'white':'#294253'});
      arm.checked=i<2;
      cell.checked=gas.checked=dock.checked=i<4;
      slide.value=i===3?170:0;
      camera.position.fromArray(views[i][0]);
      controls.target.fromArray(views[i][1]);
      camera.up.set(0,1,0);
      camera.lookAt(controls.target);
      controls.update();
      refresh();
    };
  });
  buttons[1].click();
});
""")


if __name__ == "__main__":
    build("as2_inspection", mount, viewer=preview)
