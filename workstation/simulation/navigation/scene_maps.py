"""Read-only views of native Nav2 scene maps. No supervisor or ROS connection."""
from io import BytesIO
import re
from zipfile import ZipFile, ZIP_DEFLATED

from starlette.responses import JSONResponse, Response

from simulation.navigation.map_archive import CLOUD, WORK, versions
from simulation.scenes.scenes import catalog


def records(scenes, key=None):
    if key and not re.fullmatch("slam-[a-f0-9]{64}", key):
        return
    for item in versions(WORK/"arena", scenes, digest=key[5:] if key else None, pixels=bool(key)):
        if not item.saved:
            continue
        scene, grid, survey = item.scene, item.grid, item.survey
        res = grid["resolution"]
        cloud = CLOUD in item.files
        formats = "PGM / YAML / PCD" if cloud else "PGM / YAML"
        meta = dict(id="slam-"+item.digest, type="map", mode="slam", name=item.name,
                    sceneId=scene["id"], scene=scene["name"], sceneVersion=survey["scene"], origin="sim",
                    originNote=f"场景建图记录与 {formats} 摘要一致", originLocked=True, sceneLocked=True,
                    created=item.created, deleted=0, size=sum(map(len, item.files.values())), readonly=True,
                    version=item.digest, frame="map", format=formats, algorithm=item.algorithm,
                    params=dict(resolution=res), frames=survey.get("scans"), resolution=res,
                    dimensions=f"{grid['width']*res:g} × {grid['height']*res:g} m",
                    hasGrid=True, hasCloud=cloud, points=survey.get("points"), plannable=item.compatible,
                    planReason="" if item.compatible else (
                        "与当前场景或坐标系不兼容，可导出栅格" if cloud else "旧栅格仅供查看和导出，请使用 FAST-LIO2 重新建图"))
        yield meta, dict(grid, version=item.digest), item.files


def get(request):
    scenes = catalog()
    key = request.query_params.get("id")
    if not key:
        return JSONResponse(dict(items=[m for m, _, _ in records(scenes)],
                                 scenes=[dict(id=s["id"], name=s["name"]) for s in scenes]))
    for meta, grid, files in records(scenes, key):
        if key != meta["id"]:
            continue
        if request.query_params.get("export") == "1":
            data = BytesIO()
            with ZipFile(data, "w", ZIP_DEFLATED) as archive:
                for name in (files if CLOUD in files else ("room.yaml", "room.pgm")):
                    archive.writestr(name, files[name])
            return Response(data.getvalue(), media_type="application/zip",
                            headers={"Content-Disposition": f'attachment; filename="{key}.zip"'})
        if request.query_params.get("cloud") == "1":
            if CLOUD not in files:
                break
            return Response(files[CLOUD], media_type="application/vnd.pointcloud.pcd")
        return JSONResponse(grid)
    return JSONResponse({"error": "场景地图不可用或版本已改变，请刷新资源库"}, 404)
