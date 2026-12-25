"""One-piece PiPER saddle. Concept geometry in rail_mid, mm, not rated hardware."""

import cadquery as cq
from trimesh.viewer.notebook import scene_to_html

import orin
from assembly import BUILD, build
from d2_piper import DOCK_ORIGIN, LIFT, dock_equipment
from expansion import box, expansion

TOP = LIFT + 10
FEET = [(x, y) for x in (-45, 45) for y in (-76, 76)]
ARM = [(x, y) for x in (-35, 35) for y in (-35, 35)]


def saddle():
    body = box((136, 172, 10), (0, 0, LIFT + 5), 8)
    for sign in (-1, 1):
        wall = box((136, 20, LIFT), (0, sign * 76, LIFT / 2), 8)
        # Keep the haunch outside the estimated 110 mm compute module.
        rib = (cq.Workplane("YZ", origin=(-56, 0, 0))
               .polyline([(sign * 66, LIFT - 14), (sign * 66, LIFT),
                          (sign * 58, LIFT)]).close().extrude(112))
        body = body.union(wall).union(rib)
        # Clear the centre of each side wall and open the deck at both ends.
        window = (cq.Workplane().box(64, 36, 21).edges("|Y").fillet(7)
                  .translate((0, sign * 76, 17)))
        body = body.cut(window)
        body = body.cut(box((40, 98, 14), (sign * 72, 0, LIFT + 5), 10))
        body = body.cut(box((62, 12, 14), (0, sign * 50, LIFT + 5), 5))
    body = body.edges(">Z").fillet(1.5)
    body = body.cut(cq.Workplane().pushPoints(FEET).circle(5.1).extrude(TOP))
    body = body.cut(cq.Workplane().pushPoints(ARM).circle(2.7).extrude(TOP))
    # Underside nut pockets are illustrative pending verification of the base holes.
    pockets = cq.Workplane("XY", origin=(0, 0, LIFT)).pushPoints(ARM).polygon(6, 9.6).extrude(4.5)
    body = body.cut(pockets)
    if len(body.solids().vals()) != 1 or not body.val().isValid():
        raise ValueError("Expected one valid saddle")
    return body


def equipment():
    body = saddle()
    for name, shape, color in dock_equipment():
        if body.val().intersect(shape.val()).Volume() > 1e-6:
            raise ValueError(f"Saddle intersects {name}")
        yield name, shape, color
    body.val().exportStep(str(BUILD / "saddle.step"))
    yield "bridge", body, (0.02, 0.62, 0.57)
    # Fastener envelopes only. No threads, existing rail screws or insertion path.
    sleeves = cq.Workplane().pushPoints(FEET).circle(5).circle(2.8).extrude(TOP)
    yield "sleeves", sleeves, (0.72, 0.79, 0.84)
    for i, (x, y) in enumerate(FEET):
        slider = box((16, 9.6, 2.8), (x, y, -3.4), 1)
        slider = slider.faces(">Z").workplane(centerOption="CenterOfMass").hole(5)
        yield f"slider_{i}", slider, (0.86, 0.38, 0.1)
        shaft = cq.Workplane("XY", origin=(x, y, -4.8)).circle(2.5).extrude(TOP + 4.8)
        head = (cq.Workplane("XY", origin=(x, y, TOP)).circle(7).extrude(1)
                .faces(">Z").workplane().circle(4.25).extrude(5)
                .faces(">Z").workplane().polygon(6, 4.6).cutBlind(-3))
        yield f"bolt_{i}", shaft.union(head), (0.25, 0.31, 0.38)


def mount(robot):
    x, y, z = DOCK_ORIGIN
    access = box((40, orin.WIDTH, orin.HEIGHT), (x + orin.FRONT + 20, y, z + orin.HEIGHT / 2))
    return expansion(robot, True, equipment=equipment(), stem="saddle",
                     mount=(0, 0, TOP), access=access)


def preview(scene):
    html = scene_to_html(scene)
    hook = "scene.add(gltf.scene);"
    if hook not in html:
        raise ValueError("Unexpected trimesh viewer template")
    return html.replace(hook, hook + """
const panel=document.createElement('div');
panel.style.cssText='position:fixed;top:18px;left:18px;padding:15px 18px;background:#f7fafceF;border:1px solid #d9e3e9;border-radius:14px;font:14px/1.9 system-ui;color:#203343';
panel.innerHTML=`<b>AS2 × PiPER　桥架试装</b><br>
<button>整机</button><button>安装位</button><button>桥架</button><button>底面</button><br>
<label><input type="checkbox" checked>机械臂</label>
<label><input type="checkbox" checked>Orin</label>
<label><input type="checkbox" checked>紧固件</label><br>
<small>概念模型 · 滑块与孔位待实测</small>`;
document.body.append(panel);
const [arm,dock,hardware]=panel.querySelectorAll('input');
let mode=1;
function refresh(){
  gltf.scene.traverse(n=>{
    if(n.name==='arm_mount') n.visible=arm.checked;
    if(n.name.startsWith('orin_')) n.visible=dock.checked;
    if(/^(bolt_|slider_|sleeves)/.test(n.name)) n.visible=hardware.checked;
    if(n.isMesh){
      const owner=n.parent.name;
      if(!/^(bridge|bolt_|slider_|sleeves|orin_|piper_)/.test(owner)) n.visible=mode<2;
    }
  });
  render();
}
arm.onchange=dock.onchange=hardware.onchange=refresh;
requestAnimationFrame(()=>{
  const views=[[.88,.67,1.04],[.185,.226,.225],[.15,.265,.195],[.13,-.085,.16]];
  const buttons=panel.querySelectorAll('button');
  buttons.forEach((b,i)=>{
    b.style.cssText='font:inherit;border:0;border-radius:6px;padding:1px 7px;cursor:pointer;margin:6px 2px';
    b.onclick=()=>{
      mode=i;
      buttons.forEach(el=>{el.style.background=el===b?'#106e70':'#e7eef2';el.style.color=el===b?'white':'#294253'});
      arm.checked=dock.checked=i<2;
      camera.position.fromArray(views[i]);
      controls.target.set(-.01,i === 0 ? .06 : .111,0);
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
    build("as2_saddle", mount, viewer=preview)
