const hostOrigin = new URL(document.referrer || location.href).origin
if (parent !== window) {
  parent.postMessage({
    type: 'as2-ready',
    preview: document.body.classList.contains('preview')
  }, hostOrigin)
}
