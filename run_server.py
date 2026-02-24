#!/usr/bin/env python3
"""
 скрипт для запуска FastAPI сервера нарезки тайлов.
"""

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "cog_tiles_api:app",
        host="0.0.0.0",
        port=8000,
        reload=True,  # Автоперезагрузка при изменении кода
        log_level="info"
    )

