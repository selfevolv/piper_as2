// Orin sends /cloud_registered in FAST-LIO's camera_init frame. As in
// sensors/mapping.py, AS2's nominal up is +Y. Keep +X and the handedness.
// Only the preview is reoriented. The decoder and saved XYZ stay untouched.
export function previewLayout(xyz,step=0,cameraInit=step>0){
  if(cameraInit){
    const display=new Float32Array(xyz.length)
    for(let i=0;i<xyz.length;i+=3){
      display[i]=xyz[i]
      display[i+1]=-xyz[i+2]
      display[i+2]=xyz[i+1]
    }
    xyz=display
  }
  // Trim isolated returns for framing only. Keep every cell in the renderer.
  const count=xyz.length/3,n=Math.min(count,8192),trim=Math.floor(n*.005)
  const axis=new Float32Array(n),lo=[],hi=[]
  for(let k=0;k<3;k++){
    for(let i=0;i<n;i++)axis[i]=xyz[3*Math.floor(i*count/n)+k]
    axis.sort()
    lo.push(axis[trim]-step/2)
    hi.push(axis[n-1-trim]+step/2)
  }
  const floor=axis[Math.floor(n*.05)],height=axis[Math.floor(n*.95)]-floor
  let cut=null
  if(n>=128&&height>1.8){
    // Require an overhead surface across the footprint. A tall wall or a
    // handful of high points alone shouldn't switch on the roof cut.
    const tiles=new Set()
    for(let i=0;i<n;i++){
      const j=3*Math.floor(i*count/n)
      if(xyz[j+2]<floor+.84*height)continue
      const x=Math.floor(10*(xyz[j]-lo[0])/(hi[0]-lo[0]))
      const y=Math.floor(10*(xyz[j+1]-lo[1])/(hi[1]-lo[1]))
      if(x>0&&x<9&&y>0&&y<9)tiles.add(10*y+x)
    }
    if(tiles.size>=16)cut=!cameraInit?floor+.84*height:Math.round((floor+Math.min(1.8,.55*height))*10)/10
  }
  return {xyz,step,cameraInit,lo,hi,floor,cut}
}

// Fit the visible part of the room in a 48 degree vertical field of view.
export function exteriorView({lo,hi},cut,aspect){
  const top=Math.max(lo[2],Math.min(hi[2],cut??hi[2]))
  const focus=[(lo[0]+hi[0])/2,(lo[1]+hi[1])/2,(lo[2]+top)/2]
  const x=hi[0]-lo[0],y=hi[1]-lo[1],z=top-lo[2]
  const az=(x>=y?-Math.PI/2:0)+.24,el=cut==null ? .85 : 1.12
  const width=Math.abs(x*Math.sin(az))+Math.abs(y*Math.cos(az))
  const depth=Math.abs(x*Math.cos(az))+Math.abs(y*Math.sin(az))
  const span=Math.max(width/Math.max(.1,aspect),depth*Math.sin(el)+z*Math.cos(el))
  const radius=span*.54/Math.tan(24*Math.PI/180)+(depth*Math.cos(el)+z*Math.sin(el))/2
  return {focus,orbit:[az,el,Math.max(1,Math.min(95,radius))]}
}

// Keep the user's view across snapshots unless a newly seen cell encloses it.
export function eyeBlocked({xyz,step},[x,y,z]){
  const r=.24+step/2
  for(let i=0;i<xyz.length;i+=3){
    if(Math.abs(xyz[i]-x)<r&&Math.abs(xyz[i+1]-y)<r&&Math.abs(xyz[i+2]-z)<r)return true
  }
  return false
}

// Pick a viewpoint on a supported patch of floor. Project a band around eye
// level into a bounded occupancy grid, then compare fans of unobstructed rays.
export function interiorView(layout){
  const {xyz,step,lo,hi,floor}=layout
  const width=hi[0]-lo[0],depth=hi[1]-lo[1],height=hi[2]-floor
  const eye=floor+Math.min(1.5,height*.53)
  if(xyz.length/3<128||height<1||Math.min(width,depth)<1)return null
  const pitch=Math.max(.12,step,Math.max(width,depth)/128)
  const w=Math.ceil(width/pitch),h=Math.ceil(depth/pitch)
  const grid=new Uint8Array(w*h)
  for(let i=0;i<xyz.length;i+=3){
    const x=Math.floor((xyz[i]-lo[0])/pitch),y=Math.floor((xyz[i+1]-lo[1])/pitch)
    if(x<0||x>=w||y<0||y>=h)continue
    const z=xyz[i+2]
    if(Math.abs(z-eye)<.32+step/2)grid[y*w+x]=2
    else if(z<eye-.45&&!grid[y*w+x])grid[y*w+x]=1
  }
  const directions=24
  const rays=Array.from({length:directions},(_,i)=>{
    const angle=i*2*Math.PI/directions
    return {angle,dx:Math.cos(angle),dy:Math.sin(angle)}
  })
  const reach=new Float32Array(rays.length)
  let best=null,score=0
  for(let y=1;y<h-1;y++)for(let x=1;x<w-1;x++){
    if(grid[y*w+x]!==1)continue
    let nearest=Infinity
    for(let i=0;i<rays.length;i++){
      const {dx,dy}=rays[i]
      let d=1
      for(;d*pitch<6;d++){
        const u=Math.round(x+d*dx),v=Math.round(y+d*dy)
        if(u<0||u>=w||v<0||v>=h||grid[v*w+u]>=2)break
      }
      reach[i]=d*pitch
      nearest=Math.min(nearest,reach[i])
    }
    if(nearest<.4+pitch)continue
    for(let i=0;i<rays.length;i++){
      const forward=reach[i],left=reach[(i+2)%directions],right=reach[(i+directions-2)%directions]
      const value=forward+Math.min(left,right)+2*nearest
      if(forward<1||value<=score)continue
      score=value
      best={position:[lo[0]+(x+.5)*pitch,lo[1]+(y+.5)*pitch,eye],heading:rays[i].angle}
    }
  }
  return best
}
