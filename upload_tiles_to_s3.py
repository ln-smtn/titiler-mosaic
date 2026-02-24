#!/usr/bin/env python3
"""
Загружает тайлы из локальной папки в S3. Все пути и настройки S3 — из переменных окружения (см. .env.example).
Структура в S3: bucket/prefix/z/x/y.png
"""

import argparse
import os
from pathlib import Path

import boto3
from botocore.config import Config

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def main():
    default_input = os.environ.get("TILES_DIR", "./tiles")
    parser = argparse.ArgumentParser(description="Загрузка тайлов в S3 (настройки из .env или env)")
    parser.add_argument("--input", type=Path, default=Path(default_input), help="Папка с тайлами (по умолчанию из TILES_DIR)")
    parser.add_argument("--endpoint", default=None, help="Переопределить S3_ENDPOINT_URL")
    parser.add_argument("--bucket", default=None, help="Переопределить S3_BUCKET")
    parser.add_argument("--prefix", default=None, help="Переопределить S3_PREFIX")
    args = parser.parse_args()

    endpoint = (args.endpoint or os.environ.get("S3_ENDPOINT_URL") or "").strip()
    bucket = (args.bucket or os.environ.get("S3_BUCKET") or "").strip()
    prefix = (args.prefix or os.environ.get("S3_PREFIX") or "").strip().strip("/")
    access_key = (os.environ.get("S3_ACCESS_KEY") or os.environ.get("AWS_ACCESS_KEY_ID") or "").strip()
    secret_key = (os.environ.get("S3_SECRET_KEY") or os.environ.get("AWS_SECRET_ACCESS_KEY") or "").strip()

    if not endpoint or not bucket:
        print("Задайте в env: S3_ENDPOINT_URL, S3_BUCKET (и при необходимости S3_PREFIX)")
        return 1
    if not access_key or not secret_key:
        print("Задайте S3_ACCESS_KEY и S3_SECRET_KEY (или AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY)")
        return 1

    if not args.input.exists():
        print(f"Папка не найдена: {args.input}")
        return 1

    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(signature_version="s3v4"),
        region_name="us-east-1",
    )

    pngs = list(args.input.rglob("*.png"))
    if not pngs:
        print(f"Нет PNG в {args.input}")
        return 1

    uploaded = 0
    for path in pngs:
        rel = path.relative_to(args.input)
        # rel = 5/10/15.png -> key = test_tiles/5/10/15.png
        key = f"{prefix}/{rel.as_posix()}" if prefix else rel.as_posix()
        try:
            client.upload_file(str(path), bucket, key, ExtraArgs={"ContentType": "image/png"})
            uploaded += 1
            if uploaded % 100 == 0:
                print(f"Загружено {uploaded}/{len(pngs)}")
        except Exception as e:
            print(f"Ошибка {path} -> s3://{bucket}/{key}: {e}")
            return 1

    print(f"Готово. Загружено {uploaded} тайлов в s3://{bucket}/{prefix}/")
    return 0


if __name__ == "__main__":
    exit(main())

