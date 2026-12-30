"""12 Ah battery enclosure, pads and cable clearance in rail coordinates (mm)."""

import cadquery as cq

from geometry import INK, TOP, box, loom, side_mount, up

FOAM = (0.075, 0.10, 0.12)
CASE_X = -137
CASE_PITCH = 58
CAP_TOP = TOP + 79.7


def lid(x):
    """Outside face down on the bed. The cable notch stays open to the rim."""
    rim = TOP + 9.6
    cap = box((86, 200, CAP_TOP - rim), (x, 0, (CAP_TOP + rim) / 2), 7)
    cap = cap.edges(">Z").chamfer(1.8)
    cap = cap.cut(box((80, 194, 80), (x, 0, CAP_TOP - 2.7 - 40), 4))
    # Two short returns share the rail screws with the shoe underneath.
    for s in (-1, 1):
        tab = box((74, 3, 32), (x, s * 98.5, TOP - 4)).edges("|Y and <Z").fillet(5)
        cap = cap.union(tab)
    notch = box((35, 12, 100), (x + 5, -99, 50.5)).edges("|Y and >Z").fillet(6)
    cap = cap.cut(notch)
    # Shallow flutes near the ends give purchase when lifting the shell.
    for side in (-1, 1):
        grooves = (
            cq.Workplane("YZ", origin=(x + side * 42.4, 0, 75.5))
            .pushPoints([(s * (54 + 6 * i), 0) for i in range(5) for s in (-1, 1)])
            .slot2D(39, 3.4, 90)
            .extrude(side * 2)
        )
        cap = cap.cut(grooves)
    # Keep the bed face unbroken. The lettering is a shallow flank recess.
    face = cq.Plane((x - 43, 0, 75.5), xDir=(0, -1, 0), normal=(-1, 0, 0))
    legend = cq.Workplane(face).text("12 Ah", 12, -0.55, font="Arial", kind="bold")
    return cap.cut(legend)


def pack():
    """TEVEZ 185 x 76 x 64.5 across the beams. Preserve Orin service space."""
    x, floor = CASE_X, TOP + 4
    # Print with the battery seat against the bed. No feet under a bridge.
    tray = box((86, 193.2, 5), (x, 0, floor + 2.5), 5).edges(">Z").chamfer(0.6)
    for s in (-1, 1):
        foot = box((74, 10.6, 20), (x, s * 91.3, TOP - 10)).edges("|Y and <Z").fillet(4)
        lift = box((76, 30.1, 4), (x, s * 81.55, TOP + 2), 1)
        tray = tray.union(foot).union(lift)
        # End pads flank the leads. Nominal lateral free play is 0.5 per side.
        for i in (-1, 1):
            yield f"pad_end_{s}_{i}", box((10, 4, 30), (x + 30 * i, s * 95, 73), 1), FOAM
        yield f"pad_stop_{s}", box((1.5, 148, 18), (x + s * 39.25, 0, 65)), FOAM
        yield f"pad_top_{s}", box((66, 24, 1.5), (x, s * 73, 108.75), 3), FOAM
    cap, tray = yield from side_mount(lid(x), tray, x, CASE_PITCH, "battery_", half_width=100)
    # The downward point becomes the roof of the transverse holes on the bed.
    # Keep the 5.5 mm circular clearance and close each bore at 45 degrees.
    for u in (x - CASE_PITCH / 2, x + CASE_PITCH / 2):
        relief = (
            cq.Workplane("XZ", origin=(u, 102, TOP - 10))
            .polyline([(-2, -1.9), (0, -3.9), (2, -1.9)])
            .close()
            .extrude(204)
        )
        cap, tray = cap.cut(relief), tray.cut(relief)
    yield "battery_tray", tray, (0.14, 0.21, 0.26)
    yield "battery_cap", cap, (0.61, 0.68, 0.71)
    yield "pad_floor", box((76, 185, 2), (x, 0, floor + 6), 3), FOAM
    yield "cell_case", box((76, 185, 64.5), (x, 0, floor + 39.25)).edges().fillet(3), (0.095, 0.125, 0.16)
    # Space claims for the disconnected pack, not a pinout or wiring harness.
    plug = box((16, 10, 19), (x, -110.5, 63.5), 1.5)
    for s, color in [(-1, INK), (1, (0.83, 0.13, 0.09))]:
        u = x + s * 4
        lead = loom([(u, -92.5, 93), (u, -110.5, 93), (u, -110.5, 73)], 2.4)
        yield f"cell_lead_{s}", lead, color
        plug = plug.cut(up(x + s * 3.6, -110.5, 53, 2.35, 8))
    yield "cell_xt60", plug, (0.98, 0.63, 0.06)
    yield "cell_balance_lead", loom([(x + 18, -92.5, 93), (x + 18, -107, 93), (x + 18, -107, 79)], 1.6), INK
    yield "cell_balance", box((14, 6, 8), (x + 18, -107, 75), 1), (0.91, 0.92, 0.88)
