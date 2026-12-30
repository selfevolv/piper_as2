import {useRtc} from '../../communication/webrtc/rtc'

export async function speakEnrollment(stage) {
  const rtc = useRtc()
  if (!rtc.connected || !rtc.tab) throw Error('请先在当前页面连接 AS2，再使用语音引导')
  let response, result
  try {
    response = await fetch('/live/enrollment-voice/' + encodeURIComponent(stage), {
      method: 'POST',
      headers: {'X-AS2-Tab':rtc.tab, 'X-AS2-Time':String(Date.now())},
    })
    result = await response.json()
  } catch {
    throw Error('未收到语音提示回执，请检查工作台连接')
  }
  if (!response.ok || !result.queued) throw Error(result.error || '未确认语音提示已入队')
}
