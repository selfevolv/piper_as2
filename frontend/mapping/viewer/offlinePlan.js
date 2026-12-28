// Standalone AS2 camera_init PCD only. No occupancy or navigation asset is published.
// In nominal display axes (X,-Z,Y), fit z = ax + by + c near the sensor.
function floorPlane(raw){
  const points=[]
  const stride=3*Math.max(1,Math.ceil(raw.length/3/60000))
  for(let i=0;i<raw.length;i+=stride){
    const x=raw[i],y=-raw[i+2],z=raw[i+1]
    if(x*x+y*y<16&&z>-1&&z<.25)points.push([x,y,z])
  }
  if(points.length<100)return
  let seed=42,best=0,fit
  const sample=()=>points[(seed=Math.imul(seed,1664525)+1013904223>>>0)%points.length]
  for(let t=0;t<360;t++){
    const [x,y,z]=sample(),[u,v,w]=sample(),[l,m,n]=sample()
    const d=(u-x)*(m-y)-(v-y)*(l-x)
    if(Math.abs(d)<.2)continue
    const a=((w-z)*(m-y)-(n-z)*(v-y))/d,b=((u-x)*(n-z)-(l-x)*(w-z))/d,c=z-a*x-b*y
    if(c>-.09||c<-.8||a*a+b*b>.075)continue
    let score=0
    for(const [i,j,k] of points)if(Math.abs(k-a*i-b*j-c)<.035)score++
    if(score>best){best=score;fit=[a,b,c]}
  }
  if(best<Math.max(80,points.length*.08))return
  let [a,b,c]=fit
  for(let iter=0;iter<3;iter++){
    let xx=0,yy=0,xy=0,xz=0,yz=0
    const good=points.filter(([x,y,z])=>Math.abs(z-a*x-b*y-c)<.035)
    if(good.length<80)return
    const [X,Y,Z]=[0,1,2].map(k=>good.reduce((sum,p)=>sum+p[k],0)/good.length)
    for(const [x,y,z] of good){
      xx+=(x-X)**2;yy+=(y-Y)**2;xy+=(x-X)*(y-Y);xz+=(x-X)*(z-Z);yz+=(y-Y)*(z-Z)
    }
    const det=xx*yy-xy*xy
    if(det<.04*good.length**2)return
    a=(xz*yy-yz*xy)/det;b=(yz*xx-xz*xy)/det;c=Z-a*X-b*Y
  }
  if(c<=-.8||c>=-.09||a*a+b*b>.075)return
  return [a,b,c]
}

// Select the dominant wall directions by concentration in perpendicular bins.
function wallAngle(xyz){
  const walls=[]
  for(let i=0;i<xyz.length;i+=3){
    if(xyz[i+2]>.7&&xyz[i+2]<2.1)walls.push(i)
  }
  if(walls.length<150)return 0
  const step=Math.ceil(walls.length/5000)
  let max=0,angle=0
  for(let j=-90;j<90;j++){
    const theta=j*Math.PI/360,c=Math.cos(theta),s=Math.sin(theta),bins=new Map()
    let score=0
    for(let k=0;k<walls.length;k+=step){
      const i=walls[k],x=xyz[i],y=xyz[i+1]
      for(const key of [2*Math.round((c*x-s*y)*10),2*Math.round((s*x+c*y)*10)+1]){
        const n=bins.get(key)||0
        score+=n;bins.set(key,n+1)
      }
    }
    if(score>max){max=score;angle=theta}
  }
  return angle
}

export function offlinePlan(raw){
  const plane=floorPlane(raw)
  if(!plane)return null
  const [a,b,h]=plane,L=Math.hypot(a,b,1),D=Math.hypot(a,1)
  const xyz=new Float32Array(raw.length)
  for(let i=0;i<raw.length;i+=3){
    const x=raw[i],y=-raw[i+2],z=raw[i+1]-h
    xyz[i]=(x+a*z)/D
    xyz[i+1]=(-a*b*x+(1+a*a)*y+b*z)/(D*L)
    xyz[i+2]=(z-a*x-b*y)/L
  }
  const yaw=wallAngle(xyz),c=Math.cos(yaw),s=Math.sin(yaw)
  const resolution=.1,cells=new Map()
  let left=Infinity,right=-Infinity,bottom=Infinity,top=-Infinity
  for(let i=0;i<xyz.length;i+=3){
    const x=xyz[i],y=xyz[i+1],z=xyz[i+2]
    xyz[i]=x*c-y*s;xyz[i+1]=x*s+y*c
    if(z<-.06||z>2.1)continue
    const u=Math.floor(xyz[i]/resolution),v=Math.floor(xyz[i+1]/resolution)
    left=Math.min(left,u);right=Math.max(right,u);bottom=Math.min(bottom,v);top=Math.max(top,v)
    const id=u+','+v
    let cell=cells.get(id)
    if(!cell){cell={u,v,floor:0,object:0,high:0};cells.set(id,cell)}
    if(z<=.06)cell.floor++
    else if(z<=1.4)cell.object++
    else cell.high++
  }
  const width=right-left+5,height=top-bottom+5
  if(!cells.size||width*height>4000000)return null
  const pixels=new Uint8Array(width*height).fill(127),ground=pixels.slice()
  for(const {u,v,floor,object,high} of cells.values()){
    const i=(v-bottom+2)*width+u-left+2
    if(floor)ground[i]=254
    if(high>=3) pixels[i]=0
    else if(object) pixels[i]=64
    else if(floor)pixels[i]=254
  }
  return {xyz,tilt:Math.acos(1/L)*180/Math.PI,yaw:yaw*180/Math.PI,
    grid:{width,height,resolution,origin:[(left-2)*resolution,(bottom-2)*resolution],pixels,ground,offline:true}}
}

// Relative yaw has already been normalized modulo 90 degrees. Vote for the
// translation between high structures and reject ambiguous/repetitive layouts.
export function alignFloor(base,other){
  function anchors(g){
    const a=[]
    for(let i=0;i<g.pixels.length;i++)if(g.pixels[i]===0)a.push([i%g.width,Math.floor(i/g.width)])
    return a
  }
  const a=anchors(base),b=anchors(other)
  if(Math.min(a.length,b.length)<40||a.length*b.length>5000000||
     base.resolution!==other.resolution)throw Error('高处结构不足或规模不适合自动配准')
  const turns=[(x,y)=>[x,y],(x,y)=>[-y,x],(x,y)=>[-x,-y],(x,y)=>[y,-x]]
  const peaks=[]
  for(const turn of turns){
    const votes=new Map(),stride=base.width+2*(other.width+other.height)+1
    for(const [x,y] of b){
      const [u,v]=turn(x,y)
      for(const [i,j] of a){
        const key=(j-v)*stride+i-u+other.width+other.height
        votes.set(key,(votes.get(key)||0)+1)
      }
    }
    let best=0
    for(const n of votes.values())best=Math.max(best,n)
    for(const [k,n] of votes)if(n>=best*.85&&n>=20){
      const dy=Math.floor(k/stride),dx=k-dy*stride-other.width-other.height
      peaks.push({turn,dx,dy,n})
    }
  }
  peaks.sort((x,y)=>y.n-x.n)
  const p=peaks[0]
  if(!p||2*p.n/(a.length+b.length)<.5||peaks.some(q=>q.n>=.85*p.n&&
    (q.turn!==p.turn||Math.hypot(q.dx-p.dx,q.dy-p.dy)>2)))throw Error('结构重合不足或存在多种对齐方式，未叠加')
  const ground=new Uint8Array(base.pixels.length),blocked=new Uint8Array(base.pixels.length)
  for(let k=0;k<other.ground.length;k++){
    if(other.pixels[k]===127)continue
    const [x,y]=p.turn(k%other.width,Math.floor(k/other.width)),u=x+p.dx,v=y+p.dy
    if(u<0||v<0||u>=base.width||v>=base.height)continue
    const i=v*base.width+u
    if(other.pixels[k]===254)ground[i]=1
    else if(other.ground[k]!==254)blocked[i]=1
  }
  return {ground,blocked,matches:p.n}
}

export function overlayFloor(grid,layers){
  const pixels=grid.pixels.slice(),ground=grid.ground.slice()
  let added=0,common=0
  for(let i=0;i<pixels.length;i++){
    if(ground[i]===127&&pixels[i]!==127&&layers.length&&layers.every(layer=>layer.blocked[i])){
      ground[i]=96
      common++
    }
    if(pixels[i]!==127||layers.some(layer=>layer.blocked[i])||!layers.some(layer=>layer.ground[i]))continue
    pixels[i]=ground[i]=192
    added++
  }
  return {...grid,pixels,ground,added,common}
}
