import {octreeFrame} from './octree.js'

// Use the same Three.js addon for the map and data-center thumbnails.
export async function positions(response){
  const buffer=await response.arrayBuffer()
  if(response.headers.get('content-type')!=='application/vnd.pointcloud.pcd')return new Float32Array(buffer)
  const {PCDLoader}=await import('three/addons/loaders/PCDLoader.js')
  const cloud=new PCDLoader().parse(buffer)
  const xyz=cloud.geometry.getAttribute('position')?.array
  const rgb=cloud.geometry.getAttribute('color')?.array
  if(xyz&&rgb?.length===xyz.length)xyz.rgb=rgb
  cloud.geometry.dispose()
  cloud.material.dispose()
  if(!xyz?.length||!xyz.every(Number.isFinite))throw Error('地图缺少有效的 XYZ 坐标')
  return xyz
}

// Modern AS2 jobs export the cleaned cloud as PCD. Older paired maps may
// carry a separately checksummed static.xyz in the levelled map frame.
export async function mapCloud(id,staticPoints,signal,base='./maps/'){
  const kind=staticPoints?'static':'cloud'
  const response=await fetch(base+kind+'?id='+encodeURIComponent(id),{signal,cache:'no-store'})
  if(!response.ok)throw Error(staticPoints?'静态点云读取或校验失败':'无法读取地图点云')
  const xyz=await positions(response)
  if(!xyz.length||xyz.length%3||staticPoints&&xyz.length!==3*staticPoints||!xyz.every(Number.isFinite))
    throw Error('地图点云数据不完整')
  return xyz
}

export function previewFrame(encoded){
  if(typeof encoded!=='string')return null
  const compressed=encoded.startsWith('pcl:')
  if(compressed)encoded=encoded.slice(4)
  if(!encoded.length||encoded.length>49152||encoded.length%4)return null
  try{
    const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0))
    if(compressed)return octreeFrame(bytes)
    if(bytes.length%12)return null
    const xyz=new Float32Array(bytes.buffer)
    return xyz.every(Number.isFinite)?{xyz,step:0}:null
  }catch{return null}
}
