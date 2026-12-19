"""일 배치 작업: 보관한 Parquet(data/archive)을 S3에 올린다.

Airflow DAG(yeoyu_daily)가 평일 21:00 archive 다음에 실행한다. 직접 실행:
  python pipelines/batch/jobs/upload_s3.py --date 2026-12-18          # 그날 파일 + static_timetable
  python pipelines/batch/jobs/upload_s3.py --all                      # 보관 폴더 전체 (처음 한 번)

- 위치: s3://<버킷>/archive/<표>/date=YYYY-MM-DD/<표>.parquet  (로컬 data/archive와 같은 구조)
  버킷은 YEOYU_S3_BUCKET 환경 변수 (infra/airflow.compose.yml). 비공개 버킷, 서울 리전.
- 인증: 접근 키를 쓰지 않는다. EC2에 붙은 IAM 역할(인스턴스 프로파일)의 권한으로 올린다.
- 다시 실행해도 같다: 파일 지문(sha256)을 S3 메타데이터에 같이 적고, 같은 지문이 이미 있으면 건너뛴다.
  내용이 바뀐 파일(같은 날짜를 다시 보관한 경우)은 덮어쓴다. 로컬에서 지운 파일은 S3에서 지우지 않는다.
- 로컬 파일은 그대로 둔다 (Spark·분석은 같은 서버 디스크에서 빠르게 읽는다). S3는 서버가 없어져도 남는 사본이다.
"""
import argparse
import hashlib
import os
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[3] / 'data' / 'archive'
PREFIX = 'archive'


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def files_for(root, days=None):
    """올릴 파일 목록. days가 없으면 전체, 있으면 그 날짜 폴더들 + 날짜별이 아닌 표(static_timetable)."""
    root = Path(root)
    found = []
    for path in sorted(root.rglob('*.parquet')):
        rel = path.relative_to(root)
        if any(part.startswith('.') for part in rel.parts):      # 쓰는 중인 임시 파일
            continue
        partition = next((p[5:] for p in rel.parts if p.startswith('date=')), None)
        if days is None or partition is None or partition in days:
            found.append(path)
    return found


def upload(client, bucket, root, paths):
    """파일을 올린다. (올린 수, 건너뛴 수, 올린 바이트)를 돌려준다."""
    sent = skipped = size = 0
    for path in paths:
        key = f'{PREFIX}/{Path(path).relative_to(root).as_posix()}'
        digest = sha256(path)
        try:
            head = client.head_object(Bucket=bucket, Key=key)
            if head.get('Metadata', {}).get('sha256') == digest:
                skipped += 1
                continue
        except client.exceptions.ClientError as error:
            if error.response.get('Error', {}).get('Code') not in ('404', 'NoSuchKey', 'NotFound'):
                raise
        client.upload_file(str(path), bucket, key, ExtraArgs={'Metadata': {'sha256': digest}})
        sent += 1
        size += Path(path).stat().st_size
        print(f'uploaded s3://{bucket}/{key}', flush=True)
    return sent, skipped, size


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--date', nargs='+', help='운행일 YYYY-MM-DD (여러 개 가능)')
    group.add_argument('--all', action='store_true', help='보관 폴더 전체')
    parser.add_argument('--root', default=os.environ.get('YEOYU_ARCHIVE', str(DEFAULT_ROOT)))
    parser.add_argument('--bucket', default=os.environ.get('YEOYU_S3_BUCKET'))
    args = parser.parse_args()
    if not args.bucket:
        parser.error('버킷이 없습니다: YEOYU_S3_BUCKET 환경 변수나 --bucket')

    import boto3
    client = boto3.client('s3', region_name=os.environ.get('AWS_DEFAULT_REGION', 'ap-northeast-2'))
    paths = files_for(args.root, None if args.all else set(args.date))
    sent, skipped, size = upload(client, args.bucket, args.root, paths)
    print(f'upload_s3 bucket={args.bucket} files={len(paths)} uploaded={sent} skipped={skipped} '
          f'bytes={size}', flush=True)


if __name__ == '__main__':
    main()
