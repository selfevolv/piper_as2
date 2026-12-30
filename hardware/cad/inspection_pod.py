"""Low-profile inspection pod, sensor envelopes and sample tubing."""

import cadquery as cq

from four_rails import SHIFT
from geometry import ALLOY, TOP, box, side_mount, up


def electronics(shell, tray, rear, front, h, roof):
    """Layout only. ZCE04B envelope per Winsen, mounting patterns and USB board estimated."""
    green, blue = (0.04, 0.46, 0.32), (0.06, 0.32, 0.65)
    ink, white, gold = (0.09, 0.13, 0.18), (0.94, 0.95, 0.90), (0.93, 0.63, 0.22)

    def axial(u, y, h, r, length):
        return cq.Workplane("YZ", origin=(u, y, h)).circle(r).extrude(length)

    # Locate each board from its own wall so the envelopes never scale with the case.
    sense = rear + 28.8
    usb = front - 13
    board = box((1.6, 41, 41), (sense, 0, h)).edges("|X").fillet(2)
    bridge = box((1.6, 48, 26), (usb, -64, h)).edges("|X").fillet(2)

    def post(u, y, w, d, top):
        bottom = TOP + 4
        return box((w, d, top - bottom), (u, y, (bottom + top) / 2), 1)

    # Fasten the gas board from the probe side. Leave a window for its harness.
    for j in (-1, 1):
        y = j * 18
        tray = tray.union(post(sense + 4.3, y, 7, 5, h + 20.5))
        for k in (-1, 1):
            v = h + 18 * k
            tray = tray.cut(axial(sense + 0.2, y, v, 1.05, 6.5))
            board = board.cut(axial(sense - 1.8, y, v, 1.35, 4))
            head = axial(sense - 0.8, y, v, 2.2, -1.6).cut(axial(sense - 2.5, y, v, 0.95, 0.8))
            yield f"gas_sense_head_{j}_{k}", head.union(axial(sense - 0.8, y, v, 1, 7)), ALLOY

    # USB board rests in an edge channel; two screw seats on the back ribs.
    tray = tray.union(post(usb + 3.8, -64, 6, 45, h - 12.5))
    tray = tray.union(box((5, 42, 3), (usb - 1.7, -64, h - 14.5)))
    for j in (-1, 1):
        y = -64 + 18 * j
        v = h + 9
        tray = tray.union(post(usb + 3.8, y, 6, 6, h + 10.5))
        tray = tray.cut(axial(usb, y, v, 1.05, 6))
        bridge = bridge.cut(axial(usb - 1, y, v, 1.35, 3))
        head = axial(usb - 0.8, y, v, 2.2, -1.6).cut(axial(usb - 2.5, y, v, 0.95, 0.8))
        yield f"gas_usb_head_{j}", head.union(axial(usb - 0.8, y, v, 1, 6)), ALLOY
    yield "gas_sense_pcb", board, green
    yield "gas_usb_pcb", bridge, blue
    for i, (y, d) in enumerate([(-9.6, -9.6), (9.6, -9.6), (-9.6, 9.6), (9.6, 9.6)]):
        v = h + d
        yield f"gas_sensor_{i}", axial(sense - 0.8, y, v, 8.7, -18), ALLOY
        yield f"gas_rim_{i}", axial(rear + 10, y, v, 8.7, -2).cut(axial(rear + 11, y, v, 6, -4)), ink
        yield f"gas_filter_{i}", axial(rear + 10, y, v, 6, -1.6), white if i != 2 else gold

    # Side-facing USB-C envelope. The recessed socket clears the removable cover.
    u = usb - 2.4
    shell = shell.cut(box((10, 10, 17), (u, -95, h)).edges("|Y").fillet(2))
    socket = box((3.2, 8, 9), (u, -87.5, h)).edges("|Y").fillet(1.5)
    yield "gas_usb_socket", socket.cut(box((2.5, 8, 8.3), (u, -88.5, h)).edges("|Y").fillet(1.2)), ALLOY
    yield "gas_usb_tongue", box((0.65, 6, 6.6), (u, -87.5, h)), ink
    for i, y in enumerate((-73, -60)):
        yield f"gas_ic_{i}", box((1.6, 9, 9), (usb - 1.6, y, h), 0.35), ink
        for j in range(6):
            for sign in (-1, 1):
                yield (
                    f"gas_pad_{i}_{j}_{sign}",
                    box((0.35, 0.75, 2), (usb - 0.975, y - 3.75 + j * 1.5, h + sign * 5.5)),
                    gold,
                )
    yield "gas_sensor_plug", box((5, 5, 15), (sense + 3.3, -13, h), 0.6), white
    yield "gas_usb_plug", box((5, 5, 15), (usb - 3.3, -51, h), 0.6), white
    start, end = sense + 5.8, usb - 5.8
    bend = min(start + 19.4, (start + end) / 2)
    for j, color in enumerate((ink, (0.92, 0.27, 0.12), gold, (0.1, 0.62, 0.74))):
        v = h + (j - 1.5) * 3
        path = (
            cq.Workplane("XY", origin=(0, 0, v))
            .moveTo(start, -13)
            .lineTo(bend - 10, -13)
            .radiusArc((bend, -23), 10)
            .lineTo(bend, -41)
            .radiusArc((bend + 10, -51), -10)
            .lineTo(end, -51)
        )
        wire = cq.Workplane("YZ", origin=(start, -13, v)).circle(0.8).sweep(path)
        yield f"gas_wire_{j}", wire, color
    yield from environment_parts(shell, tray, rear, front, h, roof)


def environment_parts(shell, tray, rear, front, h, roof):
    """Envelope study, mm. Ports, cradles and tubing are provisional."""
    dark, silver = (0.13, 0.20, 0.25), (0.74, 0.80, 0.83)
    orange, violet = (0.96, 0.45, 0.10), (0.55, 0.29, 0.77)

    def block(u, y, v, w, d, b, r=0):
        part = box((w, d, b), (u, y, h + v))
        return part.edges("|X").fillet(r) if r else part

    def cylinder(u, y, v, r, length):
        return cq.Workplane("YZ", origin=(u, y, h + v)).circle(r).extrude(length)

    def support(u, y, w, d, top, r=0):
        bottom = TOP + 4 - h
        return block(u, y, (top + bottom) / 2, w, d, top - bottom, r)

    # Rear-wall ventilation banks flank the central gas grille.
    for y, count, span in [(61, 7, 30), (-65, 5, 14)]:
        for j in range(-(count // 2), count // 2 + 1):
            shell = shell.cut(block(rear + 2, y + 5 * j, 0, 8, 2.8, span, 1.3))

    # SPS30, 41 x 41 x 12. A shelf and two lateral guides locate the case.
    yield "gas_dust_frame", block(rear + 13, 61, 0, 10, 41, 41, 3), dark
    cover = block(rear + 7, 61, 0, 2, 41, 41, 3)
    for j in (-1, 1):
        cover = cover.cut(block(rear + 7, 61 + j * 12, 0, 4, 7, 20, 2))
        yc = 61 + j * 22.3
        tray = tray.union(support(rear + 12, yc, 15, 3, 21, 1))
        for dx in (5, 19):
            tray = tray.union(support(rear + dx, 61 + j * 19.8, 2, 5, 21, 1))

    tray = tray.union(support(rear + 12, 61, 15, 44, -20.5, 1))
    # Cantilever behind the case with a short retaining tooth.
    tray = tray.union(block(rear + 19.5, 61, -0.5, 2, 9, 46))
    tray = tray.union(block(rear + 18, 61, 21.7, 4, 9, 2).edges("<X and >Z").chamfer(0.8))
    yield "gas_dust_cover", cover, silver
    yield "gas_dust_mark", block(rear + 5.8, 61, 0, 0.4, 5, 26, 1.5), orange

    # SHT40 breakout, mounted at the opposite end of the rear wall.
    pcb = block(rear + 10, -65, 0, 1.6, 25.4, 17.8, 2)
    tray = tray.union(support(rear + 10, -65, 6, 30, -8.9))
    for j in (-1, 1):
        y = -65 + j * 14.2
        tray = tray.union(support(rear + 10, y, 6, 2.6, 9.5))
        # The front lip ends below the side connectors so the PCB can slide in.
        tray = tray.union(support(rear + 8, -65 + j * 12, 2, 3, -4))
        tray = tray.union(support(rear + 12, -65 + j * 12, 2, 3, 9))
    tray = tray.union(support(rear + 12, -65, 2, 5, 10.5))
    tray = tray.union(block(rear + 10.5, -65, 10, 4, 5, 1.6).edges("<X and >Z").chamfer(0.6))
    for j in (-1, 1):
        y = -65 + 9.5 * j
        yield f"gas_rh_socket_{j}", block(rear + 7.7, y, 1, 3, 5, 7, 0.6), (0.91, 0.92, 0.89)
    yield "gas_rh_board", pcb, violet
    yield "gas_rh_chip", block(rear + 8.45, -65, 0, 1.5, 3, 3, 0.35), dark
    for j in range(-2, 3):
        yield f"gas_rh_pad_{j}", cylinder(rear + 9.2, -65 + j * 2.54, 6, 1, -0.25), orange

    # NMP 03 class pump. Fit-check only, no sealed sample cell or rated plumbing.
    # Open snap saddle, elastomer sleeve and end stops.
    motor = front - 28
    saddle = support(motor + 8, 30, 14, 20, 6.5, 2).cut(cylinder(motor, 30, 0, 7.5, 16))
    saddle = saddle.cut(block(motor + 8, 30, 7, 16, 12, 14))
    tray = tray.union(saddle).union(support(motor + 18, 30, 4, 11, 3.5))
    tray = tray.union(support(motor - 9.5, 30, 3, 14, -6.5))
    yield "gas_pump_sleeve", cylinder(motor, 30, 0, 7.5, 16).cut(cylinder(motor - 1, 30, 0, 6.5, 18)), dark
    yield "gas_pump_motor", cylinder(motor, 30, 0, 6.5, 16), silver
    yield "gas_pump_head", block(motor - 4, 30, 0, 8, 14, 21.4, 2), orange
    for j in (-1, 1):
        yield f"gas_pump_port_{j}", cylinder(motor - 8, 30 + j * 4, 0, 1.45, -4.2), dark
    port = motor - 12.2
    outlet = motor - 27
    intake = (
        cq.Workplane("XY", origin=(0, 0, h))
        .moveTo(port, 26)
        .lineTo(rear + 13, 26)
        .radiusArc((rear + 6, 19), -7)
        .lineTo(rear + 6, 9)
    )
    exhaust = (
        cq.Workplane("XZ", origin=(0, 34, h))
        .moveTo(port, 0)
        .lineTo(outlet + 8, 0)
        .radiusArc((outlet, 8), 8)
        .lineTo(outlet, roof - h)
    )
    for name, y, path, color in [("in", 26, intake, (0.03, 0.67, 0.72)), ("out", 34, exhaust, orange)]:
        tube = cq.Workplane("YZ", origin=(port, y, h)).circle(1.8).circle(1.15).sweep(path)
        yield "gas_pump_" + name, tube, color
    shell = shell.cut(up(outlet, 34, roof - 4, 2.2, 6))
    yield "gas_tray", tray, (0.22, 0.45, 0.48)
    yield "gas_shell", shell, (0.52, 0.62, 0.68)


def _pod(x):
    """One-piece shell with side fasteners and integral intake slots."""
    z = TOP
    # Depth along the rail, height above the rail and probe axis above the rail.
    depth, height, axis = (76, 60, 31)
    rear, front = x - depth / 2, x + depth / 2
    # 4 mm outer skirt and 6 mm tray returns share each side screw.
    drop = 20
    shell = box((depth, 192, height + drop), (x, 0, z + (height - drop) / 2), 9).edges(">Z").fillet(7)
    cavity = box((depth - 6, 184, height + drop - 2), (x, 0, z + (height - drop) / 2 - 2), 5).edges(">Z").fillet(4)
    shell = shell.cut(cavity).cut(box((depth + 4, 184, drop + 1), (x, 0, z - (drop + 1) / 2)))
    tray = box((depth - 8, 183.4, 5), (x, 0, z + 2.5), 7)
    mount, pitch = (x - 2, 48)
    for side in (-1, 1):
        tray = tray.union(box((pitch + 16, 6, drop), (mount, side * 89, z - drop / 2)).edges("|Y").fillet(3))
    shell, tray = yield from side_mount(shell, tray, mount, pitch)

    # Cut the grille directly in the wall, with a shallow recessed surround.
    face = cq.Workplane("YZ", origin=(rear - 1, 0, z + axis))
    span = 6
    recess = face.rect(10 * span + 20, 42).extrude(2).edges("|X").fillet(8)
    shell = shell.cut(recess)
    for j in range(-span, span + 1):
        length = 31 - 3 * max(0, abs(j) - span + 2)
        shell = shell.cut(face.center(5 * j, 0).slot2D(length, 2.8, 90).extrude(6))
    # Leave a web between the vent bank and the pump outlet at Y=34.
    vents = 4
    for j in range(-vents, vents + 1):
        slot = cq.Workplane("XY", origin=(x - 5, j * 6, z + height - 4)).slot2D(44, 3).extrude(6)
        shell = shell.cut(slot)
    yield from electronics(shell, tray, rear, front, z + axis, z + height)


def pod():
    # Drawing origin for the pod is 256 mm aft. Keep its local fastener IDs.
    for name, part, color in _pod(-256):
        yield name, part.translate((SHIFT, 0, 0)), color
