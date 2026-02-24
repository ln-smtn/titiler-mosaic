#!/usr/bin/env python3
"""
Скрипт для нарезки одного COG-файла на тайлы WebMercator (зум 5 по умолчанию).
Сохраняет тайлы локально в структуру {output}/{z}/{x}/{y}.png

Индексы тайлов (x, y, z) совпадают с клиентом:
1. Используется одна и та же TMS (Tile Matrix Set) - WebMercatorQuad из morecantile
2. TMS явно передается в COGReader при создании и при вызове tile()
3. morecantile и rio-tiler используют одинаковую логику расчета координат тайлов
   согласно стандарту OGC Two Dimensional Tile Matrix Set (17-083r4)


"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import morecantile
from morecantile import Tile
from rio_tiler.io import COGReader
from rio_tiler.errors import TileOutsideBounds
from PIL import Image
import io

DEFAULT_COG_URL = (
    "http://10.110.1.200:44005/v3/storages/global/files/registered/"
    "smrn_cov/smrn_coverage_temperatre_lst/L3/2025/11/15/"
    "SMRN.COVERAGE_TEMPERATURE_LST.2025-11-15T0000.L3.3857/"
    "SMRN.COVERAGE.TEMPERATURE.2025-11-15T000000.L3.3857.LST.RGB.tif"
)


@dataclass
class CogTileTask:
    tile: Tile
    path: Path


class SimpleCogTiler:
    """Класс для нарезки COG в тайлы OGC WebMercator."""

    def __init__(self, cog_url: str, output_dir: Path, zoom: int) -> None:
        self.cog_url = cog_url
        self.output_dir = output_dir
        self.zoom = zoom
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.tms = morecantile.tms.get("WebMercatorQuad")

    def _iter_tiles(self, reader: COGReader) -> Iterable[CogTileTask]:
        # Получаем информацию о COG
        info = reader.info()
        # Получаем bounds в CRS файла
        bounds_native = reader.bounds  # (minx, miny, maxx, maxy) в CRS файла
        
        # Если файл уже в WebMercator (EPSG:3857), используем bounds напрямую
        crs_str = str(info.crs) if info.crs else ""
        if "3857" in crs_str:
            bbox = bounds_native
        else:
            # Преобразуем в географические координаты (WGS84), затем в WebMercator
            # Используем метод get_geographic_bounds с указанием CRS
            if info.crs:
                bounds_geo = reader.get_geographic_bounds(crs=info.crs)
            else:
                # Если CRS не указан, предполагаем WGS84
                bounds_geo = bounds_native
            bbox = self.tms.xy_bbox_from_geographic(*bounds_geo)
        for tile in self.tms.tiles(*bbox, zooms=self.zoom):
            tile_dir = self.output_dir / str(tile.z) / str(tile.x)
            tile_dir.mkdir(parents=True, exist_ok=True)
            yield CogTileTask(tile=tile, path=tile_dir / f"{tile.y}.png")

    def run(self) -> None:
        print(f"Открываю COG: {self.cog_url}")
        with COGReader(self.cog_url, tms=self.tms) as reader:
            tasks = list(self._iter_tiles(reader))
            print(f"Найдено {len(tasks)} тайлов на уровне {self.zoom}")
            processed = 0
            for task in tasks:
                try:
                    
                    data = reader.tile(task.tile.x, task.tile.y, task.tile.z, tilesize=256)
                except TileOutsideBounds:
                    # Пропускаем тайлы, которые частично попадают вне данных
                    continue

                # Получаем PIL Image из ImageData
                # Используем as_image() если доступен, иначе render() и преобразуем
                try:
                    img = data.as_image()
                except AttributeError:
            
                    img_data = data.render()
                    if isinstance(img_data, bytes):
                        img = Image.open(io.BytesIO(img_data))
                    else:
                        img = img_data
                img.save(task.path, format="PNG")
                processed += 1
                if processed % 50 == 0:
                    print(f"Сохранено {processed}/{len(tasks)} тайлов")
        print(f"Готово! Сохранено {processed} тайлов в {self.output_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Нарезка COG-файла на тайлы WebMercator (zoom=5)."
    )
    parser.add_argument(
        "--cog-url",
        default=DEFAULT_COG_URL,
        help="HTTP(S) или файловый путь к COG-файлу (по умолчанию: стандартный SMRN COG).",
    )
    parser.add_argument(
        "--zoom",
        type=int,
        default=5,
        help="Уровень масштабирования (по умолчанию: 5).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("./tiles"),
        help="Каталог для локального сохранения тайлов.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    tiler = SimpleCogTiler(
        cog_url=args.cog_url,
        output_dir=args.output,
        zoom=args.zoom,
    )
    tiler.run()


if __name__ == "__main__":
    main()


