import { createApp } from 'vue';
import App from './App.vue';
// 글꼴: Pretendard Variable (OFL, 저장소에 동봉). 필요한 글자 묶음만 내려받는다
import './assets/fonts/pretendard/pretendardvariable-dynamic-subset.css';
import '../../web/public/styles.css';
import '../../web/public/network.css';
import '../../web/public/journeys.css';
import '../../web/public/mobile.css';
import './styles/brand.css';
// 읽기 쉬움(글자 크기·대비)·누르기 쉬움·넓은 노선도: brand.css 뒤에 덮어쓴다
import './styles/readability.css';
// 역 안내판 디자인 (12/22): 모든 화면의 색·글꼴·판·아이콘 모양. 맨 마지막에 불러와 앞의 모양을 덮는다
import './styles/signage.css';

createApp(App).mount('#app');
