"""Read collector status for the web diagnostics panel.

On EC2, read PostgreSQL and the collector's local status file directly. A
developer workstation can keep using the existing SSH alias to inspect EC2.
No collector files or database rows are modified.
"""
import json
import gzip
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

_lock = threading.Lock()
_value = None
_expires = 0

# Retain the developer-workstation path. Production EC2 must use its local DB,
# not SSH back into itself or depend on a laptop's ~/.ssh/config.
_SSH_SCRIPT = r'''
import gzip,json,subprocess,sys
from pathlib import Path
from datetime import datetime,timedelta,timezone
r=Path('/home/ubuntu/2026-SSAFY-final')
sys.path.insert(0,str(r/'src'))
from subway_collect.db import connect
s=json.loads((r/'data/status.json').read_text())
c=connect()
c.execute("SET statement_timeout='8s'")
latest={}
for target,stamp,raw in c.execute("SELECT target,started_at,raw_path FROM requests WHERE id>(SELECT coalesce(max(id),0)-500 FROM requests WHERE dataset='positions') AND dataset='positions' AND outcome='success' ORDER BY id DESC"):
 line=target.rsplit(':',1)[0]
 if line in latest or not target.endswith(':1') or not raw: continue
 path=(r/raw).resolve()
 if not path.is_relative_to(r/'data'/'raw'): continue
 with gzip.open(path,'rt',encoding='utf-8') as f: envelope=json.load(f)
 body=envelope['body']
 body=json.loads(body) if isinstance(body,str) else body
 rows=body.get('realtimePositionList',[])
 latest[line]={'line':line,'collected_at':envelope.get('collected_at',stamp),'trains':[{'train_no':str(row.get('trainNo','')),'station_name':row.get('statnNm',''),'direction':row.get('updnLine'),'status':row.get('trainSttus'),'express_code':str(row.get('directAt','')),'observed_at':row.get('recptnDt'),'destination':row.get('statnTnm','')} for row in rows]}
now=datetime.now(timezone(timedelta(hours=9)))
sessions=[]
for day,opening,closing,label in [(now.date()-timedelta(days=1),'17:30','20:30','previous_evening'),(now.date(),'06:30','09:30','today_morning')]:
 a=f'{day}T{opening}:00+09:00';b=f'{day}T{closing}:00+09:00'
 rows=c.execute("SELECT target,sum(row_count),min(started_at),max(started_at) FROM requests WHERE date_kst=? AND dataset='positions' AND outcome='success' AND started_at>=? AND started_at<? GROUP BY target",(str(day),a,b)).fetchall()
 sessions.append({'label':label,'date':str(day),'lines':[{'line':target.rsplit(':',1)[0],'received_rows':count,'first_at':first,'last_at':last} for target,count,first,last in rows]})
print(json.dumps({'source':'ec2','fetched_at':now.isoformat(),'service':subprocess.check_output(['systemctl','is-active','subway-collector.service'],text=True).strip(),'active_window':s.get('active_window'),'status_at':s['time_kst'],'today_rows':s.get('rows',{}),'lines':list(latest.values()),'sessions':sessions},ensure_ascii=True))
'''


def _service_state():
    try:
        result = subprocess.run(['systemctl', 'is-active', 'subway-collector.service'],
                                text=True, capture_output=True, timeout=2)
        return result.stdout.strip() or 'unknown'
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'


def _local_snapshot():
    from datetime import datetime, timedelta
    from subway_collect.config import KST
    from subway_collect.db import connect

    current = datetime.now(KST)
    status_path = ROOT / 'data' / 'status.json'
    status = json.loads(status_path.read_text(encoding='utf-8')) if status_path.exists() else {}
    db = connect(ROOT)
    try:
        db.execute("SET statement_timeout='8s'")
        # Search only a bounded tail of request records; do not scan the very
        # large positions table to refresh this dashboard every 30 seconds.
        latest = {}
        requests = db.execute(
            "SELECT target,started_at,raw_path FROM requests "
            "WHERE id>(SELECT coalesce(max(id),0)-500 FROM requests WHERE dataset='positions') "
            "AND dataset='positions' AND outcome='success' ORDER BY id DESC"
        ).fetchall()
        for request in requests:
            target = request['target'] or ''
            line = target.rsplit(':', 1)[0]
            raw_path = request['raw_path']
            if line in latest or not target.endswith(':1') or not raw_path:
                continue
            path = (ROOT / raw_path).resolve()
            if not path.is_relative_to((ROOT / 'data' / 'raw').resolve()):
                continue
            try:
                with gzip.open(path, 'rt', encoding='utf-8') as archive:
                    envelope = json.load(archive)
                payload = envelope.get('body', {})
                if isinstance(payload, str):
                    payload = json.loads(payload)
                stamp = envelope.get('collected_at', request['started_at'])
                trains = [{
                    'train_no': str(row.get('trainNo', '')),
                    'station_name': row.get('statnNm', ''),
                    'direction': row.get('updnLine'),
                    'status': row.get('trainSttus'),
                    'express_code': str(row.get('directAt', '')),
                    'observed_at': row.get('recptnDt'),
                    'destination': row.get('statnTnm', ''),
                } for row in payload.get('realtimePositionList', [])]
            except (OSError, ValueError, TypeError, EOFError):
                continue
            if (current - datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(KST)).total_seconds() > 120:
                continue
            latest[line] = {'line': line, 'collected_at': stamp, 'trains': trains}

        sessions = []
        windows = [
            (current.date() - timedelta(days=1), '17:30', '20:30', 'previous_evening'),
            (current.date(), '06:30', '09:30', 'today_morning'),
        ]
        for day, opening, closing, label in windows:
            start = f'{day}T{opening}:00+09:00'
            end = f'{day}T{closing}:00+09:00'
            counts = db.execute(
                "SELECT target,sum(row_count),min(started_at),max(started_at) "
                "FROM requests WHERE date_kst=? AND dataset='positions' AND outcome='success' "
                "AND started_at>=? AND started_at<? GROUP BY target",
                (day.isoformat(), start, end),
            ).fetchall()
            sessions.append({'label': label, 'date': day.isoformat(), 'lines': [
                {'line': row[0].rsplit(':', 1)[0], 'received_rows': row[1], 'first_at': row[2], 'last_at': row[3]}
                for row in counts
            ]})

        return {
            'available': True,
            'source': 'ec2_postgresql',
            'fetched_at': current.isoformat(),
            'service': _service_state(),
            'active_window': status.get('active_window', False),
            'status_at': status.get('time_kst'),
            'today_rows': status.get('rows', {}),
            'lines': list(latest.values()),
            'sessions': sessions,
        }
    finally:
        db.close()


def _ssh_snapshot():
    ssh = str(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe') if os.name == 'nt' else 'ssh'
    result = subprocess.run(
        [ssh, '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
         '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=1',
         'subway-collector', '/home/ubuntu/2026-SSAFY-final/.venv-kafka/bin/python -'],
        input=_SSH_SCRIPT, text=True, encoding='utf-8', capture_output=True, timeout=20,
    )
    if result.returncode:
        raise ValueError('SSH failed')
    value = json.loads(result.stdout)
    value['available'] = True
    return value


def snapshot():
    global _value, _expires
    with _lock:
        if _value is not None and time.monotonic() < _expires:
            return _value
        mode = os.environ.get('COLLECTOR_SNAPSHOT_MODE', 'local' if os.name != 'nt' else 'ssh').lower()
        try:
            _value = _ssh_snapshot() if mode == 'ssh' else _local_snapshot()
        except Exception:
            # Keep connection strings, credentials and stack traces out of public JSON.
            message = ('EC2 수집기 SSH 연결에 실패했습니다.' if mode == 'ssh'
                       else 'EC2 수집기 PostgreSQL에 연결하지 못했습니다. DATABASE_URL과 DB 상태를 확인해 주세요.')
            _value = {'available': False, 'error': message}
        _expires = time.monotonic() + 30
        return _value
