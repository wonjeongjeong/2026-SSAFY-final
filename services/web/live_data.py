"""Shared, bounded on-demand real-time feed through the configured SSH alias."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
from urllib.request import urlopen

_lock=threading.Lock()
_cached=None
_expires=0
_cached_days=None


def history_days_between(start,end):
    day=start.date();days=set()
    while day<=end.date():
        days.add(('MON','TUE','WED','THU','FRI','SAT','SUN')[day.weekday()])
        day+=timedelta(days=1)
    return tuple(sorted(days))


def snapshot_endpoint(endpoint,days):
    parts=urlsplit(endpoint)
    query=dict(parse_qsl(parts.query));query['history_days']=','.join(days)
    return urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(query),parts.fragment))


def live_snapshot(history_days=None):
    global _cached,_expires,_cached_days
    days=tuple(sorted(set(history_days or (datetime.now(timezone(timedelta(hours=9))).strftime('%a').upper(),))))
    if any(day not in ('MON','TUE','WED','THU','FRI','SAT','SUN') for day in days):
        raise ValueError('Invalid historical weekdays')
    with _lock:
        if _cached is not None and _cached_days==days and time.monotonic()<_expires:
            return _cached
        ssh=str(Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe') if os.name=='nt' else 'ssh'
        try:
            # The EC2 web service and stream API run on the same host. Use the
            # private loopback endpoint by default there; local Windows dev can
            # still use the configured SSH alias when no URL is supplied.
            endpoint=os.environ.get('LIVE_SNAPSHOT_URL')
            if not endpoint and os.name!='nt':
                endpoint='http://127.0.0.1:8787/snapshot'
            if endpoint:
                with urlopen(snapshot_endpoint(endpoint,days),timeout=3) as response:
                    _cached=json.load(response)
                _cached_days=days
                _expires=time.monotonic()+5
                return _cached
            remote_source='REQUEST_HISTORY_DAYS = '+repr(list(days))+'\n'+Path(__file__).with_name('live_gateway_remote.py').read_text(encoding='utf-8')
            p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=1','subway-collector','python3 -'],input=remote_source,text=True,encoding='utf-8',capture_output=True,timeout=20)
            if p.returncode: raise ValueError('SSH failed')
            _cached=json.loads(p.stdout)
        except (OSError,ValueError,subprocess.TimeoutExpired):
            _cached={'available':False,'arrivals':[],'positions':[],'error':'실시간 연결에 실패했습니다. 시간표 기준 결과를 표시합니다.'}
        _cached_days=days
        _expires=time.monotonic()+(5 if _cached.get('available') else 10)
        return _cached
