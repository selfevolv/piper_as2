// Screen-space labels only. Never feed the offsets back into map or camera coordinates.
export function layoutPins(points,width,height,{radius=16,fixed=-1,ring=0,lift=0,bottom=0}={}){
  const labels=points.map(p=>p&&lift?{...p,y:p.y-lift}:p)
  if(!width||!height)return labels
  const visible=points.filter(p=>p&&p.x>=0&&p.x<=width&&p.y>=0&&p.y<=height)
  const gap=4,spacing=2*radius+gap
  const placed=[],pending=[]
  const near=(a,b,d)=>Math.abs(a.x-b.x)<d&&Math.abs(a.y-b.y)<d&&(a.x-b.x)**2+(a.y-b.y)**2<d*d
  const free=p=>!placed.some(q=>near(p,q,spacing))&&
    !(ring&&points[fixed]&&near(p,points[fixed],ring+radius+gap))
  // Keep labels clear of the viewport toolbar and bottom controls.
  const edge=radius+gap
  const top=Math.min(edge+spacing,Math.max(edge,(height-spacing)/2))
  const last=Math.max(top,height-bottom-edge)
  const fits=({x,y})=>x>=edge&&x<=width-edge&&y>=top&&y<=last
  if(labels[fixed])placed.push(labels[fixed])
  points.forEach((p,i)=>{
    if(!p||i===fixed||p.x<0||p.x>width||p.y<0||p.y>height)return
    // Keep isolated numbers in place and leave the actual landing sites unobscured.
    const label=labels[i]
    if(fits(label)&&free(label)&&!visible.some(q=>p!==q&&near(label,q,radius+gap)))placed.push(label)
    else pending.push(i)
  })
  for(const i of pending){
    const p=points[i]
    // Start outward from the local cluster. Expand only as far as needed.
    let dx=0,dy=0
    for(const q of visible)if(near(p,q,spacing)){dx+=p.x-q.x;dy+=p.y-q.y}
    const start=Math.atan2(dy,dx)
    search:for(let d=edge;d<=Math.hypot(width,height);d+=radius){
      const n=Math.ceil(2*Math.PI*d/radius)
      for(let k=0;k<n;k++){
        const theta=start+Math.ceil(k/2)*(k%2?1:-1)*2*Math.PI/n
        const x=p.x+d*Math.cos(theta),y=p.y+d*Math.sin(theta)
        const candidate={x,y}
        if(!fits(candidate)||!free(candidate)||visible.some(q=>near(candidate,q,edge)))continue
        labels[i]={...p,x,y,anchor:p}
        placed.push(candidate)
        break search
      }
    }
  }
  // Uncross leaders by exchanging label positions, never their anchors or identities.
  const moved=labels.filter(label=>label?.anchor)
  const distance=(a,b)=>Math.hypot(a.x-b.x,a.y-b.y)
  for(let i=0;i<moved.length;i++){
    const a=moved[i]
    for(let j=0;j<i;j++){
      const b=moved[j]
      if(distance(a,b.anchor)+distance(b,a.anchor)>=distance(a,a.anchor)+distance(b,b.anchor))continue
      const {x,y}=a
      a.x=b.x;a.y=b.y
      b.x=x;b.y=y
    }
  }
  return labels
}
