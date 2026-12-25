import {resolve} from 'node:path'
import {viteSingleFile} from 'vite-plugin-singlefile'
import {defineConfig} from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'

const port = Number(process.env.AS2_DASHBOARD_PORT || 8765)
if (!Number.isInteger(port) || port < 1 || port > 65535) throw Error('Invalid AS2_DASHBOARD_PORT')
const target = 'http://127.0.0.1:' + port
const frontend = resolve(import.meta.dirname, '..')
const entries = resolve(frontend, 'entries')
const page = name => resolve(entries, name)

export default defineConfig(({mode}) => ({
  root: entries,
  cacheDir: resolve(frontend, '../.cache/vite'),
  resolve: {alias: {'/app': resolve(frontend, 'app')}},
  plugins: [vue(), tailwindcss(), mode === 'viewer' && viteSingleFile()],
  server: {
    host: '127.0.0.1',
    strictPort: true,
    fs: {allow: [frontend, resolve(frontend, '../dependencies/node/node_modules'), resolve(frontend, '../workstation/control/teleop/motion.json')]},
    proxy: {
      '^/(api/|diagnostics/|live/|rtc$|check$|disconnect$|snapshot$|status$|cloud$|pointcloud/viewer|as2/|sensors/[^?])': {
        target, changeOrigin: true, ws: true,
        configure(proxy) {
          // Preserve loopback origin checks for requests from other sites.
          function local(proxyReq, req) {
            if (req.headers.origin === 'http://127.0.0.1:5173') proxyReq.setHeader('Origin', target)
          }
          proxy.on('proxyReq', local)
          proxy.on('proxyReqWs', local)
        },
      },
    },
  },
  // Exports must open via file:// without the dashboard or its assets.
  build: mode === 'viewer' ? {
    outDir: resolve(frontend, 'dist/export'),
    emptyOutDir: false,
    rolldownOptions: {input: page('viewer.html')},
  } : {
    outDir: resolve(frontend, 'dist'),
    emptyOutDir: true,
    assetsInlineLimit: 0,
    rolldownOptions: {input: ['index.html', 'navigation.html', 'viewer.html'].map(page)},
  },
}))
