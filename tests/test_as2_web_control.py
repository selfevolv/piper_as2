"""Exercise AS2 web operations without importing an SDK or reaching a robot."""

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Event, Thread
import time
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))
from as2_control import Control, HOLD_SECONDS
from server import Handler


class SimulatedSport:
    names = {
        0: "PASSIVE", 1: "STAND_DOWN", 2: "STAND_UP", 3: "NORMAL_WALK",
        4: "SPORT_MODE", 5: "CLIMB_MODE", 13: "BASE_HEIGHT", 14: "POSE", 15: "EULER",
    }

    def __init__(self):
        self.mode = 1
        self.speed = 0
        self.progress = 0
        self.calls = []
        self.fail = None
        self.status_entered = Event()
        self.status_permitted = Event()
        self.status_permitted.set()

    def SetTimeout(self, seconds):
        pass

    def GetState(self, result):
        self.status_entered.set()
        if not self.status_permitted.wait(1):
            return -1
        result.update(fsm_name=self.names[self.mode], fsm_id=str(self.mode),
                      process_state=str(self.progress), speed_level=str(self.speed))
        return 0

    def __getattr__(self, method):
        modes = {"Damp": 0, "StandDown": 1, "StandUp": 2, "BalanceStand": 3,
                 "RecoveryStand": 3, "BodyHeight": 13, "BodyPosition": 14, "Euler": 15}

        def command(*args):
            self.calls.append((method, args, time.monotonic()))
            if method == self.fail:
                return -1
            if method in modes:
                self.mode = modes[method]
            elif method == "SwitchGait":
                self.mode = 3 + args[0]
            elif method == "SpeedLevel":
                self.speed = args[0]
            return 0

        return command


class WebControlTests(unittest.TestCase):
    def setUp(self):
        self.sdk = SimulatedSport()
        self.control = Control("test-interface", lambda _: self.sdk)

    def tearDown(self):
        self.control.close()

    def test_each_fixed_action_invokes_its_official_sdk_method(self):
        cases = (
            ("stand-up", 1, "StandUp", (), True),
            ("stand-down", 2, "StandDown", (), True),
            ("balance-stand", 2, "BalanceStand", (), True),
            ("recovery-stand", 0, "RecoveryStand", (), True),
            ("damp", 1, "Damp", (), True),
            ("raise-body", 3, "BodyHeight", (0.34,), False),
            ("lower-body", 3, "BodyHeight", (0.30,), False),
            ("roll-left", 3, "Euler", (-0.08, 0.0, 0.0), False),
            ("roll-right", 3, "Euler", (0.08, 0.0, 0.0), False),
            ("pitch-up", 3, "Euler", (0.0, -0.08, 0.0), False),
            ("pitch-down", 3, "Euler", (0.0, 0.08, 0.0), False),
            ("yaw-left", 3, "Euler", (0.0, 0.0, 0.08), False),
            ("yaw-right", 3, "Euler", (0.0, 0.0, -0.08), False),
            ("body-forward", 3, "BodyPosition", (0.03, 0.0, 0.0, 0.0), False),
            ("body-back", 3, "BodyPosition", (-0.03, 0.0, 0.0, 0.0), False),
            ("body-left", 3, "BodyPosition", (0.0, 0.03, 0.0, 0.0), False),
            ("body-right", 3, "BodyPosition", (0.0, -0.03, 0.0, 0.0), False),
            ("body-reset", 14, "BalanceStand", (), True),
            ("gait-walk", 4, "SwitchGait", (0,), True),
            ("gait-run", 3, "SwitchGait", (1,), True),
            ("gait-climb", 3, "SwitchGait", (2,), True),
            ("speed-low", 3, "SpeedLevel", (0,), True),
            ("speed-high", 3, "SpeedLevel", (1,), True),
            ("stop", 3, "StopMove", (), False),
        )
        for action, mode, method, args, confirmed in cases:
            with self.subTest(action=action):
                self.sdk.mode = mode
                self.sdk.calls.clear()
                code, result = self.control.command(action)
                self.assertEqual(code, 200, result)
                self.assertIs(result["confirmed"], confirmed)
                self.assertEqual([(m, a) for m, a, _ in self.sdk.calls], [(method, args)])

    def wait_for_stop(self):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            if self.sdk.calls and self.sdk.calls[-1][0] == "StopMove":
                return self.sdk.calls[-1][2]
            time.sleep(0.01)
        self.fail("watchdog did not issue StopMove")

    def test_each_jog_uses_fixed_sign_and_stops_after_tap(self):
        self.sdk.mode = 3
        cases = (
            ("forward", (0.12, 0.0, 0.0)), ("back", (-0.12, 0.0, 0.0)),
            ("left", (0.0, 0.08, 0.0)), ("right", (0.0, -0.08, 0.0)),
            ("turn-left", (0.0, 0.0, 0.25)), ("turn-right", (0.0, 0.0, -0.25)),
        )
        for i, (direction, expected) in enumerate(cases):
            with self.subTest(direction=direction):
                self.sdk.calls.clear()
                token = "token-{:03d}".format(i)
                code, result = self.control.jog(direction, "tap", token)
                self.assertEqual(code, 200, result)
                self.assertIs(result["confirmed"], False)
                self.assertEqual(result["allowed"], ["stop"])
                first_move = self.sdk.calls[0][2]
                self.assertLess(self.wait_for_stop() - first_move, HOLD_SECONDS)
                self.assertTrue(all(args == expected for method, args, _ in self.sdk.calls if method == "Move"))
                self.assertEqual(self.control.jog(direction, "renew", token)[0], 409)

    def test_hold_requires_matching_token_and_expires_without_renewal(self):
        self.sdk.mode = 3
        self.assertEqual(self.control.jog("forward", "start", "token-123")[0], 200)
        first_move = self.sdk.calls[0][2]
        self.assertEqual(self.control.jog("left", "start", "token-456")[0], 409)
        self.assertEqual(self.control.jog("left", "renew", "token-123")[0], 409)
        self.assertEqual(self.control.command("damp")[0], 409)
        time.sleep(0.15)
        self.assertEqual(self.control.jog("forward", "renew", "token-123")[0], 200)
        stopped = self.wait_for_stop()
        self.assertGreaterEqual(stopped - first_move, HOLD_SECONDS)
        self.assertLess(stopped - first_move, 0.85)
        self.assertEqual(self.control.jog("forward", "start", "token-123")[0], 409)

    def test_release_overtaking_a_pending_jog_cancels_first_move(self):
        self.sdk.mode = 3
        self.sdk.status_permitted.clear()
        replies = []
        starting = Thread(target=lambda: replies.append(self.control.jog("forward", "start", "token-789")))
        starting.start()
        try:
            self.assertTrue(self.sdk.status_entered.wait(1))
            self.assertEqual(self.control.jog("forward", "stop", "token-789")[0], 200)
        finally:
            self.sdk.status_permitted.set()
            starting.join(1)
        self.assertEqual(replies[0][0], 409)
        self.assertEqual(self.sdk.calls, [])

    def test_invalid_state_or_rejected_move_never_repeats_move(self):
        self.assertEqual(self.control.jog("forward", "tap", "token-down")[0], 409)
        self.sdk.mode = 2
        self.assertEqual(self.control.command("damp")[0], 409)
        self.sdk.mode = 3
        self.sdk.progress = 1
        self.assertEqual(self.control.command("gait-run")[0], 409)
        self.assertEqual(self.sdk.calls, [])
        self.sdk.progress = 0
        self.sdk.fail = "Move"
        self.assertEqual(self.control.jog("forward", "start", "token-fail")[0], 502)
        self.wait_for_stop()
        self.assertEqual([m for m, _, _ in self.sdk.calls], ["Move", "StopMove"])

    def test_failed_stop_requires_fresh_idle_read_to_reopen_controls(self):
        def fresh_status():
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                code, state = self.control.status()
                if code != 409:
                    return code, state
                time.sleep(0.01)
            self.fail("status blocked while recovering from StopMove failure")

        self.sdk.fail = "StopMove"
        self.sdk.mode = 3
        code, stopped = self.control.command("stop")
        self.assertEqual(code, 502)
        self.assertIs(stopped["acknowledged"], False)
        code, walking = fresh_status()
        self.assertEqual(code, 200)
        self.assertEqual(walking["allowed"], ["stop"])
        self.assertEqual(self.control.command("stand-down")[0], 409)

        self.sdk.mode = 1
        self.sdk.progress = 1
        code, changing = fresh_status()
        self.assertEqual(code, 200)
        self.assertEqual(changing["allowed"], ["stop"])
        self.assertEqual(self.control.command("stand-up")[0], 409)

        self.sdk.progress = 0
        code, grounded = fresh_status()
        self.assertEqual(code, 200)
        self.assertIn("stand-up", grounded["allowed"])
        self.assertNotIn("acknowledged", grounded)
        self.assertEqual(self.control.command("stand-up")[0], 200)

    def test_http_guardrails_reject_unsafe_requests(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            host = "127.0.0.1:{}".format(server.server_port)
            server.allowed_hosts = {host}
            server.control = self.control
            thread = Thread(target=server.serve_forever)
            thread.start()
            http = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                def request(method, path, origin=None, body=None, send_host=host):
                    headers = {"Host": send_host}
                    if origin:
                        headers["Origin"] = origin
                    if body is not None:
                        headers["Content-Type"] = "application/json"
                        body = json.dumps(body)
                    http.request(method, path, body=body, headers=headers)
                    response = http.getresponse()
                    response.read()
                    return response.status

                self.assertEqual(request("GET", "/api/status"), 200)
                self.assertEqual(request("GET", "/api/status", send_host="evil.test"), 403)
                self.assertEqual(request("GET", "/api/command/stand-up"), 404)
                self.assertEqual(request("POST", "/api/command/stand-up", "http://evil.test"), 403)
                self.assertEqual(request("POST", "/api/command/front-flip", "http://" + host), 404)
                self.assertEqual(request("POST", "/api/jog/forward", "http://" + host,
                                         {"phase": "tap", "token": 123}), 400)
                self.assertEqual(self.sdk.calls, [])
                self.assertEqual(request("POST", "/api/posture/stand-up", "http://" + host), 200)
                self.assertEqual([m for m, _, _ in self.sdk.calls], ["StandUp"])
            finally:
                http.close()
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
