#!/usr/bin/env python3
"""
Загружает тайлы из локальной папки в Redis. Настройки из .env (см. .env.example).
Ключи в Redis: {REDIS_KEY_PREFIX}:z:x:y (значение — бинарный PNG). Пример: tiles:5:10:15
"""

import os
import argparse
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _redis_key(prefix: str, z: int, x: int, y: int) -> str:
    if prefix:
        return f"{prefix}:{z}:{x}:{y}"
    return f"{z}:{x}:{y}"


def main():
    default_input = os.environ.get("TILES_DIR", "./tiles")
    parser = argparse.ArgumentParser(description="Загрузка тайлов в Redis (настройки из .env)")
    parser.add_argument("--input", type=Path, default=Path(default_input), help="Папка с тайлами (по умолчанию TILES_DIR)")
    parser.add_argument("--prefix", default=None, help="Переопределить REDIS_KEY_PREFIX")
    args = parser.parse_args()

    redis_url = (os.environ.get("REDIS_URL") or "").strip()
    redis_host = (os.environ.get("REDIS_HOST") or "").strip()
    redis_port = os.environ.get("REDIS_PORT", "6379")
    redis_password = (os.environ.get("REDIS_PASSWORD") or "").strip()
    redis_db = os.environ.get("REDIS_DB", "0")
    key_prefix = (args.prefix or os.environ.get("REDIS_KEY_PREFIX") or "tiles").strip()

    if not redis_url and not redis_host:
        print("Задайте REDIS_URL или REDIS_HOST (и при необходимости REDIS_PORT, REDIS_PASSWORD, REDIS_DB)")
        return 1

    if not args.input.exists():
        print(f"Папка не найдена: {args.input}")
        return 1

    try:
        import redis
    except ImportError:
        print("Установите redis: pip install redis")
        return 1

    if redis_url:
        r = redis.from_url(redis_url, decode_responses=False)
    else:
        r = redis.Redis(
            host=redis_host,
            port=int(redis_port),
            password=redis_password or None,
            db=int(redis_db),
            decode_responses=False,
        )

    pngs = list(args.input.rglob("*.png"))
    if not pngs:
        print(f"Нет PNG в {args.input}")
        return 1

    uploaded = 0
    for path in pngs:
        rel = path.relative_to(args.input)
        # rel = 5/10/15.png -> parts = [5, 10, 15]
        parts = rel.parts
        if len(parts) != 3 or not parts[2].endswith(".png"):
            print(f"Пропуск (ожидается z/x/y.png): {rel}")
            continue
        try:
            z, x = int(parts[0]), int(parts[1])
            y = int(parts[2].replace(".png", ""))
        except ValueError:
            print(f"Пропуск (не числа): {rel}")
            continue
        key = _redis_key(key_prefix, z, x, y)
        data = path.read_bytes()
        r.set(key, data)
        uploaded += 1
        if uploaded % 100 == 0:
            print(f"Загружено {uploaded}/{len(pngs)}")

    print(f"Готово. Загружено {uploaded} тайлов в Redis (ключи {key_prefix}:z:x:y)")
    return 0


if __name__ == "__main__":
    exit(main())
