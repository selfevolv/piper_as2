// Derive the environment from the destination. A bookmarked page must never
// re-use a previous tab's control authority or silently open live capture.
export function workspaceRoute({name, path, query, hash}) {
  const simulation = name==='navigation'
  const env = simulation || (name==='data' && query.env==='sim') ? 'sim' : 'real'
  if (name==='orin' || name==='faces') return {env,page:name,active:name}
  if (simulation && query.mode==='mujoco') return {env,page:'physics',active:'operate'}
  // Both historical URLs open one workspace. Only the path selects its executor.
  if ((name==='driving' && hash==='#patrol') ||
      (simulation && (hash==='#nav' || (path==='/lab' && !hash)))) {
    return {env,page:'patrol',active:'map'}
  }
  if (simulation) return {env,page:'navigation',active:hash==='#capture'?'collect':'operate'}
  if (name==='data') {
    if (![query.replay].flat().some(Boolean)) return {env,page:'collect',active:'collect'}
    if (/^#map(?:\/|$)/.test(hash)) {
      return {env,page:'map',active:'replay'}
    }
    return {env,page:'replay',active:'replay'}
  }
  return {env,page:name,active:'operate'}
}

export function workspaceLinks(env, standalone) {
  const base = standalone ? 'http://127.0.0.1:8765' : ''
  const sim = env==='sim'
  const data = standalone ? '/' : '/sensors/'
  const replay = data+'?replay=latest'+(sim?'&env=sim':'')
  const patrol = base+'/real'
  const lab = base+'/simulation'
  return {
    faces:base+'/faces',
    orin:base+'/orin',
    operate:sim?lab:base+'/real',
    collect:sim?lab+'#capture':data,
    map:sim?lab+'#nav':patrol+'#patrol', patrol,
    replay:replay+'#library', lab:lab+'#nav',
    view:replay+'#map',
  }
}

export function patrolMap(links,id) {
  return links.patrol+'?mapId='+encodeURIComponent(id)+'#patrol'
}

// A reference grid can be viewed and annotated without being loadable on the robot.
export function patrolGrid(item) {
  return !!item && item.hasGrid!==false && item.mode!=='pcd' && item.mode!=='slam' &&
    item.origin!=='sim' && !item.simulation && !String(item.source||'').startsWith('sim-')
}
