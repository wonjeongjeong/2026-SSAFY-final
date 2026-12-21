// 웹 시간표는 평일만 있다 (scripts/sync_web_timetable.py). 주말 날짜는 검색하지 않고 안내한다.
// 운행일 기준: 새벽 6시 전은 전날 운행 (서버 planner·station_timetable과 같게). 공휴일은 서버가 막는다.
export const WEEKEND_MESSAGE = '주말·공휴일은 아직 추천하지 않아요. 평일 날짜를 골라 주세요.';

export function isWeekendService(ms) {
  const shifted = new Date(ms + 9 * 3_600_000);   // 한국 시간
  const day = new Date(shifted.getTime() - (shifted.getUTCHours() < 6 ? 86_400_000 : 0)).getUTCDay();
  return day === 0 || day === 6;
}

// 입력칸 값(한국 시간, 'YYYY-MM-DDTHH:MM')으로 계산할 운행 시각. 출발 기준의 지난 시각은 서버가 '지금'으로 본다.
export function serviceTime(value, depart, now = Date.now()) {
  const ms = Date.parse(`${value}:00+09:00`);
  return depart && Number.isFinite(ms) ? Math.max(ms, now) : ms;
}
