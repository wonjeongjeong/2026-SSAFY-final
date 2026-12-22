<script setup>
// 말로 묻는 비서: 화면 오른쪽 아래 떠 있는 버튼 → 대화 창. 계산은 서버(/api/assistant)가 경로 검색과 같은 방식으로 하고 AI는 설명만 한다
// 서버에 AI 키가 없으면(enabled=false) 버튼을 아예 보이지 않는다
import AppIcon from './AppIcon.vue';
import { nextTick, onMounted, onUnmounted, ref } from 'vue';

const props = defineProps({ network: { type: Object, default: null } });
const emit = defineEmits(['apply-plan']);
// 경로 카드의 노선 동그라미: 노선도와 같은 색. 숫자 노선은 숫자, 나머지는 노선 이름
function lineStyle(id) {
  const line = props.network?.lines?.find((row) => row.id === id);
  return line ? { background: line.color, color: line.text_color || '#fff' } : null;
}
function lineLabel(leg) { return /^\d+$/.test(leg.line_id) ? leg.line_id : leg.line.replace(/선$/, ''); }
function dayLabel(date) {
  if (!date) return '';
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(new Date());
  if (date === today) return '오늘';
  const [, month, day] = date.split('-').map(Number);
  return `${month}월 ${day}일`;
}
const EXAMPLES = ['내일 아침 9시까지 역삼 가려면 새절에서 언제 나가야 해?', '지금 서울역에서 출발하면 강남에 몇 시에 도착해?', '녹번역 다음 열차 언제 와?'];
const MAX_TEXT = 300;

const enabled = ref(false);
const dialog = ref(null);
const input = ref(null);
const log = ref(null);
const messages = ref([]);   // { role: 'user' | 'assistant', content, plan? }
const text = ref('');
const busy = ref(false);
const error = ref('');
let controller = null;

// 휴대폰·좁은 창: 떠 있는 버튼이 '경로 검색' 버튼을 가리면 그 위로 비켜 올라간다
const fab = ref(null);
const lift = ref(0);
let frame = 0;
function placeFab() {
  frame = 0;
  const search = document.getElementById('search-button');
  if (!fab.value || !search || window.innerWidth > 1100) { lift.value = 0; return; }
  const button = search.getBoundingClientRect(), gap = 12, height = fab.value.offsetHeight;
  const restTop = window.innerHeight - 16 - height;   // 비키지 않았을 때 버튼 위쪽
  const overlaps = button.bottom > restTop - gap && button.top < window.innerHeight;
  lift.value = overlaps ? Math.max(0, window.innerHeight - button.top + gap - 16) : 0;
}
function schedulePlace() { if (!frame) frame = requestAnimationFrame(placeFab); }
onMounted(() => { window.addEventListener('scroll', schedulePlace, { passive: true }); window.addEventListener('resize', schedulePlace); });
onUnmounted(() => { window.removeEventListener('scroll', schedulePlace); window.removeEventListener('resize', schedulePlace); cancelAnimationFrame(frame); });

onMounted(async () => {
  try {
    const response = await fetch('/api/assistant', { cache: 'no-store' });
    enabled.value = response.ok && (await response.json()).enabled === true;
  } catch { enabled.value = false; }
  await nextTick(); placeFab();
});

function open() { dialog.value?.showModal(); nextTick(() => input.value?.focus()); }
function close() { dialog.value?.close(); }
function reset() { controller?.abort(); messages.value = []; error.value = ''; busy.value = false; text.value = ''; input.value?.focus(); }
// 새 답이 오면 답의 첫 줄이 보이게(긴 경로 카드의 아래로 지나치지 않게), 질문·대기 중에는 맨 아래로
async function scrollDown(toAnswer = false) {
  await nextTick();
  const box = log.value;
  if (!box) return;
  const last = box.querySelector('.assistant-message:last-child');
  const top = toAnswer && last ? last.offsetTop - 8 : box.scrollHeight;   // .assistant-log이 position: relative
  box.scrollTo({ top, behavior: 'smooth' });
}

async function ask(question = text.value) {
  const content = question.trim();
  if (!content || busy.value) return;
  if (content.length > MAX_TEXT) { error.value = `질문은 ${MAX_TEXT}자 안으로 적어 주세요.`; return; }
  error.value = '';
  text.value = '';
  messages.value.push({ role: 'user', content });
  busy.value = true;
  scrollDown();
  controller = new AbortController();
  const mine = controller;
  let answered = false;
  try {
    const history = messages.value.slice(-8).map(({ role, content: body }) => ({ role, content: body }));
    const response = await fetch('/api/assistant', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ messages: history }), signal: mine.signal });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || '답을 받지 못했어요. 잠시 뒤 다시 물어봐 주세요.');
    messages.value.push({ role: 'assistant', content: data.reply, plan: data.plan || null });
    answered = true;
  } catch (failure) {
    if (failure.name === 'AbortError') return;
    // 실패한 질문은 대화에서 빼고 입력칸에 되돌려 다시 보낼 수 있게 한다
    messages.value.pop();
    text.value = content;
    error.value = failure.message === 'Failed to fetch' ? '인터넷 연결을 확인해 주세요.' : failure.message;
  } finally {
    if (controller === mine) { busy.value = false; controller = null; scrollDown(answered); nextTick(() => input.value?.focus({ preventScroll: true })); }
  }
}
function onKeydown(event) {
  // Enter = 보내기, Shift+Enter = 줄바꿈 (한글 조합 중 Enter는 무시)
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); ask(); }
}
function applyPlan(plan) { emit('apply-plan', plan); close(); }
</script>

<template>
  <button v-if="enabled" ref="fab" type="button" class="assistant-fab" :style="lift ? { transform: `translateY(-${lift}px)` } : null" @click="open">
    <span class="assistant-fab-icon" aria-hidden="true"><AppIcon name="chat" :size="22" /></span>
    <span class="assistant-fab-text"><b>여유 AI에게 물어보기</b><small>“9시까지 강남, 언제 나가?”</small></span>
  </button>
  <dialog v-if="enabled" ref="dialog" class="assistant-dialog" aria-labelledby="assistant-title">
    <button type="button" class="dialog-close" aria-label="여유 AI 닫기" @click="close"><AppIcon name="close" :size="22" /></button>
    <h2 id="assistant-title">여유 AI에게 물어보기</h2>
    <p class="assistant-lead">출발역·도착역·시각을 말하듯 적어 주세요. 시각은 경로 검색과 같은 계산으로 구하고, AI는 결과를 설명만 합니다.</p>
    <div ref="log" class="assistant-log" aria-live="polite">
      <div v-if="!messages.length" class="assistant-examples">
        <span>이렇게 물어보세요</span>
        <button v-for="example in EXAMPLES" :key="example" type="button" @click="ask(example)">{{ example }}</button>
      </div>
      <div v-for="(message, index) in messages" :key="index" class="assistant-message" :class="[message.role, { 'has-route': message.plan?.route }]">
        <p>{{ message.content }}</p>
        <section v-if="message.plan?.route" class="assistant-route" :aria-label="`${message.plan.route.leave_at} 출발 경로`">
          <div class="assistant-route-head">
            <div><small>{{ dayLabel(message.plan.route.date) }} 출발</small><strong>{{ message.plan.route.leave_at }}</strong></div>
            <AppIcon name="arrow" :size="22" />
            <div><small>도착</small><strong>{{ message.plan.route.arrive_at }}</strong></div>
            <span class="assistant-route-meta">{{ message.plan.route.minutes }}분<br>환승 {{ message.plan.route.transfers }}회</span>
          </div>
          <ol class="assistant-steps">
            <li v-for="(leg, legIndex) in message.plan.route.legs" :key="legIndex">
              <span class="assistant-line" :style="lineStyle(leg.line_id)">{{ lineLabel(leg) }}</span>
              <span class="assistant-step-text"><span><b>{{ leg.from }}</b> {{ leg.board }} <AppIcon name="arrow" :size="13" /> <b>{{ leg.to }}</b> {{ leg.arrive }}</span><small>{{ leg.line }} · {{ leg.direction }}{{ leg.express ? ' · 급행' : '' }}</small></span>
            </li>
          </ol>
          <p v-if="!message.plan.live_used" class="assistant-route-note">실시간 지연 정보 없이 시간표 기준으로 계산했어요.</p>
          <button type="button" class="assistant-apply" @click="applyPlan(message.plan)">결과 화면에서 자세히 보기 <AppIcon name="arrow" :size="16" /></button>
        </section>
        <button v-else-if="message.plan" type="button" class="assistant-apply" @click="applyPlan(message.plan)">결과 화면에서 경로 보기 <AppIcon name="arrow" :size="16" /></button>
      </div>
      <div v-if="busy" class="assistant-message assistant is-pending"><p><i class="button-spinner" aria-hidden="true"></i>시간표를 확인하는 중…</p></div>
    </div>
    <p v-if="error" class="assistant-error" role="alert">{{ error }}</p>
    <form class="assistant-form" @submit.prevent="ask()">
      <label class="visually-hidden" for="assistant-input">질문</label>
      <textarea id="assistant-input" ref="input" v-model="text" rows="2" :maxlength="MAX_TEXT" placeholder="예: 내일 9시까지 역삼, 새절에서 언제 나가?" @keydown="onKeydown"></textarea>
      <button type="submit" class="assistant-send" :disabled="busy || !text.trim()" aria-label="보내기"><AppIcon name="send" :size="20" /></button>
    </form>
    <div class="assistant-foot">
      <small>답은 참고용이에요. 정확한 시각은 결과 화면에서 확인하세요.</small>
      <button v-if="messages.length" type="button" class="text-button" @click="reset">새로 묻기</button>
    </div>
  </dialog>
</template>
