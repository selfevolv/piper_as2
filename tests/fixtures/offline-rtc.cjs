// Browser-only AS2 transport. It opens no network sockets.
module.exports = function offlineRtc() {
  const trace = window.trace = {opened:0, closed:0, videos:[], actions:[], moves:[], activities:[], armed:false}
  window.RTCPeerConnection = class {
    iceGatheringState = 'complete'
    createDataChannel(name,options) {
      const ch={
        readyState:'open', bufferedAmount:0,
        send(text) {
          const frame = JSON.parse(text)
          if (name==='as2-drive-v2') {
            trace.receipt=frame.brake
            trace.time=frame.time
          }
          if (name==='as2-drive-v2' && trace.axes && frame.armed) {
            trace.layout=frame.layout
            this.onmessage({data:JSON.stringify({active:true,videoReady:trace.videoReady!==false,axes:trace.axes,buttons:trace.buttons||0,echo:frame.time,layout:trace.overrideLayout||frame.layout})})
            trace.samples++
          }
          if (frame.type === 'vid') trace.videos.push(frame.data)
          if (frame.type === 'heartbeat') this.onmessage({data:text})
        },
      }
      if (name==='as2-stop') {
        trace.vrPeer=this
        trace.reliable=options.maxRetransmits==null && options.maxPacketLifeTime==null
        trace.brake=(id,echo=trace.time)=>ch.onmessage({data:JSON.stringify({id,echo,layout:trace.layout})})
      }
      return ch
    }
    addTransceiver(kind, options) {
      if (options?.direction==='sendonly') this.previewPeer=true
      return {sender:{replaceTrack:async()=>{}}}
    }
    setRemoteDescription(answer) { this.remoteDescription=answer }
    createOffer() { return {sdp:'offline'} }
    setLocalDescription(offer) { this.localDescription = offer }
    getStats() { return new Map() }
    close() { if (!this.previewPeer) trace.closed++ }
  }
  window.WebSocket = class {
    static OPEN = 1
    constructor(url) {
      this.path = new URL(url).pathname
      this.readyState = 0
      queueMicrotask(() => {
        if (this.readyState !== 0) return
        this.readyState = 1
        this.onopen?.()
      })
    }
    send(body) {
      if (this.path === '/api/capture/cloud' || this.path === '/api/vr/cloud') {
        if (body !== 'next') throw Error('Unexpected cloud request')
        return
      }
      if (JSON.parse(body).sdp !== 'offline') return
      trace.opened++
      this.onmessage({data:JSON.stringify({connected:true, ip:'192.0.2.1'})})
    }
    close() { this.readyState = 3 }
  }
  trace.epoch = 0
}
