"""JSON API used by the web UI. Errors are returned with a non-2xx status and an `error` message."""
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile  # request.form() yields Starlette's class, not FastAPI's subclass

from config_form_parser import HardwareSection
from photo_library import PhotoError

logger = logging.getLogger("app.api")
router = APIRouter(prefix="/api")


def services(request: Request):
    return request.app.state.services


def error(message, status=400, **extra):
    return JSONResponse({"success": False, "error": message, **extra}, status_code=status)


async def form_to_dict(request: Request):
    """Multi-value fields (checkbox groups) become lists; uploads are dropped."""
    form = await request.form()
    data = {}
    for key in form.keys():
        values = [v for v in form.getlist(key) if not isinstance(v, UploadFile)]
        if values:
            data[key] = values if len(values) > 1 or key.endswith(("_details", "_display_details")) or key.startswith("supp_params_") else values[0]
    return data


# --- status & display ---
@router.get("/status")
async def get_status(request: Request):
    return services(request).status()


@router.post("/display/refresh")
async def refresh_display(request: Request, force: bool = False):
    svc = services(request)
    result = await svc.run_update("web UI", force_refresh=force)
    payload = {**result, "status": svc.status()}
    if result["success"]:
        return payload
    payload["error"] = result["message"]
    payload["recent_errors"] = svc.logs.entries(levels=["ERROR", "CRITICAL"], limit=5)
    return JSONResponse(payload, status_code=502)


@router.post("/dither")
async def apply_dither(request: Request):
    svc = services(request)
    form = await form_to_dict(request)
    method = form.get("method") or svc.config.data.get("dithering_method", "floyd_steinberg")
    if method not in HardwareSection.DITHER_METHODS:
        return error(f"Unknown dithering method '{method}'.")
    try:
        saturation = float(form.get("saturation_boost", svc.config.data.get("saturation_boost", 1.5)))
    except (TypeError, ValueError):
        return error("Saturation must be a number.")
    if not 0 <= saturation <= 4:
        return error("Saturation must be between 0 and 4.")
    success, message = await svc.orchestrator().reprocess_dither(method, saturation)
    if not success:
        return error(message, 409)
    try:
        svc.config.save_local({"dithering_method": method, "saturation_boost": saturation})
    except OSError as e:
        return error(f"Dither applied but settings could not be saved: {e}", 500)
    return {"success": True, "message": message, "status": svc.status()}


# --- settings ---
@router.post("/settings")
async def save_settings(request: Request):
    svc = services(request)
    form = await form_to_dict(request)
    before = svc.config.snapshot()
    try:
        warnings = svc.config.update_from_form(form)
    except OSError as e:
        return error(f"Settings could not be saved: {e}", 500)
    changed = svc.changed_keys(before, svc.config.data)
    svc.note_settings_change(changed)
    svc.apply_settings(changed)
    return {"success": True, "message": "Settings saved", "warnings": warnings, "status": svc.status()}


@router.get("/cities")
async def search_cities(request: Request, q: str = ""):
    query = q.strip()
    if len(query) < 2:
        return error("Enter at least two characters to search.")
    results, err = await services(request).search_cities(query)
    if err:
        return error(err, 502)
    keys = ("name", "country", "admin1", "latitude", "longitude", "timezone")
    return {"success": True, "results": [{k: r.get(k) for k in keys} for r in results]}


# --- photos ---
@router.get("/photos")
async def list_photos(request: Request):
    return {"success": True, "photos": services(request).photos.list()}


@router.post("/photos")
async def upload_photos(request: Request):
    svc = services(request)
    form = await request.form()
    saved, rejected = [], []
    for item in form.getlist("files"):
        if not isinstance(item, UploadFile) or not item.filename:
            continue
        try:
            saved.append(svc.photos.save(item.filename, await item.read()))
        except PhotoError as e:
            logger.warning(f"Upload rejected: {e}")
            rejected.append({"name": item.filename, "reason": str(e)})
        except OSError as e:
            logger.error(f"Could not store {item.filename}: {e}")
            rejected.append({"name": item.filename, "reason": f"Could not store file: {e}"})
    status = 200 if saved or not rejected else 400
    return JSONResponse({"success": bool(saved), "saved": saved, "rejected": rejected,
                         "photos": svc.photos.list()}, status_code=status)


@router.post("/photos/{filename}/display")
async def display_photo(request: Request, filename: str):
    svc = services(request)
    try:
        svc.photos.resolve(filename)
    except PhotoError as e:
        return error(str(e), 404)
    result = await svc.run_update("photo", specific_photo=filename)
    if not result["success"]:
        return error(result["message"], 502)
    return {**result, "status": svc.status()}


@router.delete("/photos/{filename}")
async def delete_photo(request: Request, filename: str):
    svc = services(request)
    try:
        svc.photos.delete(filename)
    except PhotoError as e:
        return error(str(e), 404)
    except OSError as e:
        return error(f"Could not delete {filename}: {e}", 500)
    return {"success": True, "photos": svc.photos.list()}


# --- logs ---
@router.get("/logs")
async def get_logs(request: Request, since: int = 0, level: str = ""):
    logs = services(request).logs
    levels = {"warning": ["WARNING", "ERROR", "CRITICAL"], "error": ["ERROR", "CRITICAL"]}.get(level.lower())
    entries = logs.entries(since_id=since, levels=levels)
    latest = logs.entries(limit=1)
    return {"entries": entries, "error_count": logs.error_count(), "latest_id": latest[0]["id"] if latest else since}


@router.delete("/logs")
async def clear_logs(request: Request):
    services(request).logs.clear()
    return {"success": True}
