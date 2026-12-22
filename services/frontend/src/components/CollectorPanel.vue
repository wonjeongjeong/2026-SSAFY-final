<script setup>
const props = defineProps({ data: Object, status: String, error: String, network: Object });
const sessions = () => props.data?.sessions || [];
const count = (index, name) => sessions()[index]?.lines.filter((line) => line.line === name).reduce((sum, line) => sum + line.received_rows, 0) || 0;
const time = (value) => value ? new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(new Date(value)) : '—';
const age = (entry) => entry ? Date.now() - new Date(entry.collected_at).getTime() : Infinity;
const expressCount = (entry) => (entry?.trains || []).filter((train) => ['1', '7'].includes(train.express_code)).length;
const trainType = (train) => ({ '0': '일반', '1': '급행', '7': '특급' })[train.express_code] || '유형 미확인';
</script>

<template>
  <details class="collector-card">
    <summary class="collector-heading"><div><p class="eyebrow">운행 데이터</p><h2 id="collector-title">최근 수집 내역</h2></div><span id="collector-status">{{ status }}</span></summary>
    <p class="collector-note">수집기가 평일 출퇴근 시간(06:30–09:30, 17:30–20:30)에 15초마다 받은 열차 위치입니다. 경로 계산의 실시간 지연은 이 위치에서 나옵니다.</p>
    <p v-if="error" class="collector-note">{{ error }}</p>
    <div v-if="data?.available" id="collector-lines"><div class="collection-table"><table><thead><tr><th>노선</th><th>어제 퇴근<br><small>17:30–20:30</small></th><th>오늘 출근<br><small>06:30–09:30</small></th><th>최근 수집 / 열차</th></tr></thead>
      <tbody><tr v-for="line in network?.lines || []" :key="line.id"><th><span :style="{ color: line.color }">●</span> {{ line.name }}</th><td>{{ count(0, line.name).toLocaleString() }}</td><td>{{ count(1, line.name).toLocaleString() }}</td>
        <td><details><summary>{{ time(data.lines.find((item) => item.line === line.name)?.collected_at) }} · {{ data.lines.find((item) => item.line === line.name)?.trains.length || 0 }}건<template v-if="age(data.lines.find((item) => item.line === line.name)) > 120000"> · 과거 관측</template><template v-if="expressCount(data.lines.find((item) => item.line === line.name))"> · 급행/특급 {{ expressCount(data.lines.find((item) => item.line === line.name)) }}</template></summary>
          <div class="train-list"><span v-for="(train, index) in data.lines.find((item) => item.line === line.name)?.trains || []" :key="`${train.train_no}-${index}`"><b>{{ train.train_no }} {{ trainType(train) }}</b> {{ train.station_name }} · {{ train.destination }} 방면<br><small>API 관측 {{ train.observed_at || '시각 없음' }}</small></span><span v-if="!data.lines.find((item) => item.line === line.name)?.trains.length">최근 수집 응답 없음</span></div>
        </details></td>
      </tr></tbody>
    </table></div></div>
    <p v-else id="collector-lines" class="collector-note">{{ error || '수집 내역을 가져오는 중입니다.' }}</p>
    <p id="collection-dates" class="collector-note" v-if="data?.sessions?.length">{{ data.sessions[0]?.date || '' }} 퇴근 / {{ data.sessions[1]?.date || '' }} 출근 · 숫자는 API 수신 위치 관측 건수이며 같은 열차의 반복 관측을 포함합니다.</p>
  </details>
</template>
