import * as T from 'three'

export const voxelColors=['#437ab4','#50adcf','#52d4ca','#8ad8af','#c7df91','#f4da84','#f5af68','#eb7957']

// Limit the influence of isolated returns on the height colours only. All
// occupied cells, including the extremes, are still drawn at the wire resolution.
function heightRange(xyz,step){
  const count=xyz.length/3,n=Math.min(count,8192)
  const z=new Float32Array(n)
  for(let i=0;i<n;i++)z[i]=xyz[3*Math.floor(i*count/n)+2]
  z.sort()
  const trim=Math.floor(n*.01),low=z[trim],high=z[n-1-trim]
  return low<high?[low,high]:[low-step/2,high+step/2]
}

export function voxelLayer(scene,sight){
  const geometry=new T.InstancedBufferGeometry().copy(new T.BoxGeometry())
  const cellSize={value:0},heights={value:new T.Vector2()},ceiling={value:Infinity}
  const material=new T.ShaderMaterial({
    defines:sight?{CLEAR_SIGHT:1}:{},
    uniforms:{...(sight?{observer:{value:sight.eye},focus:{value:sight.target}}:{}),
      useRGB:{value:false},cellSize,heights,ceiling,ramp:{value:voxelColors.map(c=>new T.Color(c))}},
    vertexShader:`
      attribute vec3 cellCenter, cellRGB;
      #ifdef CLEAR_SIGHT
        uniform vec3 observer, focus;
      #endif
      uniform bool useRGB;
      uniform float cellSize, ceiling;
      uniform vec2 heights;
      uniform vec3 ramp[8];
      varying vec2 faceUV;
      varying vec3 tint;
      void main(){
        // Slice by whole cells so the top of the last visible layer stays closed.
        if(cellCenter.z>ceiling){gl_Position=vec4(0.,0.,2.,1.);return;}
        #ifdef CLEAR_SIGHT
          // Cut foreground occluders only, using the same sightline in both
          // eyes. Keep the floor, the far side and all underlying samples.
          vec3 axis=observer-focus;
          vec3 offset=cellCenter-focus;
          float t=dot(offset,axis)/dot(axis,axis);
          vec3 side=offset-axis*t;
          if(offset.z>-.17 && t>0. && t<1. && dot(side,side)<.36){
            gl_Position=vec4(0.,0.,2.,1.);
            return;
          }
        #endif
        vec3 p=cellCenter+position*cellSize;
        gl_Position=projectionMatrix*modelViewMatrix*vec4(p,1.);
        faceUV=uv;
        float h=7.*clamp((cellCenter.z-heights.x)/(heights.y-heights.x),0.,1.);
        int i=min(6,int(h));
        float light=.86+dot(normal,vec3(-.11,-.06,.145));
        // Negative red marks a missing projection. Black is a valid camera sample.
        vec3 base=(useRGB && cellRGB.r>=0.) ? cellRGB : mix(ramp[i],ramp[i+1],h-float(i));
        tint=base*light*light;
      }`,
    fragmentShader:`
      varying vec2 faceUV;
      varying vec3 tint;
      void main(){
        // Fade the edge at subpixel sizes without leaving gaps between cubes.
        vec2 width=max(fwidth(faceUV),vec2(.0001));
        vec2 d=min(faceUV,1.-faceUV)/width;
        // Round the inset outline while keeping the occupied volume closed.
        float radius=min(1.5,.14/max(width.x,width.y));
        vec2 corner=max(vec2(radius)-d,0.);
        float edge=length(corner)>0.?radius-length(corner):min(d.x,d.y);
        float line=1.-smoothstep(.05,1.04,edge);
        float shade=1.-.59*line*(1.-smoothstep(.105,.50,max(width.x,width.y)));
        gl_FragColor=vec4(tint*shade*shade,1.);
        #include <colorspace_fragment>
      }`
  })
  material.defaultAttributeValues.cellRGB=[0,0,0]
  const mesh=new T.Mesh(geometry,material)
  mesh.frustumCulled=false
  mesh.visible=false
  scene.add(mesh)
  function paint(xyz,step,offset=0,rgb,range){
    mesh.visible=step>0&&!!xyz?.length
    geometry.instanceCount=mesh.visible?xyz.length/3:0
    if(!mesh.visible)return
    let centers=geometry.getAttribute('cellCenter')
    if(!centers||centers.array.length<xyz.length){
      if(centers)geometry.dispose()
      geometry.deleteAttribute('cellRGB')
      const capacity=3*2**Math.ceil(Math.log2(geometry.instanceCount))
      centers=new T.InstancedBufferAttribute(new Float32Array(capacity),3)
      centers.setUsage(T.DynamicDrawUsage)
      centers.onUpload(()=>centers.clearUpdateRanges())
      geometry.setAttribute('cellCenter',centers)
      offset=0
    }
    centers.array.set(xyz.subarray(offset),offset)
    // Several scans can arrive before the next draw. Keep all pending components.
    const start=Math.min(offset,centers.updateRanges[0]?.start??offset)
    centers.clearUpdateRanges()
    centers.addUpdateRange(start,xyz.length-start)
    centers.needsUpdate=true
    cellSize.value=step
    heights.value.fromArray(range??heightRange(xyz,step))
    material.uniforms.useRGB.value=!!rgb
    if(rgb){
      let colors=geometry.getAttribute('cellRGB')
      if(!colors){
        colors=new T.InstancedBufferAttribute(new Float32Array(centers.array.length),3)
        colors.setUsage(T.DynamicDrawUsage)
        geometry.setAttribute('cellRGB',colors)
      }
      colors.array.set(rgb)
      colors.clearUpdateRanges()
      colors.addUpdateRange(0,rgb.length)
      colors.needsUpdate=true
    }
  }
  return {paint,show(visible){mesh.visible=visible&&geometry.instanceCount>0},cut(z){ceiling.value=z??Infinity}}
}
