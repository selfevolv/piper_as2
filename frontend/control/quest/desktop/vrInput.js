// The headset normalizes both layouts. Brakes use a separate reliable channel.
const postures = {1:'stand-up', 4:'stand-down', 8:'recovery-stand', 16:'balance-stand'}

export function vrInput({ready, move, action, change}) {
  let held = false, neutral = false, lastButtons = 0, timer
  function reset() {
    clearTimeout(timer)
    if (held) move([])
    held = false
    neutral = false
    change('输入暂停')
  }
  function sample(data) {
    const {axes,buttons,active} = data || {}
    if (!Array.isArray(axes) || axes.length!==2 ||
        !axes.every(v=>Number.isFinite(v) && Math.abs(v)<=1) ||
        !Number.isInteger(buttons) || buttons<0 || buttons>31) return reset()
    const down = buttons & ~lastButtons
    lastButtons = buttons
    if ((buttons & 2) || active!==true || data.videoReady!==true || !ready()) return reset()
    clearTimeout(timer)
    timer = setTimeout(reset,300)
    const [y,x] = axes
    if (!neutral) {
      neutral = !buttons && Math.abs(y)<.2 && Math.abs(x)<.2
      change(neutral?'控制中':'请松键并回中')
      return
    }
    if (buttons) {
      const command = buttons===down && postures[buttons]
      const resting = !held && Math.abs(y)<.2 && Math.abs(x)<.2
      reset()
      if (command && resting) action(command)
      return
    }
    const next = []
    if (Math.abs(y)>=.42) next.push(y<0?'forward':'back')
    if (Math.abs(x)>=.42) next.push(x<0?'turn-left':'turn-right')
    // A complete sample replaces both axes together. Never steer mid-release.
    if ((held || next.length) && !move(next,held)) return reset()
    held = next.length>0
    change('控制中')
  }
  return {sample,reset}
}
