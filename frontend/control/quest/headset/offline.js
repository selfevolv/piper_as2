// The installer supplies version and assets. Only the fixed application shell is cached.
self.addEventListener('install',event=>{
  event.waitUntil((async()=>{
    const cache=await caches.open(version)
    await cache.addAll(assets.map(path=>new Request(path,{cache:'reload'})))
    await self.skipWaiting()
  })())
})
self.addEventListener('activate',event=>{
  event.waitUntil((async()=>{
    await self.clients.claim()
    for (const name of await caches.keys()) {
      if (name.startsWith('quest-') && name!==version) await caches.delete(name)
    }
  })())
})
self.addEventListener('fetch',event=>{
  const url=new URL(event.request.url)
  if (event.request.method!=='GET' || url.origin!==self.location.origin || !assets.includes(url.pathname)) return
  event.respondWith(caches.open(version).then(cache=>cache.match(url.pathname)))
})
