import {computed, shallowRef, watch} from 'vue'

export function useLivePose(enabled) {
  const device = shallowRef()
  watch(enabled, (active, _, cleanup) => {
    if (!active) {
      device.value = null
      return
    }
    const lifetime = new AbortController()
    let timer
    cleanup(() => {
      lifetime.abort()
      clearTimeout(timer)
    })
    async function poll() {
      const signal = AbortSignal.any([lifetime.signal, AbortSignal.timeout(1800)])
      let data = null
      try {
        const response = await fetch('/api/overview/live', {cache:'no-store', signal})
        if (response.ok) data = await response.json()
      } catch {}
      if (lifetime.signal.aborted) return
      device.value = data
      timer = setTimeout(poll, data?.connected ? 500 : 2000)
    }
    poll()
  }, {immediate:true})

  function vector(field, length) {
    const data = device.value
    const values = data?.connected && data[field]
    return Array.isArray(values) && values.length === length && values.every(Number.isFinite) ? values : null
  }
  const angles = computed(() => vector('rpy_deg', 3))
  const joints = computed(() => {
    const values = vector('joints_rad', 12)
    return values?.some(Boolean) ? values : null
  })
  return {device, angles, joints}
}
