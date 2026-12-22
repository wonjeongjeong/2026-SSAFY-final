from datetime import datetime
import json
from pathlib import Path
import sys

from django.conf import settings
from django.http import FileResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

REPO_ROOT = settings.REPO_ROOT
WEB_ROOT = REPO_ROOT / 'services' / 'web'
for path in (str(REPO_ROOT), str(WEB_ROOT), str(REPO_ROOT / 'src')):
    if path not in sys.path:
        sys.path.insert(0, path)

from network import NETWORK  # noqa: E402
from planner import KST, recommend  # noqa: E402
from remote_snapshot import snapshot  # noqa: E402
from route_shift import shift_route, track_route  # noqa: E402
from station_timetable import station_timetable  # noqa: E402
from trip_tracking import update_trip  # noqa: E402

MAX_BODY_BYTES = 16_384


def json_error(message, status):
    return json_response({'error': message}, status=status)


def json_response(payload, status=200):
    response = JsonResponse(payload, status=status)
    response['Cache-Control'] = 'no-store'
    return response


def parse_payload(request):
    try:
        size = int(request.headers.get('Content-Length', '0'))
        if not 0 < size <= MAX_BODY_BYTES:
            raise ValueError
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def frontend(request):
    index = settings.BASE_DIR / 'static-src' / 'index.html'
    if not index.exists():
        return json_error('Vue 정적 파일이 없습니다. npm run build를 실행해 주세요.', 503)
    return FileResponse(index.open('rb'), content_type='text/html; charset=utf-8')


@require_GET
def favicon(request):
    return FileResponse((WEB_ROOT / 'public' / 'favicon.svg').open('rb'), content_type='image/svg+xml')


@require_GET
def health(request):
    return json_response({'status': 'ok', 'mode': 'realtime_timetable',
                          'time_kst': datetime.now(KST).isoformat()})


@require_GET
def network(request):
    return json_response(NETWORK)


@require_GET
def collector(request):
    return json_response(snapshot())


@require_GET
def station_departures(request):
    # 역 시간표: 지금부터 1시간 안에 떠나는 열차 (노선·방향별, 실시간 보정 포함)
    try:
        return json_response(station_timetable(request.GET.get('station', '')))
    except ValueError as error:
        return json_error(str(error), 400)


def post_json(view):
    @csrf_exempt
    @require_POST
    def wrapped(request):
        payload = parse_payload(request)
        if payload is None:
            return json_error('요청 크기 또는 입력 형식을 확인해 주세요.', 400)
        try:
            return json_response(view(payload))
        except (ValueError, TypeError, OverflowError) as error:
            return json_error(str(error) if isinstance(error, ValueError) else '입력 형식을 확인해 주세요.', 400)
    return wrapped


recommendations = post_json(recommend)
trip_update = post_json(update_trip)
route_shift = post_json(shift_route)
route_track = post_json(track_route)
