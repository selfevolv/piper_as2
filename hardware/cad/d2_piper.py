"""Fit study only. Substitute PiPER's mounting pattern, not the D2 flange."""

import cadquery as cq
from trimesh.viewer.notebook import scene_to_html

import orin
from assembly import BUILD, build
from d2_adapter import FLANGE_X, PLATE_T, RAIL_HOLES, plate
from expansion import box, expansion

# Independent of the rear-mounted transport version, which has a seat behind Orin.
DOCK_ORIGIN = (-41, 0, 10)
# User Manual V1.4 p.8, scaled from the rail pattern. The body STL has no sockets.
SDK_X, SDK_Z = 100, 9
RJ_Y = 10
LIFT = DOCK_ORIGIN[2] + orin.HEIGHT + 5  # provisional gap above the dock
HOLES = [(FLANGE_X + x, y) for x in (-35, 35) for y in (-35, 35)]


def dock_equipment():
    yield "sdk_panel", box((22, 64, 1), (SDK_X, 0, SDK_Z - 1.5), 4), orin.BASE
    for name, y, width, color in [("bat", -18, 11, orin.GOLD),
                                  ("sbus", -5, 6, orin.DARK),
                                  ("rj45", RJ_Y, 15, orin.BLACK)]:
        yield name, box((14, width, 1), (SDK_X, y, SDK_Z - 0.5), 0.8), color
    for name, shape, color in orin.dock():
        yield f"orin_{name}", shape.translate(DOCK_ORIGIN), color


def equipment():
    yield from dock_equipment()
    for side, y in (("left", 76), ("right", -76)):
        spacer = box((136, 16, LIFT), (0, y, LIFT / 2), 3)
        holes = [(x, 0) for x, row in RAIL_HOLES if row == y]
        spacer = (spacer.faces(">Z").workplane(centerOption="CenterOfMass")
                  .pushPoints(holes).hole(5))
        yield f"spacer_{side}", spacer, (0.30, 0.36, 0.42)
    # Turn the V-shaped recess toward the SDK ports. Keep the arm facing +X.
    base = plate(HOLES).rotate((0, 0, 0), (0, 0, 1), 180)
    base.val().exportStep(str(BUILD / "d2_piper_plate.step"))
    yield "adapter", base.translate((0, 0, LIFT)), (0.88, 0.64, 0.29)


def mount(robot):
    x, y, z = DOCK_ORIGIN
    access = box((40, orin.WIDTH, orin.HEIGHT), (x + orin.FRONT + 20, y, z + orin.HEIGHT / 2))
    return expansion(robot, True, equipment=equipment(), stem="d2_piper",
                     mount=(-FLANGE_X, 0, LIFT + PLATE_T), access=access)


def preview(scene):
    html = scene_to_html(scene)
    hook = "scene.add(gltf.scene);"
    if hook not in html:
        raise ValueError("Unexpected trimesh viewer template")
    return html.replace(hook, hook + """
const panel = document.createElement('div');
panel.style.cssText='position:fixed;top:16px;left:16px;background:#f5f7faee;border:1px solid #dde3e9;border-radius:12px;padding:12px 16px;color:#213040;font:14px/2 system-ui';
panel.innerHTML=`<strong>AS2 × PiPER · 底座试装</strong><br>
  <label><input type="checkbox" checked> 保留 Orin 与 LIFT_MM mm 垫块</label><br>
  <label><input type="checkbox" checked> 显示机械臂</label><br>
  <button>整机</button> <button>安装面</button> <button>网口</button>`;
document.body.append(panel);
const [dock,arm]=panel.querySelectorAll("input");
const plate=gltf.scene.getObjectByName('adapter');
const mount=gltf.scene.getObjectByName('arm_mount');
const reference=[plate.position.z,mount.position.z];
function updateFit(){
  gltf.scene.traverse(n=>{
    if(/^(orin_|spacer_)/.test(n.name)) n.visible=dock.checked;
  });
  [plate,mount].forEach((n,i)=>n.position.z=reference[i]-(dock.checked?0:LIFT_MM/1000));
  mount.visible=arm.checked;
  render();
}
dock.onchange=arm.onchange=updateFit;
requestAnimationFrame(()=>{
  const views=[[camera.position.toArray(),controls.target.toArray(),camera.up.toArray()],
               [[.24,.39,.34],[.01,.11,0],[0,1,0]],
               [[.227,.305,.157],[.081,.111,.004],[0,1,0]]];
  panel.querySelectorAll("button").forEach((button,i)=>{
    button.style.cssText="color:#165bb4;font:inherit;border:0;padding:0 8px;background:none;cursor:pointer";
    button.onclick=()=>{
      if(i===2){dock.checked=true;updateFit();}
      const [position,target,up]=views[i];
      camera.position.fromArray(position);
      controls.target.fromArray(target);
      camera.up.fromArray(up);
      camera.lookAt(controls.target);
      controls.update();
      render();
    };
  });
});
""".replace("LIFT_MM", str(LIFT)))


if __name__ == "__main__":
    build("as2_d2_piper", mount, viewer=preview)
