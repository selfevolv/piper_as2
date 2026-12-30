import {createApp, h, reactive} from 'vue'
import {createPinia} from 'pinia'
import {useRtc} from '../../frontend/communication/webrtc/rtc'
import ControlSession from '../../frontend/control/drive/ControlSession.vue'
import Drive from '../../frontend/control/drive/Drive.vue'
import Onboard from '../../frontend/app/Onboard.vue'
import Camera from '../../frontend/shared/components/Camera.vue'

export function mount(mode, config) {
  const app = createApp({drive:() => h(ControlSession, null, () => h(Drive)), onboard:Onboard, camera:Camera}[mode])
  const pinia = createPinia()
  app.use(pinia).provide('config', config).provide('layout', reactive({}))
  const rtc = useRtc(pinia)
  app.mount(document.body)
  return {rtc, unmount:() => app.unmount()}
}
