import { createApp } from 'vue';
import App from './App.vue';
import '../../web/public/styles.css';
import '../../web/public/network.css';
import '../../web/public/journeys.css';
import '../../web/public/mobile.css';
import './styles/brand.css';
// 읽기 쉬움(글자 크기·대비)·누르기 쉬움·넓은 노선도: brand.css 뒤에 덮어쓴다
import './styles/readability.css';

createApp(App).mount('#app');
