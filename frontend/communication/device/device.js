import {computed, inject, onScopeDispose, reactive, shallowReactive, shallowRef, watch} from 'vue'
import {defineStore} from 'pinia'
import {sensorRequest} from '../../app/workspace'
import {useRtc} from '../webrtc/rtc'

export const collecting = phase => ['starting','recording','closing','processing','syncing'].includes(phase)

// Device settings and transport belong to this tab. Motion permission stays page-local.
export const useDevice = defineStore('device', () => {
  const config = inject('config')
  const rtc = useRtc()
  // Only retain storage snapshots within this connection, never across AS2 switches.
  const storage = shallowRef(shallowReactive({}))
  watch(()=>rtc.connected, ()=>{storage.value=shallowReactive({})}, {flush:'sync'})
  const panel = shallowReactive({pending:'', feedback:'', devices:null, cloud:null, temporary:false, identity:'', collecting:false})
  const form = reactive({mode:'STA-L', target:config.ip || '', wired:'', ap:'192.168.12.1', source:config.source || '',
    key:'', region:'cn', email:'', password:'', serial:''})
  const target = computed(() => {
    if (form.mode === 'WIRED') return form.wired.trim()
    return (form.mode === 'AP' ? form.ap : form.target).trim()
  })
  // Advertise only the validated session, never credentials or control leases.
  const tabs = typeof BroadcastChannel==='function' && config.entry==='dashboard'
    ? new BroadcastChannel('as2.workbench') : null
  let active, detached=false
  function announce(){
    // Auto-join matches a configured IP. Cloud sessions require their own account and device selection.
    if(rtc.connected && active?.group && active.ip){
      const {group,ip,link_mode}=active
      tabs?.postMessage({group,ip,mode:link_mode})
    }
  }
  if(tabs){
    tabs.onmessage=({data})=>{
      if(data==='discover')return announce()
      if(detached || rtc.connected || panel.pending || !data?.group || data.mode!==form.mode)return
      if(data.ip!==target.value || form.key)return
      operate('connect',data.group)
    }
    tabs.postMessage('discover')
    onScopeDispose(()=>tabs.close())
  }
  async function readCloud(){
    panel.temporary=false
    panel.cloud=null
    try{
      const response=await fetch('/api/cloud-status',{cache:'no-store'})
      panel.cloud=response.ok ? await response.json() : {}
    }catch{ panel.cloud={} } // The manual form remains available offline.
  }
  let chooseDevice
  function selectDevice() {
    if (!chooseDevice || !form.serial) return
    chooseDevice(form.serial)
    chooseDevice = null
    panel.devices = null
    panel.pending = 'connect'
  }
  function cancelRemote() {
    if (panel.pending && form.mode === 'STA-T' && !rtc.connected) rtc.close()
  }

  async function operate(action, join) {
    if (panel.pending || (action === 'disconnect') !== rtc.connected) return
    panel.pending = action
    panel.feedback = ''
    try {
      if (action === 'disconnect' && panel.collecting) {
        const {phase} = await sensorRequest('/sensors/slam', {action:'status'}, 5000)
        panel.collecting = collecting(phase)
        if (panel.collecting) throw Error('机载任务仍在运行，请先在采集建图页结束任务。')
      }
      const body = {target:target.value, source:form.source.trim(), join}
      if (form.mode === 'WIRED') {
        body.mode = form.mode
        body.source = ''
      }
      let data
      if (action === 'connect' && form.mode === 'STA-T') {
        panel.pending = 'login'
        const login = panel.cloud?.configured&&!panel.temporary ?
          {mode:form.mode,configured:true,progress:true} :
          {mode:form.mode,progress:true, email:form.email.trim(), password:form.password, region:form.region}
        form.password = ''
        data = await rtc.connect(login, (devices, select) => {
          form.serial = devices.length === 1 ? devices[0].sn : ''
          if(form.serial){
            panel.pending='connect'
            select(form.serial)
            return
          }
          panel.devices = devices
          panel.pending = 'select'
          chooseDevice = select
        })
      } else if (action === 'connect') {
        if (!body.target && form.mode === 'STA-L') delete body.target
        body.key = form.key
        if (form.mode === 'AP') body.mode = 'AP'
        form.key = ''
        data = await rtc.connect(body)
      } else if(action==='disconnect'){
        // Closing this socket releases only its tab. The last socket owns cleanup.
        detached=true
        active=null
        rtc.close()
        panel.identity=''
        return true
      } else data = await sensorRequest('/' + action, body, 35000)
      if (data.ip && form.mode === 'STA-L') form.target = data.ip
      if (data.ip && form.mode === 'WIRED') form.wired = data.ip
      if (action === 'check') panel.feedback = data.ip + ' 已响应'
      else {
        active=data
        detached=false
        if(!join)announce()
        if (data.link_mode) form.mode = data.link_mode
        panel.identity = data.serial || data.ip || (form.mode === 'STA-T' ? form.serial : target.value)
      }
      return true
    } catch (error) {
      panel.feedback = error.name === 'TimeoutError' ? '操作超时，请重试' : error.message
      return false
    } finally {
      chooseDevice = null
      panel.devices = null
      panel.pending = ''
    }
  }
  return {form, target, panel, storage, readCloud, operate, selectDevice, cancelRemote, connected:computed(() => rtc.connected)}
})
