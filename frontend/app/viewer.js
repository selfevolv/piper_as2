import '../shared/ui/ui.css'
import {createApp} from 'vue'
import Viewer from '../mapping/viewer/Viewer.vue'

const embedded = JSON.parse(document.getElementById('map-data').textContent)
createApp(Viewer, {embedded}).mount(document.body)
