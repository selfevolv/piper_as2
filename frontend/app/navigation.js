import '../shared/ui/ui.css'
import {createApp} from 'vue'
import Navigation from '../simulation/session/Navigation.vue'
import '../simulation/session/navigation.css'

createApp(Navigation,{standalone:true}).mount('main')
