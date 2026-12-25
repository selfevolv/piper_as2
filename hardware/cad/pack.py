"""Enclosed twin-beam pack. Appearance and packaging study in rail_mid, mm."""
import cadquery as cq
from trimesh.viewer.notebook import scene_to_html

import orin
from assembly import BUILD, build
from d2_piper import DOCK_ORIGIN, dock_equipment
from expansion import box, expansion
from twin_beam import AMBER, BARS, BIN_X, DARK, LIFT, SIDES, TOP, frame, screws

SILVER = (0.77, 0.81, 0.85)
GRAPHITE = (0.13, 0.17, 0.22)
DECK = TOP + 4
SEAT = DECK + 3


def outline(points, z, h, radius):
    half = points + [(x, -y) for x, y in reversed(points)]
    return (cq.Workplane("XY", origin=(0, 0, z)).polyline(half).close()
            .extrude(h).edges("|Z").fillet(radius))


def fairing():
    # Leave the front of the compute dock and the AS2 service panel open.
    profile = [(-222, 65), (-204, 99), (-85, 99), (69, 98), (87, 67)]
    inner = box((278, 176, 60), (-66, 0, DECK-32), 4)
    mouth = box((36, 118, 44), (82, 0, 15), 5)
    skirt = outline(profile, 11, 10, 14).edges("<Z").chamfer(4)
    yield "skin_skirt", skirt.cut(inner).cut(mouth), GRAPHITE
    shell = outline(profile, 21, DECK - 21, 14).edges(">Z").chamfer(7)
    shell = shell.cut(inner).cut(mouth)
    # Separate top openings for the two load-bearing interfaces.
    shell = shell.cut(box((116, 116, 20), (0, 0, DECK), 17))
    shell = shell.cut(box((110, 132, 20), (BIN_X, 0, DECK), 13))
    # Side gills ahead of the trunk and cable passages along the rail exteriors.
    for s in (-1, 1):
        shell = shell.cut(box((136, 5, 9), (-32, s * 89.5, 30), 2))
    for x in range(-48, 49, 12):
        vent = (cq.Workplane().box(5, 210, 16).edges("|Y").fillet(2)
                .rotate((0, 0, 0), (0, 1, 0), 26).translate((x, 0, 31)))
        shell = shell.cut(vent)
    for s in (-1, 1):
        for y in (65, 72, 79):
            shell = shell.cut(box((50, 3.6, 10), (-9, y*s, DECK), 1.7))
    for _, _, place in stations():
        shell = shell.cut(place(port(10, 0)))
    yield "skin_cover", shell, SILVER


def carrier():
    # Detachable plate and release tabs show the interface outline only.
    plate = box((112, 112, SEAT - TOP), (0, 0, (TOP + SEAT)/2), 15)
    holes = [(x, y) for x in BARS for y in (-35, 35)]
    plate = plate.edges(">Z").chamfer(3)
    yield "seat_plate", plate.cut(cq.Workplane().pushPoints(holes).circle(2.75).extrude(70)), DARK
    for s in (-1, 1):
        yield f"seat_tab_{s+1}", box((34, 7, 3), (0, s*59.5, DECK+1.5), 3), AMBER


def pod():
    points = [(BIN_X + dx, y) for dx in (-40, 40) for y in SIDES]
    foot = box((112, 172, 5), (BIN_X, 0, LIFT+2.5), 7)
    foot = foot.cut(cq.Workplane().pushPoints(points).circle(2.75).extrude(45))
    yield "base_tray", foot, DARK
    yield "base_caps", screws(points, LIFT+5), GRAPHITE
    neck = box((106, 128, DECK-LIFT-5), (BIN_X, 0, (DECK+LIFT+5)/2), 12)
    yield "base_receiver", neck.cut(box((94, 116, 30), (BIN_X, 0, 48), 10)), DARK
    # The bin lip and lid share the same longitudinal arc. +X faces the head.
    profile = [(-210, 39), (-176, 77), (-91, 77), (-70, 52)]
    def crown(drop):
        return cq.Workplane("XZ", origin=(-109, 120, DECK+46-210-drop)).circle(210).extrude(240)

    body = outline(profile, DECK, 50, 20).edges("<Z").chamfer(4)
    well = outline([(-206, 38), (-174, 73), (-93, 73), (-74, 51)], DECK+4, 50, 16)
    yield "pod_shell", body.cut(well).intersect(crown(10)), SILVER
    blank = outline(profile, DECK, 50, 20)
    yield "lid_seal", blank.intersect(crown(8)).cut(crown(10)), GRAPHITE
    cap = blank.intersect(crown(0)).cut(crown(8))
    cap = cap.edges(cq.selectors.BoxSelector((-220,-90,DECK+1),(-60,90,DECK+49))).fillet(2)
    yield "lid_cap", cap, DARK
    for i, s in enumerate((-1, 1)):
        yield f"lid_clasp_{i}", box((32, 5, 16), (-122, s*79.5, DECK+32), 2), GRAPHITE
        yield f"lid_lever_{i}", box((22, 4, 7), (-122, s*84, DECK+32), 1.5), AMBER


def stations():
    # Local +Y is outward. Keep optical modules off the removable lid.
    for name, angle, anchor in (("left", 0, (-143, 99, 31)),
                                ("right", 180, (-143, -99, 31)),
                                ("rear", 90, (-222, 0, 31))):
        def place(part, angle=angle, anchor=anchor):
            return part.rotate((0,0,0), (0,0,1), angle).translate(anchor)
        yield name, anchor, place


def port(depth, center):
    return cq.Workplane().box(46, depth, 20).edges("|Y").fillet(7).translate((0, center, 0))


def sensors():
    for name, _, place in stations():
        yield "socket_" + name, place(port(5, -2.5)), GRAPHITE
        housing = port(7, 3.5).edges(">Y").fillet(2)
        yield "sensor_body_" + name, place(housing), DARK
        lens = cq.Workplane("XZ", origin=(0, 7, 0))
        yield "sensor_ring_" + name, place(lens.circle(8).extrude(-2)), GRAPHITE
        glass = cq.Workplane("XZ", origin=(0, 9, 0)).circle(5.5).extrude(-1)
        yield "sensor_glass_" + name, place(glass), (0.06, 0.37, 0.46)
        dots = lens.pushPoints([(-15, 0), (15, 0)]).circle(2).extrude(-0.6)
        yield "sensor_pair_" + name, place(dots), SILVER


def equipment():
    yield from dock_equipment()
    # Sink the crossbar head envelopes by 5 mm without reducing Orin clearance.
    seats = [(x, y) for x in BARS for y in SIDES]
    recess = cq.Workplane("XY", origin=(0, 0, TOP-5)).pushPoints(seats).circle(7.2).extrude(6)
    for name, part, color in frame():
        if name.startswith("rack_cross_"):
            part = part.cut(recess)
        elif name == "rack_caps":
            part = part.translate((0, 0, -5))
        yield name, part, color
    yield from fairing()
    yield from carrier()
    yield from pod()
    yield from sensors()


def mount(robot):
    x, y, z = DOCK_ORIGIN
    access = box((40, orin.WIDTH, orin.HEIGHT), (x+orin.FRONT+20, y, z+orin.HEIGHT/2))
    return expansion(robot, True, equipment=equipment(), stem="pack",
                     mount=(0, 0, SEAT), access=access)


def preview(scene):
    html = scene_to_html(scene)
    hook = "scene.add(gltf.scene);"
    if hook not in html:
        raise ValueError("Unexpected trimesh viewer template")
    return html.replace(hook, hook + """
const panel=document.createElement('div');
panel.style.cssText='position:fixed;top:16px;left:16px;background:#f7fafcf5;border:1px solid #d9e3e9;border-radius:14px;padding:14px 16px;font:14px/1.9 system-ui;color:#203343';
panel.innerHTML=`<b>AS2 × PiPER　低位背架</b><br>
<button>整机</button><button>背架</button><button>开舱</button><button>拆壳</button><button>感知</button><br>
<label><input type="checkbox">机械臂</label>　<label><input type="checkbox">外壳</label><br>
<label><input type="checkbox">任务舱</label>　<label><input type="checkbox">舱盖</label><br>
<label><input type="checkbox">侧视与后视模块</label><br><small>概念布局 · 传感器仅示意位置</small>`;
document.body.append(panel);
const [arm,skin,pod,lid,sense]=panel.querySelectorAll('input');
function refresh(){
  sense.disabled=!skin.checked;
  lid.disabled=!pod.checked;
  gltf.scene.traverse(n=>{
    if(n.name.startsWith('socket_')) n.visible=skin.checked;
    if(n.name.startsWith('sensor_')) n.visible=skin.checked && sense.checked;
    if(n.name==='arm_mount') n.visible=arm.checked;
    if(n.name.startsWith('skin_')) n.visible=skin.checked;
    if(n.name.startsWith('pod_')) n.visible=pod.checked;
    if(n.name.startsWith('lid_')) n.visible=pod.checked && lid.checked;
  });
  render();
}
panel.querySelectorAll('input').forEach(el=>el.onchange=refresh);
requestAnimationFrame(()=>{
  const views=[
    [[.66,.51,1.14],[0,.068,0]],
    [[.038,.246,.441],[-.079,.134,0]],
    [[-.36,.43,.274],[-.10,.146,0]],
    [[.109,.453,.302],[-.072,.128,0]],
    [[-.398,.24,.304],[-.107,.132,0]]
  ];
  const buttons=panel.querySelectorAll('button');
  buttons.forEach((b,i)=>{
    b.style.cssText='font:inherit;border:0;border-radius:6px;padding:1px 8px;cursor:pointer;margin:6px 2px';
    b.onclick=()=>{
      buttons.forEach(el=>{el.style.background=el===b?'#293c51':'#e7eef2';el.style.color=el===b?'white':'#294253'});
      arm.checked=i<2;
      sense.checked=i===4;
      skin.checked=pod.checked=i!==3;
      lid.checked=i!==2;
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
    build("as2_pack", mount, viewer=preview)
