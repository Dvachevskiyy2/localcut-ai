from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import config  # noqa: E402
from app.main import app  # noqa: E402


def main() -> None:
    import uvicorn

    reload = "--reload" in sys.argv
    uvicorn.run(
        "app.main:app",
        host=config.HOST,
        port=config.PORT,
        reload=reload,
        log_level=os.environ.get("AIVE_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    main()
