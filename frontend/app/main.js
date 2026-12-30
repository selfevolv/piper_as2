import '../shared/ui/ui.css'
import '../shared/styles/foundation.css'
import {createApp} from 'vue'
import {workspaceRoute} from './workspaceRoutes.js'
import {createPinia} from 'pinia'
import {createRouter, createWebHistory} from 'vue-router'

async function start() {
  const response = await fetch('/api/ui', {signal: AbortSignal.timeout(5000)})
  if (!response.ok) throw Error('无法读取工作台配置')
  const config = await response.json()
  const tools = {
    diagnostics: () => import('../communication/diagnostics/ConnectionDiagnostics.vue'),
    onboard: () => import('./Onboard.vue'),
  }
  const tool = tools[config.entry]
  const root = await (tool || (() => import('./App.vue')))()
  const app = createApp(root.default).use(createPinia()).provide('config', config)
  if (tool) {
    await import('../shared/styles/sidebar.css')
    await import('../shared/styles/as2.css')
    if (config.entry === 'diagnostics') await import('../communication/diagnostics/webrtc.css')
  } else {
    const data = () => import('../data/library/Data.vue')
    const routes = config.entry === 'sensors' ? [{path:'/', name:'data', component:data}] : [
      {path:'/', name:'overview', component:() => import('./Overview.vue')},
      {path:'/faces', name:'faces', component:() => import('../perception/camera/FaceEnrollment.vue')},
      {path:'/orin', name:'orin', component:() => import('../communication/orin/OrinStatus.vue')},
      {path:'/diagnostics', name:'diagnostics', component:() => import('../communication/diagnostics/ConnectionDiagnostics.vue')},
      {path:'/real', name:'driving', component:() => import('../control/drive/Drive.vue')},
      {path:'/storage', redirect:'/sensors/?replay=latest#onboard'},
      // A bare alias of /simulation makes an exit from /lab to the operator
      // page a duplicate navigation. Canonicalize before installing the controls.
      {path:'/lab',redirect:to=>({name:'navigation',query:to.query,hash:to.hash||'#nav'})},
      {path:'/simulation', alias:'/before/arm-test/python', name:'navigation',
        component:() => import('../simulation/session/Navigation.vue')},
      {path:'/pointcloud', name:'controls-page', component:() => import('../perception/cloud/PointCloud.vue')},
      {path:'/sensors/', name:'data', component:data},
    ]
    const router = createRouter({history:createWebHistory(), routes})
    router.beforeEach(to => {
      if (to.name === 'data' && /^#map\/offline(?:\/|$)/.test(to.hash)) {
        return {name:'data',query:{...to.query,replay:'latest'},hash:'#library',replace:true}
      }
      if (to.name === 'overview' && !('overview' in to.query || 'settings' in to.query)) {
        return {name:'driving',query:to.query,replace:true}
      }
      if (to.name === 'data' && to.query.env === 'sim' &&
          (![to.query.replay].flat().some(Boolean) || /^#map\/(live|onboard)(\/|$)/.test(to.hash))) {
        return config.entry === 'sensors'
          ? {name:'data',query:{replay:'latest',env:'sim'},hash:'#library',replace:true}
          : {name:'navigation',hash:'#capture',replace:true}
      }
      if (to.name === 'data' && /^#map\/(live|onboard)(\/|$)/.test(to.hash)) {
        return {path:to.path,replace:true}
      }
      if (to.name === 'navigation' && to.hash === '#map') {
        return {name:'data', query:{replay:'latest',env:'sim'}, hash:'#map', replace:true}
      }
    })
    const {prepareStyles}=await import('./workspaceStyles.js')
    router.beforeEach(async to=>{ await prepareStyles(to.name,workspaceRoute(to).page) })
    // Wait for the nested workspace before committing the new route and its header.
    router.beforeResolve(async to => {
      const {page}=workspaceRoute(to)
      if (page==='collect') await import('../data/capture/TaskDesk.vue')
      else if (page==='patrol' && to.name==='driving') await import('../navigation/mission/LiveNavigation.vue')
      else if (page==='physics') await import('../simulation/session/Physics.vue')
      else if (page==='map') await import('../mapping/workspace/Mapping.vue')
      else if (page==='replay' && ['#library','#onboard'].includes(to.hash) && config.entry!=='sensors')
        await import('../data/library/Storage.vue')
    })
    app.use(router)
    await router.isReady()
  }
  app.mount(document.body)
}

start().catch(error => {
  console.error(error)
  document.body.textContent = '工作台加载失败，请检查本机服务并刷新页面。'
})
