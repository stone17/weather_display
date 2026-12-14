"""FastAPI application: web UI pages, image endpoints for the ESP32 and the JSON API."""
from contextlib import asynccontextmanager
import logging
import os

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.services import APP_DIR, AppServices  # also puts backend/ on sys.path
from app.api_routes import router as api_router
from app.view_models import build_page_context
from photo_library import PhotoError

logger = logging.getLogger("app")
NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}


def create_app(paths=None) -> FastAPI:
    svc = AppServices(paths)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info(f"Project root: {svc.paths['project_root']} | config: {svc.config.base_path} | "
                    f"user config: {svc.config.local_path}")
        svc.start()
        yield
        svc.stop()

    app = FastAPI(lifespan=lifespan, title="E-Paper Display Studio")
    app.state.services = svc
    app.mount("/static", StaticFiles(directory=os.path.join(APP_DIR, "static")), name="static")
    app.include_router(api_router)
    templates = Jinja2Templates(directory=os.path.join(APP_DIR, "templates"))

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request):
        svc.config.reload()
        return templates.TemplateResponse(request=request, name="index.html", context=build_page_context(svc))

    @app.get("/image")
    async def get_image():
        """Final dithered image for the ESP32 (PNG or BMP depending on the output format)."""
        path = svc.dithered_path()
        if path:
            return FileResponse(path, headers=NO_CACHE)
        return Response("No image generated yet.", status_code=404, media_type="text/plain")

    @app.get("/image/source")
    async def get_source_image():
        path = svc.source_path()
        if path:
            return FileResponse(path, headers=NO_CACHE)
        return Response("No source image yet.", status_code=404, media_type="text/plain")

    @app.get("/image/dithered")
    async def get_dithered_image():
        return await get_image()

    @app.get("/photos/{filename}")
    async def get_photo(filename: str):
        try:
            return FileResponse(svc.photos.resolve(filename), headers={"Cache-Control": "max-age=3600"})
        except PhotoError as e:
            return Response(str(e), status_code=404, media_type="text/plain")

    @app.post("/trigger_now")
    async def trigger_now():
        """Legacy endpoint (Home Assistant automations): run an update, then go back to the UI."""
        await svc.run_update("trigger_now")
        return RedirectResponse("/", status_code=303)

    return app


app = create_app()
