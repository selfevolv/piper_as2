const cameraStatus = document.querySelector('#camera-status')
const cameraFrame = document.querySelector('#camera-frame')
const cameraMessage = document.querySelector('#camera-message')
const cameraInfo = document.querySelector('#camera-info')
const stage = document.querySelector('.camera-preview')
const fullscreen = document.querySelector('#fullscreen')
fullscreen.hidden = !document.fullscreenEnabled
fullscreen.addEventListener('click', async () => {
  try {
    await stage.requestFullscreen()
  } catch {
    cameraInfo.textContent = '浏览器未允许全屏'
  }
})
const canvas = cameraFrame.getContext('2d')
const FRAME_INTERVAL = 220
const RETRY_INTERVAL = 800
const REQUEST_TIMEOUT = 4000
let request = null
let timer
let leaving = false
let hasReceivedFrame = false

function showStatus(text, state) {
  if (cameraStatus.textContent !== text) cameraStatus.textContent = text
  cameraStatus.dataset.state = state
}

async function pollCamera() {
  const current = new AbortController()
  request = current
  const started = performance.now()
  const timeout = setTimeout(() => current.abort(), REQUEST_TIMEOUT)
  let delay = RETRY_INTERVAL
  try {
    const response = await fetch('/api/camera/frame', { cache: 'no-store', signal: current.signal })
    if (!response.ok || response.headers.get('Content-Type') !== 'image/jpeg') throw new Error('JPEG unavailable')
    const frame = await createImageBitmap(await response.blob())
    try {
      if (request !== current) return
      if (current.signal.aborted) throw new Error('Frame timed out')
      if (cameraFrame.width !== frame.width || cameraFrame.height !== frame.height) {
        cameraFrame.width = frame.width
        cameraFrame.height = frame.height
      }
      canvas.drawImage(frame, 0, 0)
      cameraMessage.hidden = true
      cameraInfo.textContent = frame.width + ' × ' + frame.height + '  ·  最近接收 ' + new Date().toLocaleTimeString('zh-CN')
      cameraFrame.hidden = false
      hasReceivedFrame = true
      showStatus('实时画面', 'online')
      delay = Math.max(0, FRAME_INTERVAL - (performance.now() - started))
    } finally {
      frame.close()
    }
  } catch {
    if (request === current) {
      cameraFrame.hidden = true
      cameraMessage.hidden = false
      cameraMessage.textContent = '请检查机载相机服务和 8767 端口转发'
      cameraInfo.textContent = '正在自动重连'
      showStatus(hasReceivedFrame ? '相机连接中断' : '相机暂不可用', 'offline')
    }
  } finally {
    clearTimeout(timeout)
    if (request === current) {
      request = null
      timer = setTimeout(pollCamera, delay)
    }
  }
}

function syncCamera() {
  clearTimeout(timer)
  request?.abort()
  request = null
  if (document.body.classList.contains('preview')) {
    showStatus('离线演示', '')
    cameraMessage.textContent = '演示模式未接入相机'
    cameraInfo.textContent = '真机模式显示分辨率和接收时间'
    fullscreen.hidden = true
    return
  }
  if (!leaving && !document.hidden) {
    cameraMessage.hidden = false
    cameraFrame.hidden = true
    showStatus('正在连接', '')
    pollCamera()
  }
}

document.addEventListener('visibilitychange', syncCamera)
window.addEventListener('pagehide', () => {
  leaving = true
  syncCamera()
})
window.addEventListener('pageshow', () => {
  if (leaving) {
    leaving = false
    syncCamera()
  }
})
syncCamera()
