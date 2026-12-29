const C='shortages-v57';
const FILES=['./','index.html','manifest.webmanifest','icons/icon-192.png','icons/icon-512.png','icons/maskable-512.png','icons/apple-touch-icon.png'];
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(FILES)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  const isData=u.pathname.endsWith('board.json')||u.pathname.endsWith('data.json')||u.pathname.endsWith('symbols.json')||u.pathname.endsWith('tase-symbols.json')||u.pathname.endsWith('domains.json')||u.pathname.endsWith('big-events.json')||u.pathname.endsWith('briefs.json')||u.pathname.includes('/api/');
  // Data: network first so daily updates show immediately; cache only as offline fallback.
  e.respondWith(fetch(e.request).then(async r=>{
      if(r.ok){const c=r.clone();caches.open(C).then(x=>x.put(e.request,c));return r}
      if(u.pathname.endsWith('big-events.json')){const hit=await caches.match(e.request,{ignoreSearch:true});if(hit)return hit}
      return r})
    .catch(()=>caches.match(e.request,{ignoreSearch:isData})));
});
