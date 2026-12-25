"""Twin longitudinal beams, removable PiPER crossbars and optional cargo bin.
Concept study in rail_mid (mm). Slots, feet and hardware are illustrative.
"""

import cadquery as cq
from trimesh.viewer.notebook import scene_to_html

import orin
from assembly import BUILD, build
from d2_piper import DOCK_ORIGIN, LIFT, dock_equipment
from expansion import box, expansion

REAR, FRONT = -202, 70
SIDES = (-76, 76)
FEET = (-56, 56)
BARS = (-35, 35)
BIN_X = -138
DARK = (0.22, 0.29, 0.36)
TEAL = (0.02, 0.61, 0.55)
ALLOY = (0.65, 0.73, 0.80)
AMBER = (0.99, 0.53, 0.13)
TOP = LIFT + 10


def extrusion(*, drilled=True):
    # Four open T slots. Not a vendor-specific extrusion profile.
    profile = cq.Workplane("YZ", origin=(REAR, 0, 0))
    bar = profile.rect(20, 20).extrude(FRONT - REAR).edges("|X").fillet(1.5)
    slot = (profile.polyline([(-3, 11), (3, 11), (3, 8), (5.5, 8),
                              (5.5, 4), (-5.5, 4), (-5.5, 8), (-3, 8)])
            .close().extrude(FRONT - REAR))
    for angle in range(0, 360, 90):
        bar = bar.cut(slot.rotate((0, 0, 0), (1, 0, 0), angle))
    bar = bar.cut(profile.circle(2.2).extrude(FRONT - REAR))
    if not drilled:
        return bar
    drills = cq.Workplane("XY", origin=(0, 0, -10)).pushPoints([(x, 0) for x in FEET])
    return bar.cut(drills.circle(2.8).extrude(20))


def screws(points, z):
    # Visible heads with washers only, no assumed fastener lengths.
    base = cq.Workplane("XY", origin=(0, 0, z))
    washers = base.pushPoints(points).circle(7).extrude(1)
    heads = base.workplane(offset=1).pushPoints(points).circle(4.25).extrude(5)
    sockets = base.workplane(offset=3).pushPoints(points).polygon(6, 4.6).extrude(4)
    return washers.union(heads).cut(sockets)


def frame():
    beam = extrusion()
    for side, y in zip(("right", "left"), SIDES):
        yield f"rack_beam_{side}", beam.translate((0, y, LIFT - 10)), DARK
        for i, x in enumerate(FEET):
            h = LIFT - 20
            foot = box((26, 20, h), (x, y, h / 2), 4)
            bore = cq.Workplane("XY", origin=(x, y, 0)).circle(5.1).extrude(h)
            yield f"rack_foot_{side}_{i}", foot.cut(bore), TEAL
            tube = cq.Workplane("XY", origin=(x, y, 0)).circle(5).circle(3).extrude(h)
            yield f"rack_tube_{side}_{i}", tube, ALLOY
    yield "rack_anchors", screws([(x, y) for x in FEET for y in SIDES], LIFT), ALLOY
    yield from crossbars()


def crossbars():
    for i, x in enumerate(BARS):
        bar = box((24, 172, TOP - LIFT), (x, 0, (TOP + LIFT) / 2), 5)
        holes = [(x, y) for y in (*SIDES, -35, 35)]
        bar = bar.cut(cq.Workplane("XY").pushPoints(holes).circle(2.75).extrude(TOP))
        for y in (-55, 55):
            bar = bar.cut(box((10, 14, 16), (x, y, LIFT + 5), 4))
        yield f"rack_cross_{i}", bar.edges(">Z").fillet(1), TEAL
    yield "rack_caps", screws([(x, y) for x in BARS for y in SIDES], TOP), DARK


def cargo():
    # The bin floor spans both beams. Mounting ears stay outside the cavity.
    points = [(BIN_X + dx, y) for dx in (-42, 42) for y in SIDES]
    floor = box((120, 172, 5), (BIN_X, 0, LIFT + 2.5), 8)
    floor = floor.cut(cq.Workplane("XY").pushPoints(points).circle(2.75).extrude(TOP))
    shell = box((116, 128, 58), (BIN_X, 0, LIFT + 34), 10)
    inside = box((110, 122, 62), (BIN_X, 0, LIFT + 36), 7)
    yield "bin_body", floor.union(shell.cut(inside)), ALLOY
    yield "bin_caps", screws(points, LIFT + 5), DARK
    rim = box((118, 130, 3), (BIN_X, 0, LIFT + 64.5), 10)
    yield "lid_seal", rim, DARK
    lid = box((120, 132, 9), (BIN_X, 0, LIFT + 70.5), 11).edges(">Z").fillet(3)
    for y in (-40, 0, 40):
        lid = lid.cut(box((88, 18, 5), (BIN_X, y, LIFT + 75), 8))
    yield "lid_top", lid, TEAL
    for i, y in enumerate((-69, 69)):
        yield f"lid_latch_{i}", box((26, 6, 17), (BIN_X, y, LIFT + 64), 2), AMBER


def equipment():
    yield from dock_equipment()
    rack = cq.Assembly()
    for name, part, color in frame():
        rack.add(part, name=name, color=cq.Color(*color))
        yield name, part, color
    rack.export(str(BUILD / "twin_frame.step"))
    yield from cargo()


def mount(robot):
    x, y, z = DOCK_ORIGIN
    access = box((40, orin.WIDTH, orin.HEIGHT), (x + orin.FRONT + 20, y, z + orin.HEIGHT / 2))
    return expansion(robot, True, equipment=equipment(), stem="twin",
                     mount=(0, 0, TOP), access=access)


def preview(scene):
    html = scene_to_html(scene)
    hook = "scene.add(gltf.scene);"
    if hook not in html:
        raise ValueError("Unexpected trimesh viewer template")
    return html.replace(hook, hook + """
const panel=document.createElement('div');
panel.style.cssText='position:fixed;top:16px;left:16px;background:#f7fafcf5;border:1px solid #d9e3e9;border-radius:14px;padding:14px 16px;font:14px/1.9 system-ui;color:#203343';
panel.innerHTML=`<b>AS2 × PiPER　双纵梁背架</b><br>
<button>整机</button><button>安装位</button><button>裸架</button><button>后仓</button><br>
<label><input type="checkbox">机械臂</label><label><input type="checkbox">Orin</label><br>
<label><input type="checkbox">载物箱</label><label><input type="checkbox">箱盖</label><br>
<small>概念装配 · 孔位与承载待验证</small>`;
document.body.append(panel);
const [arm,dock,bin,lid]=panel.querySelectorAll('input');
let mode=0;
function refresh(){
  lid.disabled=!bin.checked;
  gltf.scene.traverse(n=>{
    if(n.name==='arm_mount') n.visible=arm.checked;
    if(n.name.startsWith('orin_')) n.visible=dock.checked;
    if(n.name.startsWith('bin_')) n.visible=bin.checked;
    if(n.name.startsWith('lid_')) n.visible=bin.checked && lid.checked;
    if(n.isMesh && !/^(rack_|bin_|lid_|orin_|piper_)/.test(n.parent.name))
      n.visible=mode!==2;
  });
  render();
}
panel.querySelectorAll('input').forEach(el=>el.onchange=refresh);
requestAnimationFrame(()=>{
  const views=[
    [[.72,.55,1.13],[0,.068,0]],
    [[.12,.32,.43],[-.07,.13,0]],
    [[.146,.395,.315],[-.076,.111,0]],
    [[-.376,.407,.289],[-.109,.14,0]]
  ];
  const buttons=panel.querySelectorAll('button');
  buttons.forEach((b,i)=>{
    b.style.cssText='font:inherit;border:0;border-radius:6px;padding:1px 8px;cursor:pointer;margin:6px 2px';
    b.onclick=()=>{
      mode=i;
      buttons.forEach(el=>{el.style.background=el===b?'#106e70':'#e7eef2';el.style.color=el===b?'white':'#294253'});
      arm.checked=i<2;
      dock.checked=i!==2;
      bin.checked=i===0 || i===3;
      lid.checked=i!==3;
      camera.position.fromArray(views[i][0]);
      controls.target.fromArray(views[i][1]);
      camera.up.set(0,1,0);
      camera.lookAt(controls.target);
      controls.update();
      refresh();
    };
  });
  buttons[0].click();
});
""")


if __name__ == "__main__":
    build("as2_twin", mount, viewer=preview)
