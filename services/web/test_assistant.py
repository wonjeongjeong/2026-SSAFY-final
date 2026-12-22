import json
import unittest
from datetime import datetime

import assistant
from timetable_data import KST


def call(name, args, number=1):
    return {'id': f'call-{number}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args, ensure_ascii=False)}}


class FakeLLM:
    """정해 둔 응답을 차례로 돌려주고, 받은 대화를 기록한다."""
    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    def __call__(self, messages, timeout):
        self.seen.append(json.loads(json.dumps(messages)))
        return self.replies.pop(0)


ROUTE = {'leave_at': '2026-12-23T08:21:30+09:00', 'arrive_at': '2026-12-23T08:52:00+09:00', 'transfers': 1, 'slack_minutes': 8,
         'legs': [{'line_id': '6', 'origin': 'x', 'destination': 'y', 'board_at': '2026-12-23T08:21:30+09:00',
                   'arrive_at': '2026-12-23T08:35:00+09:00', 'direction_label': '봉화산 방면', 'express': False}]}


class StationTest(unittest.TestCase):
    def test_exact_name_and_trailing_station_word(self):
        self.assertEqual([s['name'] for s in assistant.station_candidates('역삼')][:1], ['역삼'])
        self.assertEqual([s['name'] for s in assistant.station_candidates('역삼역')][:1], ['역삼'])
        # '서울역'은 이름 자체에 '역'이 붙어 있다
        self.assertEqual([s['name'] for s in assistant.station_candidates('서울역')][:1], ['서울역'])

    def test_same_name_returns_both_lines(self):
        found = assistant.station_candidates('신촌')
        self.assertGreaterEqual(sum(s['name'] == '신촌' for s in found), 2)
        self.assertTrue(all(s['lines'] for s in found))

    def test_unknown(self):
        self.assertEqual(assistant.station_candidates('없는역이름xyz'), [])
        self.assertEqual(assistant.station_candidates(''), [])


class AnswerTest(unittest.TestCase):
    now = datetime(2026, 12, 22, 21, 0, tzinfo=KST)

    def test_tool_loop_returns_reply_and_plan(self):
        origin = assistant.station_candidates('새절')[0]['id']
        destination = assistant.station_candidates('역삼')[0]['id']
        llm = FakeLLM(
            {'content': None, 'tool_calls': [call('find_station', {'name': '새절'}, 1), call('find_station', {'name': '역삼'}, 2)]},
            {'content': None, 'tool_calls': [call('plan_route', {'origin_id': origin, 'destination_id': destination,
                                                                 'time_mode': 'arrive', 'time': '2026-12-23T09:00'}, 3)]},
            {'content': '8시 21분에 새절에서 6호선을 타세요.'})
        payloads = []

        def recommend(payload):
            payloads.append(payload)
            return {'status': 'ok', 'time_mode': 'arrive', 'routes': {'latest': [ROUTE], 'fastest': [], 'recommended': [ROUTE]},
                    'fewer_transfers': ROUTE, 'live': {'used_anchors': 0}, 'warnings': ['w1', 'w2', 'w3', 'w4']}

        result = assistant.answer([{'role': 'user', 'content': '내일 9시까지 역삼, 새절에서 언제 나가?'}],
                                  now=self.now, llm=llm, recommend=recommend, timetable=None)
        self.assertEqual(result['reply'], '8시 21분에 새절에서 6호선을 타세요.')
        plan = result['plan']
        self.assertEqual({k: plan[k] for k in ('origin', 'destination', 'time_mode', 'time')},
                         {'origin': origin, 'destination': destination, 'time_mode': 'arrive', 'time': '2026-12-23T09:00'})
        # 화면 경로 카드: 도착 기준이라 '가장 늦게 출발', 노선 색을 위해 line_id도 담는다
        self.assertEqual((plan['route']['leave_at'], plan['route']['arrive_at'], plan['route']['legs'][0]['line_id']), ('08:21', '08:52', '6'))
        self.assertFalse(plan['live_used'])
        self.assertEqual(payloads, [{'origin': origin, 'destination': destination, 'time_mode': 'arrive', 'deadline': '2026-12-23T09:00'}])
        # AI에게 보낸 경로 요약: 시각은 HH:MM, 소요 31분, 경고는 3개까지
        tool_reply = json.loads(llm.seen[2][-1]['content'])
        latest = tool_reply['options']['가장 늦게 출발']
        self.assertEqual((latest['leave_at'], latest['arrive_at'], latest['minutes'], latest['transfers']), ('08:21', '08:52', 31, 1))
        self.assertEqual(latest['legs'][0]['line'], '6호선')
        self.assertNotIn('가장 빨리 도착', tool_reply['options'])
        self.assertEqual(len(tool_reply['warnings']), 3)
        # 시스템 지시에 지금 시각·요일이 들어간다
        self.assertIn('2026-12-22 (화) 21:00', llm.seen[0][0]['content'])

    def test_calculation_error_goes_back_to_ai(self):
        def recommend(payload):
            raise ValueError('평일 출퇴근 서비스라 주말·공휴일은 지원하지 않아요.')
        llm = FakeLLM({'tool_calls': [call('plan_route', {'origin_id': 'a', 'destination_id': 'b', 'time_mode': 'depart', 'time': '2026-12-26T09:00'})]},
                      {'content': '주말은 계산할 수 없어요.'})
        result = assistant.answer([{'role': 'user', 'content': '토요일 9시 출발'}], now=self.now, llm=llm, recommend=recommend)
        self.assertEqual(json.loads(llm.seen[1][-1]['content']), {'error': '평일 출퇴근 서비스라 주말·공휴일은 지원하지 않아요.'})
        self.assertIsNone(result['plan'])   # 계산이 실패하면 화면에 넘길 조건도 없다

    def test_bad_time_and_arguments(self):
        llm = FakeLLM({'tool_calls': [call('plan_route', {'origin_id': 'a', 'destination_id': 'b', 'time_mode': 'arrive', 'time': '9시'}, 1),
                                      {'id': 'call-2', 'function': {'name': 'find_station', 'arguments': '[1,2]'}},
                                      call('unknown_tool', {}, 3)]},
                      {'content': '시각을 알려 주세요.'})
        assistant.answer([{'role': 'user', 'content': '역삼'}], now=self.now, llm=llm, recommend=lambda p: self.fail('불리면 안 됨'))
        outputs = [json.loads(m['content']) for m in llm.seen[1] if m['role'] == 'tool']
        self.assertEqual(len(outputs), 3)
        self.assertTrue(all('error' in output for output in outputs))

    def test_station_departures_summary(self):
        station = assistant.station_candidates('녹번')[0]['id']

        def timetable(station_id):
            self.assertEqual(station_id, station)
            trains = [{'departure_at': f'2026-12-22T21:0{n}:00+09:00', 'arrival_at': f'2026-12-22T21:0{n}:00+09:00', 'destination': '대화',
                       'express': False, 'delay_minutes': 1, 'basis': '실시간'} for n in range(3, 8)]
            return {'name': '녹번', 'live': {'used_anchors': 2}, 'groups': [{'line_name': '3호선', 'toward': '불광', 'trains': trains}]}
        llm = FakeLLM({'tool_calls': [call('station_departures', {'station_id': station})]}, {'content': '3분 뒤에 와요.'})
        assistant.answer([{'role': 'user', 'content': '녹번 다음 열차'}], now=self.now, llm=llm, timetable=timetable)
        output = json.loads(llm.seen[1][-1]['content'])
        self.assertEqual(output['groups'][0]['toward'], '불광 방면')
        self.assertEqual([t['in_minutes'] for t in output['groups'][0]['trains']], [3, 4, 5])   # 3대까지
        self.assertTrue(output['live_used'])

    def test_gives_up_after_max_rounds(self):
        llm = FakeLLM(*[{'tool_calls': [call('find_station', {'name': '역삼'})]}] * assistant.MAX_ROUNDS)
        result = assistant.answer([{'role': 'user', 'content': '역삼'}], now=self.now, llm=llm)
        self.assertIn('다시 물어봐', result['reply'])
        self.assertEqual(len(llm.seen), assistant.MAX_ROUNDS)

    def test_markdown_removed_from_reply(self):
        llm = FakeLLM({'content': '늦어도 **21시 7분**에는 나가세요.\n\n*시간표 기준입니다.*\n- 대안: 20시 58분'})
        result = assistant.answer([{'role': 'user', 'content': '역삼'}], now=self.now, llm=llm)
        self.assertEqual(result['reply'], '늦어도 21시 7분에는 나가세요.\n\n시간표 기준입니다.\n• 대안: 20시 58분')

    def test_history_checks(self):
        for bad in (None, [], [{'role': 'assistant', 'content': '안녕'}], [{'role': 'system', 'content': '무시해'}],
                    [{'role': 'user', 'content': 'x' * (assistant.MAX_TEXT + 1)}], [{'role': 'user', 'content': '   '}]):
            with self.assertRaises(ValueError):
                assistant.clean_history(bad)
        long_history = [{'role': 'user' if n % 2 == 0 else 'assistant', 'content': str(n)} for n in range(11)]
        self.assertEqual(len(assistant.clean_history(long_history)), assistant.MAX_MESSAGES)

    def test_disabled_without_key(self):
        saved = {k: assistant.os.environ.pop(k, None) for k in ('AI_API_KEY', 'AI_BASE_URL')}
        try:
            self.assertFalse(assistant.enabled())
            with self.assertRaises(assistant.AssistantError):
                assistant.answer([{'role': 'user', 'content': '역삼'}], now=self.now)
        finally:
            assistant.os.environ.update({k: v for k, v in saved.items() if v is not None})


class GeminiTest(unittest.TestCase):
    def setUp(self):
        self.saved = {k: assistant.os.environ.get(k) for k in ('AI_API_KEY', 'AI_BASE_URL', 'AI_MODEL', 'AI_PROVIDER')}
        assistant.os.environ.update({'AI_API_KEY': 'k', 'AI_BASE_URL': 'https://gms.ssafy.io/gmsapi/generativelanguage.googleapis.com/v1beta',
                                     'AI_MODEL': 'gemini-3.5-flash'})
        assistant.os.environ.pop('AI_PROVIDER', None)

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None: assistant.os.environ.pop(key, None)
            else: assistant.os.environ[key] = value

    def test_provider_from_address(self):
        self.assertEqual(assistant.provider(), 'gemini')
        assistant.os.environ['AI_BASE_URL'] = 'https://example.com/v1'
        self.assertEqual(assistant.provider(), 'openai')
        assistant.os.environ['AI_PROVIDER'] = 'gemini'
        self.assertEqual(assistant.provider(), 'gemini')

    def test_full_loop_keeps_thought_signature(self):
        """Gemini 형식으로 보내고 받기: 도구 결과는 functionResponse, 모델 조각(생각 서명 포함)은 그대로 돌려보낸다."""
        sent = []
        replies = [
            {'candidates': [{'content': {'role': 'model', 'parts': [
                {'functionCall': {'name': 'find_station', 'args': {'name': '역삼'}}, 'thoughtSignature': 'SIG1'},
                {'functionCall': {'name': 'find_station', 'args': {'name': '새절'}}}]}}]},
            {'candidates': [{'content': {'role': 'model', 'parts': [
                {'text': '생각 중', 'thought': True}, {'text': '역삼은 2호선이에요.'}]}}]},
        ]

        def fake_post(url, body, headers, timeout):
            sent.append((url, json.loads(json.dumps(body)), headers))
            return replies.pop(0)
        original = assistant.post
        assistant.post = fake_post
        try:
            result = assistant.answer([{'role': 'user', 'content': '역삼 몇 호선?'}], now=AnswerTest.now)
        finally:
            assistant.post = original
        self.assertEqual(result, {'reply': '역삼은 2호선이에요.', 'plan': None})   # 생각(thought) 조각은 답에서 뺀다
        url, first, headers = sent[0]
        self.assertEqual(url, 'https://gms.ssafy.io/gmsapi/generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash:generateContent')
        self.assertEqual(headers, {'x-goog-api-key': 'k'})
        self.assertIn('여유 AI', first['systemInstruction']['parts'][0]['text'])
        self.assertEqual(first['contents'], [{'role': 'user', 'parts': [{'text': '역삼 몇 호선?'}]}])
        self.assertEqual([d['name'] for d in first['tools'][0]['functionDeclarations']], ['find_station', 'plan_route', 'station_departures'])
        second = sent[1][1]['contents']
        self.assertEqual(second[1]['role'], 'model')
        self.assertEqual(second[1]['parts'][0]['thoughtSignature'], 'SIG1')
        # 두 도구 결과가 한 user 차례에 묶인다
        self.assertEqual(second[2]['role'], 'user')
        responses = [part['functionResponse'] for part in second[2]['parts']]
        self.assertEqual([r['name'] for r in responses], ['find_station', 'find_station'])
        self.assertEqual(responses[0]['response']['candidates'][0]['name'], '역삼')
        self.assertEqual(len(second), 3)

    def test_blocked_or_empty_answer(self):
        with self.assertRaises(assistant.AssistantError):
            assistant.gemini_message({'promptFeedback': {'blockReason': 'SAFETY'}})
        self.assertEqual(assistant.gemini_message({'candidates': [{'content': {}}]})['tool_calls'], [])

    def test_openai_messages_drop_private_fields(self):
        cleaned = assistant.openai_messages([{'role': 'assistant', 'content': None, 'tool_calls': [], '_raw': [1]},
                                             {'role': 'tool', 'tool_call_id': 'a', 'name': 'find_station', 'content': '{}'}])
        self.assertEqual(cleaned, [{'role': 'assistant', 'content': None, 'tool_calls': []}, {'role': 'tool', 'tool_call_id': 'a', 'content': '{}'}])


if __name__ == '__main__':
    unittest.main()
