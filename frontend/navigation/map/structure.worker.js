import {structureContours} from './structure.js'

self.onmessage=({data:{grid,xyz}})=>{
  const result=structureContours(grid,xyz)
  self.postMessage(result,[result.density.buffer])
}
