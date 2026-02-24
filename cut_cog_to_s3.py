#!/usr/bin/env python3
"""
Нарезка одного COG на тайлы WebMercator и сохранение сразу в S3 (без локальной папки).
Снижает нагрузку на titiler: статика лежит в S3, сервер только раздаёт.

Настройки S3 из .env: S3_ENDPOINT_URL, S3_BUCKET, S3_PREFIX, S3_ACCESS_KEY, S3_SECRET_KEY.
Структура в S3: bucket/prefix/z/x/y.png
"""

from __future__ import annotations

import argparse
import io
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import morecantile
from PIL import Image
from rio_tiler.io import COGReader
from rio_tiler.errors import TileOutsideBounds

DEFAULT_COG_URL = (
    "http://10.110.1.200:44005/v3/storages/global/files/registered/"
    "smrn_cov/smrn_coverage_temperatre_lst/L3/2025/11/15/"
    "SMRN.COVERAGE_TEMPERATURE_LST.2025-11-15T0000.L3.3857/"
    "SMRN.COVERAGE.TEMPERATURE.2025-11-15T000000.L3.3857.LST.RGB.tif"
)


def _tile_to_png_bytes(reader: COGReader, x: int, y: int, z: int) -> bytes | None:
    """Вырезать тайл и вернуть PNG в байтах."""
    try:
        data = reader.tile(x, y, z, tilesize=256)
    except TileOutsideBounds:
        return None
    try:
        img = data.as_image()
    except AttributeError:
        raw = data.render()
        img = Image.open(io.BytesIO(raw)) if isinstance(raw, bytes) else raw
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def run(cog_url: str, zoom: int, s3_prefix: str, s3_client, bucket: str) -> int:
    tms = morecantile.tms.get("WebMercatorQuad")
    uploaded = 0
    print(f"Открываю COG: {cog_url}")
    with COGReader(cog_url, tms=tms) as reader:
        info = reader.info()
        crs_str = str(info.crs or "")
        if "3857" in crs_str:
            bbox = reader.bounds
        else:
            bounds_geo = reader.get_geographic_bounds(crs=info.crs) if info.crs else reader.bounds
            bbox = tms.xy_bbox_from_geographic(*bounds_geo)
        tiles = list(tms.tiles(*bbox, zooms=zoom))
        print(f"Найдено {len(tiles)} тайлов на уровне {zoom}")
        for tile in tiles:
            png_bytes = _tile_to_png_bytes(reader, tile.x, tile.y, tile.z)
            if png_bytes is None:
                continue
            key = f"{s3_prefix}/{tile.z}/{tile.x}/{tile.y}.png" if s3_prefix else f"{tile.z}/{tile.x}/{tile.y}.png"
            s3_client.put_object(
                Bucket=bucket,
                Key=key,
                Body=png_bytes,
                ContentType="image/png",
            )
            uploaded += 1
            if uploaded % 50 == 0:
                print(f"Загружено в S3: {uploaded}/{len(tiles)}")
    return uploaded


def main() -> int:
    parser = argparse.ArgumentParser(description="Нарезка COG в тайлы и загрузка сразу в S3")
    parser.add_argument("--cog-url", default=DEFAULT_COG_URL, help="URL или путь к COG")
    parser.add_argument("--zoom", type=int, default=5, help="Уровень зума (по умолчанию 5)")
    parser.add_argument("--prefix", default=None, help="Префикс в S3 (по умолчанию из S3_PREFIX)")
    args = parser.parse_args()

    endpoint = (os.environ.get("S3_ENDPOINT_URL") or "").strip()
    bucket = (os.environ.get("S3_BUCKET") or "").strip()
    prefix = (args.prefix or os.environ.get("S3_PREFIX") or "").strip().strip("/")
    access_key = (os.environ.get("S3_ACCESS_KEY") or os.environ.get("AWS_ACCESS_KEY_ID") or "").strip()
    secret_key = (os.environ.get("S3_SECRET_KEY") or os.environ.get("AWS_SECRET_ACCESS_KEY") or "").strip()

    if not endpoint or not bucket:
        print("Задайте в .env: S3_ENDPOINT_URL, S3_BUCKET")
        return 1
    if not access_key or not secret_key:
        print("Задайте в .env: S3_ACCESS_KEY, S3_SECRET_KEY")
        return 1

    import boto3
    from botocore.config import Config
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(signature_version="s3v4"),
        region_name="us-east-1",
    )

    n = run(args.cog_url, args.zoom, prefix, client, bucket)
    print(f"Готово. Загружено {n} тайлов в s3://{bucket}/{prefix or ''}")
    return 0


if __name__ == "__main__":
    exit(main())
