import {AmbientLight, ConeGeometry, CylinderGeometry, DirectionalLight, Group, Mesh,
  MeshPhongMaterial, SphereGeometry, TorusGeometry} from 'three'

// The foot and heading live in map space. The number stays camera-facing.
export const pinHeight=.58

export function patrolPins(){
  const group=new Group()
  const light=new DirectionalLight(0xffffff,2.2)
  light.position.set(-3,-4,8)
  group.add(new AmbientLight(0xffffff,1.5),light)
  const ring=new TorusGeometry(.26,.043,12,48)
  const rim=new TorusGeometry(.33,.026,10,48)
  const stem=new CylinderGeometry(.027,.045,pinHeight,16).rotateX(Math.PI/2).translate(0,0,pinHeight/2)
  const hub=new SphereGeometry(.085,20,12)
  const arrow=new ConeGeometry(.115,.26,16).rotateZ(-Math.PI/2).translate(.41,0,0)
  const materials=new Map()
  function material(color){
    if(!materials.has(color))materials.set(color,new MeshPhongMaterial({
      color,shininess:45,depthTest:false,depthWrite:false,transparent:true
    }))
    return materials.get(color)
  }
  const pins=[]
  function update(stops){
    while(pins.length>stops.length)group.remove(pins.pop())
    stops.forEach((stop,i)=>{
      if(!pins[i]){
        const pin=new Group()
        for(const shape of [ring,stem,hub,arrow,rim])pin.add(new Mesh(shape,material('#ffffff')))
        pins.push(pin)
        group.add(pin)
      }
      const pin=pins[i]
      pin.visible=!!stop
      if(!stop)return
      const {point:[x,y,yaw],color}=stop
      pin.position.set(x,y,0)
      pin.rotation.z=yaw??0
      const [base,,center,direction]=pin.children
      base.material=center.material=direction.material=material(color)
      direction.visible=Number.isFinite(yaw)
    })
  }
  function dispose(){
    for(const resource of [ring,rim,stem,hub,arrow,...materials.values()])resource.dispose()
  }
  return {group,update,dispose}
}
