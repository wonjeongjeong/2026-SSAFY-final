"""노선별 지연 계산 점검: 매칭률, 지연 분포, 안 맞는 이유.

시간표를 새로 넣었거나 매칭 규칙을 바꾼 뒤, 노선마다 결과가 말이 되는지 본다.
  - 매칭률이 낮으면: 역 이름이나 열차번호 표기가 실시간 API와 다르다 → [3]에서 어떤 이름·번호인지 본다
  - 지연 중앙값이 몇 분씩 한쪽으로 쏠리면: 시간표가 현재 운행과 다를 수 있다(개정 전 시간표)

실행 (서버, 프로젝트 폴더에서):
  /usr/bin/python3 scripts/check_lines.py                 # 최근 5일
  /usr/bin/python3 scripts/check_lines.py 2026-12-09 2026-12-15
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from subway_collect.db import connect  # noqa: E402

USED = ('event_observation', 'bounded_observation')


def main():
    db = connect(ROOT)
    if len(sys.argv) >= 3:
        start, end = sys.argv[1], sys.argv[2]
    else:
        days = [r[0] for r in db.execute('SELECT DISTINCT date_kst FROM delays ORDER BY 1 DESC LIMIT 5')]
        start, end = (days[-1], days[0]) if days else ('2000-01-01', '2000-01-01')
    print(f'== 노선별 지연 점검 {start} ~ {end} ==')

    print('\n[1] 매칭률과 지연 분포 (분). 대상 = 지연 계산에 쓰는 도착(출발역·처음 본 도착 제외)')
    print(f'  {"노선":10} {"대상":>7} {"매칭":>7} {"매칭률":>6}   {"P10":>5} {"중앙값":>5} {"P90":>5}   방법')
    rows = db.execute(
        "SELECT d.line, count(*) AS total, "
        "count(*) FILTER (WHERE match_status='matched_observation_interval') AS matched, "
        "percentile_cont(0.1) WITHIN GROUP (ORDER BY delay_seconds) FILTER (WHERE match_status='matched_observation_interval') AS p10, "
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY delay_seconds) FILTER (WHERE match_status='matched_observation_interval') AS p50, "
        "percentile_cont(0.9) WITHIN GROUP (ORDER BY delay_seconds) FILTER (WHERE match_status='matched_observation_interval') AS p90, "
        "string_agg(DISTINCT match_method, ',') AS methods "
        "FROM delays d JOIN arrivals a ON a.event_id=d.arrival_id "
        "WHERE d.date_kst BETWEEN ? AND ? AND a.quality IN ('event_observation','bounded_observation') "
        "AND match_status <> 'origin_station' GROUP BY d.line ORDER BY d.line", (start, end)).fetchall()
    minute = lambda v: f'{v / 60:5.1f}' if v is not None else '    -'
    for r in rows:
        rate = 100 * r['matched'] / r['total'] if r['total'] else 0
        flag = '  ⚠️ 매칭률 낮음' if rate < 70 else ''
        flag += '  ⚠️ 지연이 한쪽으로 쏠림' if r['p50'] is not None and abs(r['p50']) > 180 else ''
        print(f"  {r['line']:10} {r['total']:>7,} {r['matched']:>7,} {rate:5.0f}%   "
              f"{minute(r['p10'])} {minute(r['p50'])} {minute(r['p90'])}   {r['methods'] or '-'}{flag}")

    print('\n[2] 매칭 안 된 이유 (노선별 상위)')
    for r in db.execute(
            "SELECT d.line, match_status, count(*) AS n FROM delays d JOIN arrivals a ON a.event_id=d.arrival_id "
            "WHERE d.date_kst BETWEEN ? AND ? AND a.quality IN ('event_observation','bounded_observation') "
            "AND match_status NOT IN ('matched_observation_interval','origin_station') "
            "GROUP BY 1,2 ORDER BY 1, 3 DESC", (start, end)):
        print(f"  {r['line']:10} {r['match_status']:26} {r['n']:>7,}")

    print('\n[3] 시간표에 없는 실시간 역 이름 (unmatched_timetable, 노선별 상위 5개)')
    print('    → 시간표 쪽 이름과 다르면 config.py STATION_ALIASES 또는 korail.py STATION_NAMES에 대응을 추가')
    for r in db.execute(
            "SELECT line, station_name, n FROM (SELECT d.line, d.station_name, count(*) AS n, "
            " row_number() OVER (PARTITION BY d.line ORDER BY count(*) DESC) AS k "
            " FROM delays d WHERE d.date_kst BETWEEN ? AND ? AND match_status='unmatched_timetable' "
            " GROUP BY 1,2) x WHERE k<=5 ORDER BY line, n DESC", (start, end)):
        known = db.execute("SELECT 1 FROM static_timetable WHERE line=? AND station_name=? "
                           "UNION ALL SELECT 1 FROM timetable WHERE line=? AND station_name=? LIMIT 1",
                           (r['line'], r['station_name'], r['line'], r['station_name'])).fetchone()
        note = '(역 이름은 시간표에 있음 → 열차번호·종착역 문제)' if known else '(시간표에 이 역 이름 없음)'
        print(f"  {r['line']:10} {r['station_name']:16} {r['n']:>6,}  {note}")

    print('\n[4] 실시간 열차번호·종착역 예시 vs 시간표 번호 예시 (매칭 안 된 노선만)')
    weak = [r['line'] for r in rows if r['total'] and r['matched'] / r['total'] < 0.7]
    for line in weak:
        live = db.execute(
            "SELECT DISTINCT a.train_no, a.destination FROM delays d JOIN arrivals a ON a.event_id=d.arrival_id "
            "WHERE d.line=? AND d.date_kst BETWEEN ? AND ? AND match_status='unmatched_timetable' LIMIT 5",
            (line, start, end)).fetchall()
        table = db.execute("SELECT DISTINCT train_no, payload_json->>'trainNoRaw', payload_json->>'arvlStnNm' "
                           "FROM static_timetable WHERE line=? LIMIT 5", (line,)).fetchall()
        print(f'  {line}: 실시간 {[tuple(r) for r in live]}')
        print(f'  {" " * len(line)}  시간표 {[tuple(r) for r in table]}')


if __name__ == '__main__':
    main()
