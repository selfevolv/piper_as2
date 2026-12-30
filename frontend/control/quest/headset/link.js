// Only the USB installer can enroll this browser. The LAN carries encrypted SDP only.
const encoder=new TextEncoder()
function storeLink(value) {
  return new Promise((resolve,reject)=>{
    const open=indexedDB.open('as2-quest',1)
    open.onupgradeneeded=()=>open.result.createObjectStore('link')
    open.onerror=()=>reject(open.error)
    open.onsuccess=()=>{
      const db=open.result
      const tx=db.transaction('link',value?'readwrite':'readonly')
      const store=tx.objectStore('link')
      const request=value?store.put(value,'pc'):store.get('pc')
      tx.oncomplete=()=>{db.close();resolve(request.result)}
      tx.onabort=()=>{db.close();reject(tx.error)}
    }
  })
}
export async function saveLink({endpoint,key}) {
  const bytes=Uint8Array.from(atob(key),ch=>ch.charCodeAt(0))
  const secret=await crypto.subtle.importKey('raw',bytes,'AES-GCM',false,['encrypt','decrypt'])
  await storeLink({endpoint,secret})
}

function pairingError(hint) {
  return Object.assign(Error(hint),{name:'PairingError'})
}

let link
export async function pairWireless(data) {
  link ??= await storeLink()
  if (!link) throw pairingError('未找到配对资料，请用 USB 重新安装')
  const {endpoint,secret}=link
  const iv=crypto.getRandomValues(new Uint8Array(12))
  const encrypted=await crypto.subtle.encrypt({
    name:'AES-GCM',iv,additionalData:encoder.encode('AS2-Quest-1')
  },secret,encoder.encode(JSON.stringify(data)))
  const body=new Uint8Array(iv.length+encrypted.byteLength)
  body.set(iv)
  body.set(new Uint8Array(encrypted),iv.length)
  const response=await fetch(endpoint+'/pair',{method:'POST',body,credentials:'omit',redirect:'error',
    cache:'no-store',signal:AbortSignal.timeout(3000)})
  if (response.status===503) throw pairingError('电脑配对服务已连接，请用 -VR 启动工作台')
  if (response.status===400) throw pairingError('配对请求已过期，正在重试')
  if (!response.ok) throw pairingError('配对未通过，请核对设备和配对资料')
  const raw=new Uint8Array(await response.arrayBuffer())
  const additionalData=new Uint8Array([...encoder.encode('AS2-PC-1'),...iv])
  const plain=await crypto.subtle.decrypt({name:'AES-GCM',iv:raw.slice(0,12),additionalData},secret,raw.slice(12))
  return JSON.parse(new TextDecoder().decode(plain))
}
