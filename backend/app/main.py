from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config, db
from .routers.api import router
from .services.jobs import manager


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db.init_db()
    manager.start()
    yield


app = FastAPI(title="Local AI Video Editor", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173",
                   "http://localhost:8765", "http://127.0.0.1:8765"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
config.ensure_dirs()
app.mount("/media", StaticFiles(directory=str(config.PROJECTS_DIR)), name="media")

if config.FRONTEND_DIST.exists():
    assets = config.FRONTEND_DIST / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/")
    def index():
        return FileResponse(config.FRONTEND_DIST / "index.html")

    @app.get("/favicon.svg")
    def favicon():
        path = config.FRONTEND_DIST / "favicon.svg"
        if path.exists():
            return FileResponse(path)
        return FileResponse(config.FRONTEND_DIST / "index.html")
