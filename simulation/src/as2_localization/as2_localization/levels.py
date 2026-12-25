"""Shared geometry for the C++ simulation, scene viewer and teaching benchmark."""
import hashlib
import json


class Levels:
    key = "levels"
    wall_height = 4.5
    boxes = [(-3.1,-4.1,37.1,-4.), (-3.1,4.,37.1,4.1),
             (-3.1,-4.,-3.,4.), (37.,-4.,37.1,4.),
             (2.,3.,3.,4.), (7.,-4.,9.,-3.), (13.,2.8,14.,4.),
             (17.,-4.,18.,-2.9), (23.,3.,25.,4.), (29.,-4.,30.,-3.)]
    supports = []
    decks = [[(x, y, z) for y in (-3.99, 3.99) for x, z in
              ((0., -.1), (28., 2.7), (37., 2.7), (37., -.2), (0., -.2))]]
    version = hashlib.sha256(json.dumps([boxes, supports, decks, wall_height]).encode()).hexdigest()

    def __init__(self, version=None):
        if version and version != self.version:
            raise ValueError("Scene version mismatch")

    def surface(self, point):
        # Visualization only. The contact solver uses the convex deck.
        x, y = point
        if abs(y) > 3.99 or x > 37. or x <= 1.:
            return 0., [0., 0.]
        return (min(x, 28.)-1.)*.1, [.1 if x < 28. else 0., 0.]

    def metadata(self):
        return dict(id=self.key, name="长坡与上层平台", version=self.version,
                    presetSurvey=False, geometry=dict(boxes=self.boxes, wallHeight=self.wall_height, decks=self.decks))
