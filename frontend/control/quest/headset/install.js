import {saveLink} from './link.js'
const result=document.getElementById('result')
const ticket=location.hash.slice(1)
history.replaceState(null,'','/setup')
async function post(path) {
  const response=await fetch(path,{method:'POST',body:ticket,cache:'no-store'})
  if (!response.ok) throw Error('安装授权失效，请从电脑重新安装')
  return response.json()
}
async function install() {
  if (!navigator.serviceWorker || !crypto.subtle) throw Error('浏览器不支持离线安装')
  const config=await post('/enroll')
  const script='/offline.js?v='+config.version
  const registration=await navigator.serviceWorker.register(script,{updateViaCache:'none'})
  const worker=registration.installing || registration.waiting || registration.active
  if (!worker || !worker.scriptURL.endsWith(script)) throw Error('离线版本未更新')
  await new Promise((resolve,reject)=>{
    function check() {
      if (worker.state==='activated') resolve()
      if (worker.state==='redundant') reject(Error('离线缓存失败，请检查可用空间'))
    }
    worker.addEventListener('statechange',check)
    check()
  })
  await saveLink(config)
  await post('/done')
  result.textContent='安装完成，请收藏即将打开的无线驾驶页'
  location.replace('/')
}
install().catch(e=>{result.textContent='安装未完成 · '+e.message})
