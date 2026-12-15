"""PostgreSQL 덤프(pg_dump) + 원문 raw·설정 백업. API 키가 들어 있을 수 있다."""
from datetime import datetime
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    out = ROOT / 'backups'
    out.mkdir(exist_ok=True)
    target = out / f'subway-private-{datetime.now():%Y%m%d-%H%M%S}.zip'
    with tempfile.TemporaryDirectory() as temp:
        snapshot = Path(temp) / 'subway.pgdump'
        # 서버의 PostgreSQL 컨테이너에서 일관된 덤프를 받는다. 복원: pg_restore -d subway subway.pgdump
        with snapshot.open('wb') as f:
            subprocess.run(['sudo', 'docker', 'exec', 'subway-postgres', 'pg_dump', '-U', 'subway', '-Fc', 'subway'],
                           stdout=f, check=True)
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, 'data/subway.pgdump')
            for name in ('.env', 'config/collector.json'):
                path = ROOT / name
                if path.exists():
                    archive.write(path, name)
            for folder in ('data/raw', 'data/exports', 'data/reference'):
                path = ROOT / folder
                if path.exists():
                    for file in path.rglob('*'):
                        if file.is_file():
                            archive.write(file, file.relative_to(ROOT))
    print(target)
    print('Private backup may contain API keys. Copy it off this PC before resetting Windows.')


if __name__ == '__main__':
    main()
