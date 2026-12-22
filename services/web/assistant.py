"""말로 묻는 경로 비서 (AI 에이전트).

사용자의 문장을 OpenAI 호환 API(SSAFY GMS 등)에 보내고, AI가 '도구'로 이 서비스의 계산 기능을 부르게 한다.
- 역 찾기(find_station), 경로 추천(plan_route = 화면의 경로 검색과 같은 계산), 역 시간표(station_departures)
- 시각·분 같은 숫자는 도구 결과에서만 가져오고, AI는 고르고 설명만 한다 (지어내지 않게 시스템 지시로 막음)
- 마지막으로 계산한 경로 조건(plan)을 화면에 돌려줘 '결과 화면에서 보기'로 그대로 검색할 수 있게 한다

설정 (서버 config/django.env, git 제외):
  AI_API_KEY   발급받은 키 (없으면 비서 기능이 꺼지고 화면에 버튼도 안 보인다)
  AI_BASE_URL  API 주소. 두 방식 중 주소로 자동 선택 (AI_PROVIDER=gemini|openai로 직접 정할 수도 있다)
               - Gemini 방식 (SSAFY GMS의 Gemini): https://gms.ssafy.io/gmsapi/generativelanguage.googleapis.com/v1beta
               - OpenAI 방식: '.../v1'까지 (뒤에 /chat/completions를 붙인다)
  AI_MODEL     모델 이름, 예: gemini-3.5-flash (기본 gpt-4o-mini)
외부 라이브러리는 쓰지 않는다 (urllib).
"""
from __future__ import annotations

from datetime import datetime
import json
import os
import re
import time
import urllib.error
import urllib.request

from timetable_data import KST, LINES, STATIONS

MAX_ROUNDS = 4             # AI ↔ 도구 주고받기 최대 횟수 (보통 2~3번이면 끝난다)
CALL_TIMEOUT = 20          # AI 한 번 부를 때 기다리는 최대 초
TOTAL_BUDGET = 40          # 요청 하나 전체 최대 초 (gunicorn timeout 60초 안, 일꾼 2개를 오래 잡지 않게)
MAX_MESSAGES = 8           # 화면에서 보내는 대화 기록 (최근 것만)
MAX_TEXT = 300             # 메시지 하나 최대 글자 수
WEEKDAYS = '월화수목금토일'


class AssistantError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류."""


def config():
    return {'key': os.environ.get('AI_API_KEY', '').strip(),
            'base_url': os.environ.get('AI_BASE_URL', '').strip().rstrip('/'),
            'model': os.environ.get('AI_MODEL', '').strip() or 'gpt-4o-mini',
            'provider': os.environ.get('AI_PROVIDER', '').strip().lower()}


def provider(settings=None):
    settings = settings or config()
    if settings['provider'] in ('gemini', 'openai'):
        return settings['provider']
    return 'gemini' if 'generativelanguage' in settings['base_url'] else 'openai'


def enabled():
    settings = config()
    return bool(settings['key'] and settings['base_url'])


# ── 도구 ──────────────────────────────────────────────

def line_names(station):
    return [LINES[line]['name'] for line in station['lines'] if line in LINES]


def station_candidates(query, limit=5):
    """이름으로 역 찾기: 정확히 같은 이름 → 별칭 → 일부 포함 순. '역삼역'처럼 끝의 '역'은 떼고도 찾는다."""
    text = re.sub(r'\s+', '', str(query or ''))
    if not text:
        return []
    names = [text] + ([text[:-1]] if text.endswith('역') and len(text) > 1 else [])
    stations = list(STATIONS.values())
    exact = [s for s in stations if s['name'] in names]
    alias = [s for s in stations if s not in exact and any(a.replace(' ', '') in names for a in s.get('aliases', []))]
    partial = [s for s in stations if s not in exact and s not in alias and any(n in s['name'] for n in names)]
    found = (exact + alias + partial)[:limit]
    return [{'id': s['id'], 'name': s['name'], 'lines': line_names(s)} for s in found]


def hhmm(value):
    return value[11:16] if isinstance(value, str) and len(value) >= 16 else None


def minutes_between(start, end):
    # 보여 주는 시각(HH:MM, 초 버림)끼리 뺀다: 08:21:30 → 08:52:00은 31분 (화면·답의 시각과 맞게)
    try:
        minute = lambda value: datetime.fromisoformat(value).replace(second=0, microsecond=0)
        return round((minute(end) - minute(start)).total_seconds() / 60)
    except (TypeError, ValueError):
        return None


def station_name(station_id):
    return STATIONS.get(station_id, {}).get('name', station_id)


def route_summary(route):
    legs = [{'line_id': leg['line_id'], 'line': LINES.get(leg['line_id'], {}).get('name', leg['line_id']),
             'from': station_name(leg['origin']), 'to': station_name(leg['destination']),
             'board': hhmm(leg.get('board_at')), 'arrive': hhmm(leg.get('arrive_at')),
             'direction': leg.get('direction_label'), 'express': bool(leg.get('express'))}
            for leg in route.get('legs', [])]
    return {'leave_at': hhmm(route.get('leave_at')), 'arrive_at': hhmm(route.get('arrive_at')),
            'date': (route.get('leave_at') or '')[:10],
            'minutes': minutes_between(route.get('leave_at'), route.get('arrive_at')),
            'transfers': route.get('transfers'), 'spare_minutes_before_target': route.get('slack_minutes'),
            'legs': legs}


MAIN_OPTION = {'arrive': '가장 늦게 출발', 'depart': '가장 빨리 도착'}
CATEGORIES = (('latest', '가장 늦게 출발'), ('fastest', '가장 빨리 도착'),
              ('recommended', '추천 (5분 여유)'))


def plan_summary(result):
    options = {}
    for key, label in CATEGORIES:
        first = (result.get('routes', {}).get(key) or [None])[0]
        if first:
            options[label] = route_summary(first)
    fewer = result.get('fewer_transfers')
    if fewer:
        options['환승 적게'] = route_summary(fewer)
    return {'status': result.get('status'), 'time_mode': result.get('time_mode'),
            'live_used': bool(result.get('live', {}).get('used_anchors')),
            'options': options, 'warnings': result.get('warnings', [])[:3]}


def tool_plan_route(args, recommend):
    origin, destination = args.get('origin_id'), args.get('destination_id')
    mode = args.get('time_mode') if args.get('time_mode') in ('arrive', 'depart') else 'arrive'
    when = str(args.get('time') or '')[:16]
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', when):
        raise ValueError('time은 YYYY-MM-DDTHH:MM 형식이어야 합니다.')
    payload = {'origin': origin, 'destination': destination, 'time_mode': mode,
               ('depart_at' if mode == 'depart' else 'deadline'): when}
    summary = plan_summary(recommend(payload))
    # 화면 경로 카드에 보일 대표 경로: 도착 기준은 '가장 늦게 출발', 출발 기준은 '가장 빨리 도착' (결과 화면 첫 탭과 같다)
    options = summary['options']
    main = options.get(MAIN_OPTION[mode]) or next(iter(options.values()), None)
    plan = {'origin': origin, 'destination': destination, 'time_mode': mode, 'time': when,
            'route': main, 'live_used': summary['live_used']}
    return summary, plan


def tool_station_departures(args, timetable, now):
    result = timetable(args.get('station_id'))
    groups = []
    for group in result.get('groups', [])[:8]:
        trains = []
        for train in group['trains'][:3]:
            wait = minutes_between(now.isoformat(), train.get('arrival_at'))
            trains.append({'departs': hhmm(train.get('departure_at')), 'in_minutes': wait,
                           'destination': train.get('destination'), 'express': bool(train.get('express')),
                           'delay_minutes': train.get('delay_minutes'), 'basis': train.get('basis')})
        groups.append({'line': group['line_name'], 'toward': group['toward'] + ' 방면', 'trains': trains})
    return {'station': result.get('name'), 'live_used': bool(result.get('live', {}).get('used_anchors')), 'groups': groups}


TOOLS = [
    {'type': 'function', 'function': {
        'name': 'find_station',
        'description': '역 이름으로 역 ID를 찾는다. 경로·시간표 도구를 부르기 전에 반드시 먼저 부른다.',
        'parameters': {'type': 'object', 'properties': {
            'name': {'type': 'string', 'description': '역 이름. 예: 역삼, 서울역, 새절'}}, 'required': ['name']}}},
    {'type': 'function', 'function': {
        'name': 'plan_route',
        'description': ('수도권 지하철 경로와 출발 시각을 실제 시간표와 실시간 지연으로 계산한다. '
                        'time_mode=arrive면 time까지 도착하려면 언제 나가야 하는지, depart면 time에 나가면 언제 도착하는지. '
                        '평일만 되고, time은 지금부터 7일 안이어야 한다.'),
        'parameters': {'type': 'object', 'properties': {
            'origin_id': {'type': 'string', 'description': 'find_station으로 찾은 출발역 ID'},
            'destination_id': {'type': 'string', 'description': 'find_station으로 찾은 도착역 ID'},
            'time_mode': {'type': 'string', 'enum': ['arrive', 'depart']},
            'time': {'type': 'string', 'description': '한국 시간 YYYY-MM-DDTHH:MM'}},
            'required': ['origin_id', 'destination_id', 'time_mode', 'time']}}},
    {'type': 'function', 'function': {
        'name': 'station_departures',
        'description': '한 역에서 지금부터 1시간 안에 떠나는 열차를 노선·방향별로 본다 (다음 열차가 몇 분 뒤인지).',
        'parameters': {'type': 'object', 'properties': {
            'station_id': {'type': 'string', 'description': 'find_station으로 찾은 역 ID'}}, 'required': ['station_id']}}},
]


def system_prompt(now):
    return (
        '너는 서울 지하철 출발 시각 추천 서비스 "여유"의 안내 비서 "여유 AI"다. 한국어로 짧고 친절하게 답한다.\n'
        f'지금은 {now:%Y-%m-%d} ({WEEKDAYS[now.weekday()]}) {now:%H:%M} 한국 시간이다.\n'
        '규칙:\n'
        '1. 시각·소요 시간·환승 횟수·지연 같은 숫자는 도구 결과에 있는 값만 쓴다. 추측하거나 지어내지 않는다.\n'
        '2. 역은 find_station으로 ID를 찾은 뒤 쓴다. 같은 이름 역이 여러 개면(예: 신촌 2호선/경의중앙선) 어느 쪽인지 묻는다.\n'
        '3. "몇 시까지 도착"이면 time_mode=arrive, "몇 시에 출발/지금 출발"이면 depart. 날짜를 말하지 않으면 '
        '앞으로 가장 가까운 그 시각으로 본다. 출발역·도착역·시각 중 모르는 게 있으면 지어내지 말고 물어본다.\n'
        '4. 경로를 계산하면 화면에 경로 카드(출발·도착 시각, 타는 역·노선·환승)가 답 아래 따로 나온다. 카드는 도착 기준이면 '
        '"가장 늦게 출발", 출발 기준이면 "가장 빨리 도착" 선택지를 보여 준다. 그러니 답은 그 선택지로 '
        '"몇 시 몇 분에 어느 역에서 나가면 몇 시 몇 분에 도착" 한두 문장만 쓰고, 노선·환승 순서는 되풀이하지 않는다. '
        '여유가 빠듯하면 다른 선택지(예: 추천 5분 여유)를 한 문장 덧붙인다.\n'
        '5. 평일 출퇴근 서비스다. 주말·공휴일, 7일보다 먼 날은 계산이 안 된다. 도구가 오류를 주면 그 이유를 쉬운 말로 전한다.\n'
        '   실시간 열차 지연은 평일 06:30–09:30, 17:30–20:30에만 반영된다. 경로 카드에는 시간표 기준인지 따로 표시되므로 '
        '경로 답에서는 말하지 않는다. 역 시간표 답에서만 live_used가 false면 시간표 기준이라고 짧게 알린다.\n'
        '6. 지하철 경로·시간과 관계없는 질문에는 이 서비스가 도울 수 있는 일을 짧게 안내한다.\n'
        '7. 마크다운을 쓰지 않는다: 별표(*, **), #, 표, 목록 기호 없이 평범한 문장과 줄바꿈만 쓴다.'
    )


# ── AI 부르기 ─────────────────────────────────────────

def post(url, body, headers, timeout):
    request = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), method='POST',
                                     headers={'Content-Type': 'application/json', **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        # 키·주소가 잘못됐으면 401/403/404. 사용량 초과는 429. 자세한 내용은 서버 로그에만 남긴다 (키는 남기지 않는다)
        detail = error.read(300).decode('utf-8', 'replace')
        print(f'assistant: AI API HTTP {error.code}: {detail}', flush=True)
        raise AssistantError('AI가 지금 답하지 못하고 있어요. 잠시 뒤 다시 물어봐 주세요.') from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        print(f'assistant: AI API 오류: {error!r}', flush=True)
        raise AssistantError('AI 응답을 받지 못했어요. 잠시 뒤 다시 물어봐 주세요.') from None


def openai_messages(messages):
    # 안쪽 대화 기록의 덧붙인 값(_raw: Gemini 원본, 도구 결과의 name)은 OpenAI 형식에 없어 뺀다
    cleaned = []
    for message in messages:
        message = {k: v for k, v in message.items() if not k.startswith('_')}
        if message['role'] == 'tool':
            message.pop('name', None)
        cleaned.append(message)
    return cleaned


def call_openai(messages, timeout, settings):
    data = post(f"{settings['base_url']}/chat/completions",
                {'model': settings['model'], 'messages': openai_messages(messages), 'tools': TOOLS,
                 'tool_choice': 'auto', 'temperature': 0.2},
                {'Authorization': f"Bearer {settings['key']}"}, timeout)
    try:
        return data['choices'][0]['message']
    except (KeyError, IndexError, TypeError):
        print(f'assistant: OpenAI 응답 형식 이상: {str(data)[:300]}', flush=True)
        raise AssistantError('AI 응답을 읽지 못했어요. 잠시 뒤 다시 물어봐 주세요.') from None


# Gemini 방식: messages → contents/parts, 도구 호출은 functionCall/functionResponse
GEMINI_TOOLS = [{'functionDeclarations': [tool['function'] for tool in TOOLS]}]


def gemini_request(messages):
    system, contents = None, []
    for message in messages:
        role = message['role']
        if role == 'system':
            system = {'parts': [{'text': message['content']}]}
        elif role == 'user':
            contents.append({'role': 'user', 'parts': [{'text': message['content']}]})
        elif role == 'assistant':
            if message.get('_raw'):
                # 모델이 준 조각을 그대로 돌려준다: Gemini 3은 도구 호출에 붙인 생각 서명(thoughtSignature)이 빠지면 거절한다
                parts = message['_raw']
            else:
                parts = ([{'text': message['content']}] if message.get('content') else []) + [
                    {'functionCall': {'name': call['function']['name'], 'args': json.loads(call['function'].get('arguments') or '{}')}}
                    for call in message.get('tool_calls') or []]
            contents.append({'role': 'model', 'parts': parts})
        elif role == 'tool':
            try:
                output = json.loads(message['content'])
            except (TypeError, ValueError):
                output = {'result': message['content']}
            part = {'functionResponse': {'name': message.get('name', ''), 'response': output if isinstance(output, dict) else {'result': output}}}
            # 같은 차례의 도구 결과는 한 묶음(user 차례)으로 보낸다
            if contents and contents[-1]['role'] == 'user' and 'functionResponse' in contents[-1]['parts'][0]:
                contents[-1]['parts'].append(part)
            else:
                contents.append({'role': 'user', 'parts': [part]})
    body = {'contents': contents, 'tools': GEMINI_TOOLS}
    if system:
        body['systemInstruction'] = system
    return body


def gemini_message(data):
    """Gemini 답을 OpenAI 모양(content, tool_calls)으로 바꾸고 원본 조각을 _raw에 남긴다."""
    try:
        parts = data['candidates'][0]['content'].get('parts') or []
    except (KeyError, IndexError, TypeError, AttributeError):
        print(f'assistant: Gemini 응답 형식 이상: {str(data)[:300]}', flush=True)
        raise AssistantError('AI 응답을 읽지 못했어요. 질문을 바꿔 다시 물어봐 주세요.') from None
    text = ''.join(part.get('text', '') for part in parts if not part.get('thought'))
    calls = [{'id': part['functionCall'].get('id') or f'call-{index}', 'type': 'function',
              'function': {'name': part['functionCall'].get('name', ''),
                           'arguments': json.dumps(part['functionCall'].get('args') or {}, ensure_ascii=False)}}
             for index, part in enumerate(parts) if isinstance(part.get('functionCall'), dict)]
    return {'content': text or None, 'tool_calls': calls, '_raw': parts}


def call_gemini(messages, timeout, settings):
    base = settings['base_url']
    url = base if ':generateContent' in base else f"{base}/models/{settings['model']}:generateContent"
    return gemini_message(post(url, gemini_request(messages), {'x-goog-api-key': settings['key']}, timeout))


def call_llm(messages, timeout):
    settings = config()
    if provider(settings) == 'gemini':
        return call_gemini(messages, timeout, settings)
    return call_openai(messages, timeout, settings)


def plain_text(text):
    """AI가 지시를 어기고 마크다운을 써도 화면에 기호가 보이지 않게: **굵게**·*기울임*·# 제목·목록 기호를 평문으로."""
    text = re.sub(r'\*\*(.+?)\*\*|__(.+?)__', lambda m: m.group(1) or m.group(2), text, flags=re.S)
    text = re.sub(r'(?m)^[ \t]*[*\-][ \t]+', '• ', text)
    text = re.sub(r'(?m)^[ \t]*#{1,6}[ \t]*', '', text)
    text = text.replace('*', '').replace('`', '')
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def clean_history(messages):
    if not isinstance(messages, list) or not messages:
        raise ValueError('질문을 입력해 주세요.')
    history = []
    for item in messages[-MAX_MESSAGES:]:
        if not isinstance(item, dict) or item.get('role') not in ('user', 'assistant') or not isinstance(item.get('content'), str):
            raise ValueError('대화 형식을 확인해 주세요.')
        text = item['content'].strip()
        if len(text) > MAX_TEXT:
            raise ValueError(f'질문은 {MAX_TEXT}자 안으로 적어 주세요.')
        if text:
            history.append({'role': item['role'], 'content': text})
    if not history or history[-1]['role'] != 'user':
        raise ValueError('질문을 입력해 주세요.')
    return history


def run_tool(name, args, recommend, timetable, now):
    """도구 실행 결과(JSON으로 보낼 값)와, 경로를 계산했으면 그 조건(plan)."""
    try:
        if name == 'find_station':
            found = station_candidates(args.get('name'))
            return ({'candidates': found} if found else {'error': '그런 이름의 역이 없어요.'}), None
        if name == 'plan_route':
            return tool_plan_route(args, recommend)
        if name == 'station_departures':
            return tool_station_departures(args, timetable, now), None
        return {'error': f'모르는 도구: {name}'}, None
    except (ValueError, TypeError, KeyError) as error:
        # 계산 쪽 오류 문구(주말·7일 넘음·역 없음 등)는 사용자에게 보여 줘도 되는 말이다
        return {'error': str(error) if isinstance(error, ValueError) else '입력 형식이 맞지 않아요.'}, None


def answer(messages, now=None, llm=None, recommend=None, timetable=None):
    """{'reply': AI 답, 'plan': 마지막으로 계산한 경로 조건 또는 None}"""
    history = clean_history(messages)
    now = now or datetime.now(KST)
    if llm is None:
        if not enabled():
            raise AssistantError('여유 AI가 아직 설정되지 않았어요.')
        llm = call_llm
    if recommend is None:
        from planner import recommend
    if timetable is None:
        from station_timetable import station_timetable as timetable
    conversation = [{'role': 'system', 'content': system_prompt(now)}] + history
    started, plan = time.monotonic(), None
    for _ in range(MAX_ROUNDS):
        left = TOTAL_BUDGET - (time.monotonic() - started)
        if left < 3:
            break
        message = llm(conversation, min(CALL_TIMEOUT, left))
        calls = message.get('tool_calls') or []
        if not calls:
            reply = plain_text(message.get('content') or '')
            return {'reply': reply or '답을 만들지 못했어요. 다시 물어봐 주세요.', 'plan': plan}
        conversation.append({'role': 'assistant', 'content': message.get('content'), 'tool_calls': calls,
                             '_raw': message.get('_raw')})
        for call in calls:
            function = call.get('function', {})
            try:
                args = json.loads(function.get('arguments') or '{}')
            except json.JSONDecodeError:
                args = None
            if isinstance(args, dict):
                output, new_plan = run_tool(function.get('name'), args, recommend, timetable, now)
            else:
                output, new_plan = {'error': '도구 입력이 JSON 객체가 아니에요.'}, None
            plan = new_plan or plan
            conversation.append({'role': 'tool', 'tool_call_id': call.get('id'), 'name': function.get('name'),
                                 'content': json.dumps(output, ensure_ascii=False)})
    return {'reply': '질문이 복잡해서 답을 끝내지 못했어요. 출발역·도착역·시각을 한 번에 적어 다시 물어봐 주세요.', 'plan': plan}
