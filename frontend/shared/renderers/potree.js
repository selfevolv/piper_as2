// Copyright (c) 2011-2020, Markus Schütz. See ../../entries/public/Potree-LICENSE.txt.
// Adapted from Potree b58a590ed6f1d2d19378f381149539b57f88416f:
// src/materials/shaders/edl.fs. EDL originally by Christian Boucheny (CloudCompare).
import * as T from 'three'
import {FullScreenQuad} from 'three/addons/postprocessing/Pass.js'

const depthGLSL=`
  uniform sampler2D surface;
  uniform vec2 nearFar;
  uniform bool ortho;
  float distanceAt(vec2 uv){
    float z=texture2D(surface,uv).x;
    float n=nearFar.x, f=nearFar.y;
    return ortho ? mix(n,f,z) : n*f/mix(f,n,z);
  }
`

// Preserve voxel depth for the grid and mission overlays.
export function cloudPass(renderer,scene){
  const size=new T.Vector2()
  const nearest={minFilter:T.NearestFilter,magFilter:T.NearestFilter}
  const target=new T.WebGLRenderTarget(1,1,{...nearest,depthTexture:new T.DepthTexture(1,1)})
  const post=new T.ShaderMaterial({
    uniforms:{base:{value:target.texture},surface:{value:target.depthTexture},
      resolution:{value:size},pixelRatio:{value:1},nearFar:{value:new T.Vector2()},
      ortho:{value:false},edl:{value:true}},
    vertexShader:`
      varying vec2 vUv;
      void main(){vUv=uv;gl_Position=vec4(position.xy,0.,1.);}`,
    fragmentShader:`
      ${depthGLSL}
      varying vec2 vUv;
      uniform sampler2D base;
      uniform bool edl;
      uniform vec2 resolution;
      uniform float pixelRatio;
      float response(float depth,float radius){
        vec2 uvRadius=radius*pixelRatio/resolution;
        float sum=0.;
        for(int i=0;i<8;i++){
          float a=float(i)*.7853981634;
          vec2 p=vUv+uvRadius*vec2(cos(a),sin(a));
          float neighbourDepth=log2(distanceAt(p));
          sum+=max(0.,depth-neighbourDepth);
        }
        return sum/8.;
      }
      void main(){
        float z=texture2D(surface,vUv).x;
        if(z>=1.)discard;
        vec3 color=texture2D(base,vUv).rgb;
        if(edl){
          float depth=log2(distanceAt(vUv));
          float res=.75*response(depth,1.)+.25*response(depth,3.);
          color*=max(.12,exp(-res*300.*.65));
        }
        gl_FragColor=vec4(color,1.);
        gl_FragDepth=z;
        #include <colorspace_fragment>
      }`
  })
  const quad=new FullScreenQuad(post)
  function draw(camera,enhanced,viewportSize){
    // Stereo maps share an atlas. Process only the current eye's tile.
    if(viewportSize)size.copy(viewportSize)
    else renderer.getDrawingBufferSize(size)
    target.setSize(size.x,size.y)
    const u=post.uniforms
    u.pixelRatio.value=renderer.getPixelRatio()
    u.nearFar.value.set(camera.near,camera.far)
    u.ortho.value=!!camera.isOrthographicCamera
    renderer.setRenderTarget(target)
    if(!renderer.autoClear)renderer.clear()
    renderer.render(scene,camera)
    u.edl.value=enhanced
    renderer.setRenderTarget(null)
    quad.render(renderer)
  }
  return {draw,dispose(){
    target.dispose()
    post.dispose()
    quad.dispose()
  }}
}
