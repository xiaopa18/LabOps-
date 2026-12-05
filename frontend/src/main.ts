import { createApp } from 'vue';
import { createPinia } from 'pinia';
import 'tdesign-vue-next/es/style/index.css';
import './styles/main.css';
import App from './App.vue';

const app = createApp(App);
app.use(createPinia());
app.mount('#app');
