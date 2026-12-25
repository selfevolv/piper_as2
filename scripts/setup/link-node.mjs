// Node resolves imports from the source and test directories, not npm's working directory.
import {existsSync, realpathSync, symlinkSync} from 'node:fs'
import {resolve} from 'node:path'

const root = resolve(import.meta.dirname, '../..')
const modules = resolve(root, 'dependencies/node/node_modules')
const link = resolve(root, 'node_modules')
if (!existsSync(link)) {
  symlinkSync(modules, link, 'junction')
} else if (realpathSync(link) !== realpathSync(modules)) {
  throw Error('Existing root node_modules is not managed by dependencies/node. Move it aside and rerun setup.')
}
