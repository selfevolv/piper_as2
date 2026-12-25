"""AS2 sport operations not exposed by unitree-webrtc-sdk 1.3.1."""
from math import isfinite

from unitree_webrtc_sdk.as2.sport.sport_client import AsyncSportClient as _Sport
from unitree_webrtc_sdk.rpc.client import make_blocking

BODY_POSITION, FRONT_FLIP, BACK_FLIP = 1009, 1020, 1021


class AsyncSportClient(_Sport):
    # Bind coroutines directly so the blocking wrapper never re-enters its own loop.
    Handshake = _Sport.HandShake
    SetAutoRecovery = _Sport.SetAutoRecover

    def Init(self):
        super().Init()
        for api in (BODY_POSITION, FRONT_FLIP, BACK_FLIP):
            self._RegistApi(api, 0)

    async def BodyPosition(self, x: float, y: float, z: float, yaw: float) -> int:
        pose = dict(x=float(x), y=float(y), z=float(z), yaw=float(yaw))
        if not all(map(isfinite, pose.values())):
            raise ValueError("BodyPosition requires finite coordinates and yaw")
        return await self._CallCode(BODY_POSITION, pose)

    async def FrontFlip(self) -> int:
        return await self._CallCode(FRONT_FLIP)

    async def BackFlip(self) -> int:
        return await self._CallCode(BACK_FLIP)


SportClient = make_blocking(AsyncSportClient)
