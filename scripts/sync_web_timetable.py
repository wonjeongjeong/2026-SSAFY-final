"""Copy a compact, secret-free weekday timetable snapshot (all 19 lines) from the EC2 DB."""
import base64
import gzip
import json
import os
from pathlib import Path
import subprocess
import argparse
from contextlib import redirect_stdout
import io

ROOT=Path(__file__).resolve().parents[1]
REMOTE=r'''
import base64,gzip,json,sys
from pathlib import Path
r=Path('/home/ubuntu/2026-SSAFY-final')
sys.path.insert(0,str(r/'src'))
from subway_collect.db import connect
from subway_collect.web_timetable import export
doc=export(connect())   # 1~8호선 최근 평일 API 시간표 + 나머지 노선 최신 평일 표준 시간표
print(base64.b64encode(gzip.compress(json.dumps(doc,ensure_ascii=False,separators=(',',':')).encode())).decode())
'''

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--local',action='store_true',help='Run on EC2 itself without SSH')
    args=parser.parse_args()
    ssh=str(Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe') if os.name=='nt' else 'ssh'
    if args.local:
        output=io.StringIO()
        with redirect_stdout(output):
            exec(compile(REMOTE,'<local-timetable-export>','exec'),{})
        encoded=output.getvalue()
    else:
        p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=8','subway-collector','/home/ubuntu/2026-SSAFY-final/.venv-kafka/bin/python -'],input=REMOTE,text=True,encoding='utf-8',capture_output=True,timeout=90)
        if p.returncode:
            raise SystemExit('Could not read the EC2 timetable; check the SSH connection.')
        encoded=p.stdout
    content=base64.b64decode(encoded.strip(),validate=True)
    doc=json.loads(gzip.decompress(content))
    if not doc['rows']:
        raise SystemExit('No timetable rows returned; existing cache preserved.')
    folder=ROOT/'services'/'web'/'data';folder.mkdir(parents=True,exist_ok=True)
    out=folder/f"timetable-{doc['service_date']}.json.gz"
    out.with_suffix('.tmp').write_bytes(content)
    out.with_suffix('.tmp').replace(out)
    print(json.dumps({'date':doc['service_date'],'rows':len(doc['rows']),'bytes':len(content),'path':str(out),'quality':doc.get('quality')},ensure_ascii=False))

if __name__=='__main__':
    main()
