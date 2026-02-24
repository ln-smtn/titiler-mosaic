#!/usr/bin/env python3
"""
Сервис раздаёт тайлы. Всё настраивается переменными окружения.

  TILES_SOURCE=local   — тайлы из папки (TILES_DIR)
  TILES_SOURCE=s3      — тайлы из S3
  TILES_SOURCE=redis   — тайлы из Redis
  TILES_SOURCE=hybrid  — z <= TILES_ZOOM_REDIS_MAX из Redis, выше — из S3

GET /tiles/{z}/{x}/{y}.png — отдать тайл.
"""

from __future__ import annotations

import os
import logging
import traceback
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional
from uuid import uuid4

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from time import perf_counter

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# --- Конфиг  ---

TILES_DIR = Path(os.environ.get("TILES_DIR", "./tiles"))
TILES_SOURCE = (os.environ.get("TILES_SOURCE", "local") or "local").strip().lower()
if TILES_SOURCE not in ("local", "s3", "redis", "hybrid"):
    TILES_SOURCE = "local"
# В режиме hybrid: тайлы с z <= этого значения из Redis, остальные из S3
TILES_ZOOM_REDIS_MAX = int(os.environ.get("TILES_ZOOM_REDIS_MAX", "3"))

S3_ENDPOINT_URL = (os.environ.get("S3_ENDPOINT_URL") or "").strip()
S3_BUCKET = (os.environ.get("S3_BUCKET") or "").strip()
S3_PREFIX = (os.environ.get("S3_PREFIX") or "").strip().strip("/")
S3_ACCESS_KEY = (os.environ.get("S3_ACCESS_KEY") or os.environ.get("AWS_ACCESS_KEY_ID") or "").strip()
S3_SECRET_KEY = (os.environ.get("S3_SECRET_KEY") or os.environ.get("AWS_SECRET_ACCESS_KEY") or "").strip()

REDIS_URL = (os.environ.get("REDIS_URL") or "").strip()
REDIS_HOST = (os.environ.get("REDIS_HOST") or "").strip()
REDIS_PORT = os.environ.get("REDIS_PORT", "6379")
REDIS_PASSWORD = (os.environ.get("REDIS_PASSWORD") or "").strip()
REDIS_DB = os.environ.get("REDIS_DB", "0")
REDIS_KEY_PREFIX = (os.environ.get("REDIS_KEY_PREFIX") or "tiles").strip()

_s3_client = None
_redis_client = None


def _get_s3_client():
    global _s3_client
    if _s3_client is None:
        import boto3
        from botocore.config import Config
        _s3_client = boto3.client(
            "s3",
            endpoint_url=S3_ENDPOINT_URL,
            aws_access_key_id=S3_ACCESS_KEY,
            aws_secret_access_key=S3_SECRET_KEY,
            config=Config(signature_version="s3v4"),
            region_name="us-east-1",
        )
    return _s3_client


def _s3_key(z: int, x: int, y: int) -> str:
    part = f"{z}/{x}/{y}.png"
    return f"{S3_PREFIX}/{part}" if S3_PREFIX else part


# --- Раздача тайла: локально или из S3 ---

def _get_tile_local(z: int, x: int, y: int) -> Optional[Path]:
    path = TILES_DIR / str(z) / str(x) / f"{y}.png"
    return path if path.exists() else None


def _get_tile_s3(z: int, x: int, y: int) -> Optional[bytes]:
    if not S3_ACCESS_KEY or not S3_SECRET_KEY:
        return None
    try:
        client = _get_s3_client()
        key = _s3_key(z, x, y)
        resp = client.get_object(Bucket=S3_BUCKET, Key=key)
        return resp["Body"].read()
    except Exception:
        return None


def _get_redis_client():
    global _redis_client
    if _redis_client is None:
        import redis
        if REDIS_URL:
            _redis_client = redis.from_url(REDIS_URL, decode_responses=False)
        else:
            _redis_client = redis.Redis(
                host=REDIS_HOST,
                port=int(REDIS_PORT),
                password=REDIS_PASSWORD or None,
                db=int(REDIS_DB),
                decode_responses=False,
            )
    return _redis_client


def _redis_tile_key(z: int, x: int, y: int) -> str:
    return f"{REDIS_KEY_PREFIX}:{z}:{x}:{y}" if REDIS_KEY_PREFIX else f"{z}:{x}:{y}"


def _get_tile_redis(z: int, x: int, y: int) -> Optional[bytes]:
    if not REDIS_URL and not REDIS_HOST:
        return None
    try:
        r = _get_redis_client()
        key = _redis_tile_key(z, x, y)
        data = r.get(key)
        return data if data else None
    except Exception:
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    if TILES_SOURCE == "local":
        TILES_DIR.mkdir(parents=True, exist_ok=True)
        logger.info("Сервер запущен. Тайлы: local %s", TILES_DIR.absolute())
    elif TILES_SOURCE == "s3":
        if not all([S3_ENDPOINT_URL, S3_BUCKET, S3_ACCESS_KEY, S3_SECRET_KEY]):
            logger.warning("TILES_SOURCE=s3: задайте S3_ENDPOINT_URL, S3_BUCKET, S3_ACCESS_KEY, S3_SECRET_KEY")
        logger.info("Сервер запущен. Тайлы: s3 %s/%s", S3_ENDPOINT_URL or "(не задан)", f"{S3_BUCKET or '(не задан)'}/{S3_PREFIX or ''}")
    elif TILES_SOURCE == "hybrid":
        logger.info("Сервер запущен. Тайлы: hybrid — z<=%s из Redis, z>%s из S3", TILES_ZOOM_REDIS_MAX, TILES_ZOOM_REDIS_MAX)
    elif TILES_SOURCE == "redis":
        if not REDIS_URL and not REDIS_HOST:
            logger.warning("TILES_SOURCE=redis: задайте REDIS_URL или REDIS_HOST (и REDIS_PASSWORD, REDIS_DB)")
        logger.info("Сервер запущен. Тайлы: redis (ключи %s:z:x:y)", REDIS_KEY_PREFIX or "tiles")
    yield
    logger.info("Сервер остановлен")


app = FastAPI(title="COG Tiles (раздача)", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def log_and_catch(request: Request, call_next):
    req_id = request.headers.get("X-Request-Id", str(uuid4())[:8])
    t0 = perf_counter()
    try:
        response = await call_next(request)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[%s] %s\n%s", req_id, e, traceback.format_exc())
        return JSONResponse(status_code=500, content={"detail": "Внутренняя ошибка", "request_id": req_id})
    ms = (perf_counter() - t0) * 1000
    response.headers["X-Request-Id"] = req_id
    response.headers["X-Response-Time-ms"] = f"{ms:.0f}"
    logger.info("[%s] %s %s %s %.0fms", req_id, request.method, request.url.path, response.status_code, ms)
    return response


@app.get("/")
def root():
    return {
        "service": "Tiles",
        "tiles_source": TILES_SOURCE,
        "tiles_info": "/tiles/info",
        "qgis_xyz_url": "http://localhost:8000/tiles/{z}/{x}/{y}.png",
    }


@app.get("/health")
def health():
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}


@app.get("/tiles/info")
def tiles_info():
    """Какие тайлы доступны и пример URL (для local — сканирует папку, для s3 — список ключей)."""
    if TILES_SOURCE == "local":
        root = TILES_DIR
        if not root.exists():
            return {"tiles_source": "local", "error": f"Папка не найдена: {root}"}
        zooms = sorted(int(p.name) for p in root.iterdir() if p.is_dir() and p.name.isdigit())
        if not zooms:
            return {"tiles_source": "local", "error": "Нет подпапок с зумами", "path": str(root)}
        z = zooms[0]
        z_path = root / str(z)
        xs = sorted(int(p.name) for p in z_path.iterdir() if p.is_dir() and p.name.isdigit())
        if not xs:
            return {"tiles_source": "local", "error": f"Нет тайлов для зума {z}"}
        x = xs[len(xs) // 2]
        y_path = z_path / str(x)
        ys = [int(p.stem) for p in y_path.glob("*.png")]
        if not ys:
            return {"tiles_source": "local", "error": f"Нет PNG в {y_path}"}
        y = ys[len(ys) // 2]
        return {
            "tiles_source": "local",
            "tiles_dir": str(root.absolute()),
            "available_zooms": zooms,
            "use_zoom_in_qgis": z,
            "sample_url": f"http://localhost:8000/tiles/{z}/{x}/{y}.png",
        }

    if TILES_SOURCE == "hybrid":
        return {
            "tiles_source": "hybrid",
            "zoom_redis_max": TILES_ZOOM_REDIS_MAX,
            "description": f"z <= {TILES_ZOOM_REDIS_MAX} из Redis, z > {TILES_ZOOM_REDIS_MAX} из S3",
            "qgis_xyz_url": "http://localhost:8000/tiles/{z}/{x}/{y}.png",
        }

    if TILES_SOURCE == "s3":
        if not S3_ACCESS_KEY or not S3_SECRET_KEY:
            return {"tiles_source": "s3", "error": "Задайте S3_ACCESS_KEY и S3_SECRET_KEY"}
        try:
            client = _get_s3_client()
            prefix = f"{S3_PREFIX}/" if S3_PREFIX else ""
            paginator = client.get_paginator("list_objects_v2")
            zooms = set()
            sample = None
            for page in paginator.paginate(Bucket=S3_BUCKET, Prefix=prefix, MaxKeys=500):
                for obj in page.get("Contents") or []:
                    key = obj["Key"]
                    parts = key.rstrip("/").split("/")
                    if S3_PREFIX:
                        parts = parts[1:]
                    if len(parts) >= 3 and parts[-1].endswith(".png"):
                        try:
                            zooms.add(int(parts[0]))
                            if sample is None:
                                sample = (int(parts[0]), int(parts[1]), int(parts[2].replace(".png", "")))
                        except (ValueError, IndexError):
                            pass
                if sample and zooms:
                    break
            if not zooms:
                return {"tiles_source": "s3", "error": f"Нет объектов в s3://{S3_BUCKET}/{S3_PREFIX or ''}"}
            z = sorted(zooms)[0]
            sz, sx, sy = sample if sample else (z, 0, 0)
            return {
                "tiles_source": "s3",
                "s3_bucket": S3_BUCKET,
                "s3_prefix": S3_PREFIX,
                "available_zooms": sorted(zooms),
                "use_zoom_in_qgis": z,
                "sample_url": f"http://localhost:8000/tiles/{sz}/{sx}/{sy}.png",
            }
        except Exception as e:
            logger.exception("tiles_info s3")
            return {"tiles_source": "s3", "error": str(e)}

    # Redis
    if not REDIS_URL and not REDIS_HOST:
        return {"tiles_source": "redis", "error": "Задайте REDIS_URL или REDIS_HOST"}
    try:
        r = _get_redis_client()
        pattern = f"{REDIS_KEY_PREFIX}:*" if REDIS_KEY_PREFIX else "*:*:*"
        zooms = set()
        sample = None
        for key in r.scan_iter(match=pattern, count=500):
            if isinstance(key, bytes):
                key = key.decode("utf-8", errors="ignore")
            parts = key.split(":")
            if REDIS_KEY_PREFIX and len(parts) == 4:
                _, zs, xs, ys = parts
            elif not REDIS_KEY_PREFIX and len(parts) == 3:
                zs, xs, ys = parts
            else:
                continue
            try:
                z, x, y = int(zs), int(xs), int(ys)
                zooms.add(z)
                if sample is None:
                    sample = (z, x, y)
            except ValueError:
                continue
            if sample and zooms:
                break
        if not zooms:
            return {"tiles_source": "redis", "error": f"Нет ключей в Redis (шаблон {pattern})"}
        z = sorted(zooms)[0]
        sz, sx, sy = sample if sample else (z, 0, 0)
        return {
            "tiles_source": "redis",
            "redis_key_prefix": REDIS_KEY_PREFIX or "(нет)",
            "available_zooms": sorted(zooms),
            "use_zoom_in_qgis": z,
            "sample_url": f"http://localhost:8000/tiles/{sz}/{sx}/{sy}.png",
        }
    except Exception as e:
        logger.exception("tiles_info redis")
        return {"tiles_source": "redis", "error": str(e)}


def _get_tile_by_source(z: int, x: int, y: int) -> Optional[bytes]:
    """Выбор источника по TILES_SOURCE и (в hybrid) по зуму. Возвращает bytes или None."""
    if TILES_SOURCE == "hybrid":
        if z <= TILES_ZOOM_REDIS_MAX:
            return _get_tile_redis(z, x, y)
        return _get_tile_s3(z, x, y)
    if TILES_SOURCE == "s3":
        return _get_tile_s3(z, x, y)
    if TILES_SOURCE == "redis":
        return _get_tile_redis(z, x, y)
    return None


@app.get("/tiles/{z:int}/{x:int}/{y:int}.png")
@app.get("/tiles/{z:int}/{x:int}/{y:int}")
def get_tile(z: int, x: int, y: int):
    """Отдать тайл. В режиме hybrid: z <= TILES_ZOOM_REDIS_MAX — Redis, иначе S3."""
    if TILES_SOURCE == "local":
        path = _get_tile_local(z, x, y)
        if path is None:
            raise HTTPException(404, detail=f"Тайл {z}/{x}/{y} не найден")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

    body = _get_tile_by_source(z, x, y)
    if body is None:
        raise HTTPException(404, detail=f"Тайл {z}/{x}/{y} не найден")
    return Response(content=body, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("cog_tiles_api:app", host="0.0.0.0", port=8000, reload=True, log_level="info")
