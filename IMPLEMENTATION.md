# Project Audit & Implementation Plan (`IMPLEMENTATION.md`)

## 1. Executive Summary

This document captures a full-stack audit of the **ESP32 E-Paper Weather Display & Photo Frame** repository (`app/`, `backend/`, `config/`, `esp32fw/`, `test/`, and deployment configs), with particular focus on **why the Web UI/UX feels disjointed** and how to align the codebase with the architectural and design standards defined in `agent.md`.

### Key Takeaways
1. **UI/UX Disconnects & Feedback Failures:**
   - Everything (3-tab settings card, detached photo uploader, dual preview, 50+ input graph editor, and system logs) is crammed onto a single two-column Bootstrap page rather than using the lean, mobile-responsive **left expandable navigation sidebar** and **persistent error toast** pattern specified in `agent.md`.
   - **False positive status feedback:** Clicking **Force Update** (`POST /trigger_now`) follows a `303` redirect to `GET /`, discards the server response, and **always displays a green `Updated` badge** even when weather fetching or rendering completely fails.
   - **Broken in-browser System Logs:** `MemoryLogHandler` (`app/main.py:45-57`) only attaches to the `"WeatherDocker"` logger, while `WeatherService`, `DisplayManager`, `ConfigManager`, `PhotoFrame`, and all weather providers log to separate loggers or `print()`. Provider HTTP errors and config warnings never reach the UI log viewer.
   - **Permanent false warning:** `layout.html:60-62` renders `⚠️ MQTT Offline` whenever `mqtt_status` is `False`, even when MQTT is disabled (`enable_mqtt: false`).
   - **Auto-save footguns:** `index.html:199` binds `triggerAutoSave()` to *every* `<input>` and `<select>` on the page at initial load—including the City Search query input, the Quick Dither Test selector, and the file uploader—while *missing* dynamically added Supplemental Providers and their delete (`X`) buttons. Auto-saving settings also leaves the preview images stale without any visual "Needs Refresh" indicator.
2. **Silent Form-to-Config Data Corruption (`ConfigManager`):**
   - Several UI controls either **do not persist** (`std_leg_enabled`, `std_leg_frame`), **leak raw form keys** to `config.local.yaml` (`y_axis_tick_bins`, `city_name`, `graph_series`), or **silently overwrite base `config.yaml` settings** on the very first auto-save (`openweathermap` overwritten to `smhi` due to `"owm"` ID mismatch; `bold` axis tick weights overwritten to `'normal'`; `Temp. (C)` axis label lost after hiding; `wind_gust` line + `lightgreen` fill band collapsed into a single mutated entry).
3. **Backend, Rendering & Hardware Bugs:**
   - **Hourly `Pressure` never renders** (`weather_data_parser.py:289-301` omits `pressure` from parsed hourly dicts).
   - **Daily `AQI` (`aqi_pm25`) never renders** (`image_generator.py:772-798` has no branch for `'aqi_pm25'`).
   - **Graph `X-Grid` checkbox does nothing** (`image_generator.py:524` hardcodes `grid(True, ...)`).
   - **Weather cache ignores coordinate & parameter changes** (`weather_provider_base.py:158,172-183` caches solely by provider name, serving the old city's weather after changing location).
   - **Default `config/config.yaml` fails out-of-the-box** (pairs Nordic-only `smhi` with London coordinates `51.5074, -0.1278` and passes placeholder `"YOUR_AQICN_TOKEN_HERE"` to AQICN).
   - **Spectra E6 6-color palette unused** (`PALETTE_SPECTRA_6_RGB` in `dither.py:27-34` is unused; Spectra E6 renders with 7-color ACeP Orange, which the ESP32 firmware maps to Red).

---

## 2. Audit Findings Catalogue

Findings are prioritized from **P0 (Critical / Broken Functionality)** to **P3 (Polish & Maintainability)**.

### 2.1 UI / UX & Frontend Architecture Findings

| ID | Priority | Location | Finding & UX Impact | Recommended Fix |
| :--- | :---: | :--- | :--- | :--- |
| **UX-01** | **P0** | `app/templates/layout.html:71-105`<br>`app/main.py:137-146, 241-244` | **Force Update always reports `"Updated"` even on failure.** `/trigger_now` mutates a global `flash_message` and returns `303 -> /`. `fetch()` follows the redirect, receives `200 OK` HTML, discards the body, and shows a green `Updated` badge. Neither the `Updated:` timestamp nor `System Logs` updates in the DOM. | Replace `/trigger_now` (or add `POST /api/display/refresh`) returning JSON `{success, message, last_update, logs}`. On failure, return HTTP `4xx/5xx` or `success: false` and trigger a persistent error toast (`UX-03`). |
| **UX-02** | **P0** | `app/templates/index.html:199-203`<br>`app/templates/partials/tab_weather.html:77, 105-126` | **Broken Auto-Save event binding.** `document.querySelectorAll('input, select, textarea')` attaches `triggerAutoSave` to `#inputCityName` (saving on every keystroke), `#liveDitherMethod` (overwriting quick-dither with the General tab's select value), and `#photoInput`. Meanwhile, dynamically added Supplemental Provider rows have **no** listeners, and clicking `X` (`remove()`) never triggers a save. | Scope auto-save strictly to `[data-autosave-form]` using **event delegation** (`form.addEventListener('change', ...)` and debounced `input` for range/text settings). Exclude search/upload/quick-test inputs, and explicitly trigger save when removing a dynamic list item. |
| **UX-03** | **P1** | `app/templates/layout.html:53-58`<br>`app/templates/index.html:255-267`<br>`agent.md:11` | **Missing persistent error toasts; reliance on `alert()` and vanishing badges.** `updateDither()` and `openCitySearch()` use blocking browser `alert()`, while auto-save failures show a brief badge with no error message. Violates `agent.md` (*"inform the user about errors in toast messages (they should not disappear by themselves but have a close x)"*). | Build a dedicated Toast component (`app/static/js/toast.js`): error/warning toasts stay pinned until dismissed via `×`; transient success/save state shows unobtrusively in the header status pill. |
| **UX-04** | **P1** | `app/templates/layout.html:60-62` | **False `⚠️ MQTT Offline` banner shown when MQTT is disabled.** `{% if not mqtt_status %}` triggers even when `enable_mqtt` is `False` (default), alarming every non-MQTT user. | Only warn when `config.get('enable_mqtt') and not mqtt_status`. Display connectivity states (MQTT / ESP Push / Auto-Scheduler) as compact header/dashboard status pills. |
| **UX-05** | **P1** | `app/templates/layout.html`<br>`app/templates/index.html`<br>`agent.md:5-10` | **Monolithic 2-column layout & poor information hierarchy.** Cramming General/Weather/Photos tabs, a detached Photo Manager card, dual previews, the huge Graph Editor, and System Logs onto one page creates severe visual overload and awkward scrolling on phones. Violates `agent.md` sidebar + mobile hamburger design. | Refactor into a **lean app shell** with a **left expandable sidebar** switching between focused views (**Dashboard & Preview**, **Weather & Forecast**, **Graph Studio**, **Photo Frame**, **Hardware & Connectivity**, **System Logs**), collapsing into an off-canvas drawer toggled by a top-right **3-bar (`☰`) button** on mobile. |
| **UX-06** | **P1** | `app/templates/index.html:36-76, 126-168` | **"Saved" vs. "Rendered" confusion (Stale Preview state).** When auto-save finishes (`Saved`), users expect the preview image to reflect their changes immediately, but image regeneration only occurs on `Force Update`. | Track a **Preview Dirty / Out-of-Date** banner/pill on the preview card whenever display-affecting settings change since the last render, with a one-click **Regenerate Preview** action (and optional "Auto-refresh preview" toggle). |
| **UX-07** | **P1** | `app/templates/partials/tab_weather.html:4-55, 157-251`<br>`app/templates/index.html:171-185`<br>`app/main.py:202` | **Misleading provider & forecast style conditional UI.**<br>1. `AQICN` appears in Primary `Provider` select (`app/main.py:202`) even though it has no hourly/temp data and always fails rendering.<br>2. Selecting `GOOGLE` hides `google_api_key` inside collapsed `Supplemental Keys`; selecting `OPEN-METEO` shows an empty settings box.<br>3. Switching `Daily Forecast Style` between `Classic` and `Strip` does not show/hide the respective Classic vs. Strip option sections. | 1. Remove `aqicn` from primary `providers`; keep it in `supplemental_providers` only.<br>2. Show `google_api_key` directly when `google` is primary, and show `"No API key required"` for `open-meteo`. Surface missing-credential badges when a primary or supplemental provider still has empty/`YOUR_*_HERE` keys.<br>3. Dynamically toggle Classic settings vs. Strip settings based on `daily_forecast_style`. |
| **UX-08** | **P1** | `app/templates/partials/tab_general.html:9-57`<br>`app/templates/index.html:53-74` | **Hardware & Dithering UX gaps.**<br>1. Duplicate `Dithering` dropdowns in General tab and Quick Dither bar go out of sync.<br>2. `Generic` profile has no `Width` / `Height` inputs (switching `Spectra E6 -> Generic` traps dimensions at `800×480`).<br>3. No UI warning when `Spectra E6` is paired with `PNG` output (reTerminal FW requires `BMP`).<br>4. Disabled `ESP Push` / `MQTT` sections don't collapse or disable child inputs. | 1. Sync `#liveDitherMethod` and `[name="dithering_method"]` (and persist `saturation_boost` during Quick Dither).<br>2. Show `display_width` & `display_height` inputs when `hardware_profile == 'generic'` (read-only badge for fixed profiles).<br>3. Show inline compatibility hint if `spectra_e6` + `png`.<br>4. Collapse/disable child fields when Push or MQTT switches are off. |
| **UX-09** | **P2** | `config/config.yaml:12-13`<br>`README.md:32` | **Missing Icon Pack UI controls.** `icon_provider_display` and `icon_provider_graph` (`openweathermap`, `google`, `meteomatics`) are supported in backend & README, but cannot be configured anywhere in the Web UI. | Add `Main/Daily Icon Pack` and `Graph Icon Pack` dropdowns in Weather / Graph settings. |
| **UX-10** | **P2** | `app/templates/partials/tab_photos.html`<br>`app/templates/partials/photo_manager.html` | **Fragmented Photo Frame UX.** Split across two cards because HTML `<form>` elements cannot nest; lacks thumbnails, drag-and-drop upload, delete confirmation, active-mode indicator (e.g., uploading photos while still in `Weather Station` mode), and async actions (every upload/show/delete reloads the whole page). | Consolidate into a dedicated **Photo Frame** view with thumbnail grid (`GET /photos/{filename}`), drag-and-drop multi-upload via `fetch`, instant "Display on E-Ink" button with toast feedback, and a banner if `display_mode != 'photo'`. |
| **UX-11** | **P2** | `app/templates/partials/tab_general.html:10-21`<br>`app/templates/**/*.html`<br>`agent.md:23-28` | **Malformed HTML grid & scattered inline JS/CSS.** `<h6>Image Processing</h6>` is placed directly inside `<div class="row">` without a column wrapper. JS is split across 4 templates (`layout.html`, `index.html`, `tab_weather.html`, `graph_settings.html`) with global variables and inline `onclick` handlers, violating `agent.md` (*"Separate Javascript and HTML into different files"*). | Fix Bootstrap grid markup; extract CSS to `app/static/css/app.css` and modular ES modules (`app.js`, `api.js`, `toast.js`, `settings.js`, `photos.js`, `logs.js`) mounted via `FastAPI.mount("/static", StaticFiles(...))`. |

---

### 2.2 Form-to-Config Data-Binding Findings (`ConfigManager`)

| ID | Priority | Location | Root Cause | Recommended Fix |
| :--- | :---: | :--- | :--- | :--- |
| **CFG-01** | **P0** | `app/main.py:202`<br>`config/config.yaml:29`<br>`app/templates/partials/tab_weather.html:5-7` | **Provider ID mismatch (`owm` vs `openweathermap`).** `app/main.py` passes `"owm"` in `providers`, while `config.yaml` uses `"openweathermap"`. If config has `"openweathermap"`, no `<option>` is `selected`, so the dropdown defaults to `"smhi"` and overwrites the user's provider on first auto-save. | Standardize canonical provider IDs (`openweathermap`, `open-meteo`, `smhi`, `metno`, `meteomatics`, `google`, `aqicn`) with human-readable labels (`OpenWeatherMap`, `MET Norway`, etc.) and normalize legacy `"owm"` alias on load. |
| **CFG-02** | **P0** | `backend/config_manager.py:248-255`<br>`app/templates/partials/graph_settings.html:235, 255` | **Standard Legend checkboxes ignored.** `std_leg_enabled` and `std_leg_frame` are never written to `std_leg['enabled']` / `std_leg['frame_on']` and leak to top-level `config.local.yaml`. | Parse `std_leg['enabled'] = bool(form_data.get('std_leg_enabled'))` and `std_leg['frame_on'] = bool(form_data.get('std_leg_frame'))`, and add both keys to `keys_to_clean`. |
| **CFG-03** | **P1** | `backend/config_manager.py:160, 173, 200-204, 237-238` | **Destructive form round-trip clobbers base `config.yaml` fields.**<br>1. `x_axis_tick_font_weight` & `y_axis_tick_font_weight` (`bold` in `config.yaml:95-96`) have no UI inputs and are overwritten with `'normal'`.<br>2. `data_occupancy_factor` resets to `0.8` (`series_{param}_occupancy` doesn't exist).<br>3. `axis_label` (`Temp. (C)`) is wiped to `""` when `*_hidden` is selected and has no UI input to restore.<br>4. Separate `fill_between_two_series` (`lightgreen` wind-to-gust band in `config.yaml:191-196`) is dropped and mutates `wind_gust` itself into `fill_between_two_series`, losing the dashed gust line. | 1. Preserve existing config values (`current_graph_cfg.get(...)`) whenever a field is not exposed in the form.<br>2. Expose `Axis Label` in series advanced settings.<br>3. Keep `wind_gust` as a line series and emit/update the companion `fill_between_two_series` entry cleanly when `From Wind` is selected. |
| **CFG-04** | **P1** | `config/config.yaml:6`<br>`backend/config_manager.py:59`<br>`backend/display_manager.py:20` | **Hardware key mismatch (`hardware` vs `hardware_profile`) & uncleaned form keys.** `config.yaml` defines `hardware: generic`, whereas backend/UI use `hardware_profile`. Additionally, `y_axis_tick_bins`, `city_name`, and `graph_series` leak as uncleaned keys into `config.local.yaml`. | Replace `hardware:` with `hardware_profile:` in `config.yaml` (with backward-compatible fallback in `ConfigManager.reload()`), map `y_axis_tick_bins` into `graph_24h_forecast_config`, and strip transient keys (`city_name`, `graph_series`) before `save_local()`. *(Note: `agent.md` refers to `user_config.yaml` while `README.md`/Docker use `config/config.local.yaml`; keep `config/config.local.yaml` as default or support `USER_CONFIG_PATH` so existing Docker setups don't break.)* |

---

### 2.3 Backend, Rendering, Caching & Firmware Findings

| ID | Priority | Location | Root Cause | Recommended Fix |
| :--- | :---: | :--- | :--- | :--- |
| **BE-01** | **P0** | `app/main.py:42-57`<br>`backend/**/*.py` | **System Logs panel disconnected from backend loggers.** `MemoryLogHandler` is added only to `logging.getLogger("WeatherDocker")`. `ConfigManager`, `DisplayManager`, `WeatherService`, `PhotoFrame`, and providers either use other logger names or `print()`, so actual errors never appear in the UI. | Attach `MemoryLogHandler` to the **root logger** (`logging.getLogger()`) with a formatter and secret-redacting filter (`SEC-01`), and replace `print()` calls across `backend/` with `logger.info` / `warning` / `error`. |
| **BE-02** | **P0** | `backend/weather_data_parser.py:289-301` | **Hourly `pressure` series omitted during parsing.** `_parse_hourly_forecast()` does not copy `pressure` from `HourlyDataPoint` into the parsed hourly dictionary, causing the `Pressure` graph series to silently plot nothing. | Add `'pressure': h_data.get('pressure') if is_dict else getattr(h_data, 'pressure', None)` to `entry` in `_parse_hourly_forecast()`. |
| **BE-03** | **P1** | `backend/image_generator.py:772-798`<br>`app/templates/partials/tab_weather.html:165` | **Daily `aqi_pm25` checkbox has no renderer implementation.** Users can check `AQI` under Daily Forecast and `WeatherData` parses `aqi_pm25_avg`, but `create_daily_forecast_display()` stops after `uvi`. | Add `if 'aqi_pm25' in daily_details_to_show:` rendering block in `create_daily_forecast_display()` (plus configurable daily AQI color picker). |
| **BE-04** | **P1** | `backend/image_generator.py:524` | **Graph `X-Grid` toggle ignored.** Line 524 calls `ax_primary_left.grid(True, which='major', axis='x', ...)` unconditionally instead of honoring `show_x_grid`. | Gate X-axis grid rendering on `if graph_plot_config.get('show_x_grid', True):`. |
| **BE-05** | **P1** | `backend/weather_provider_base.py:158, 172-186, 267-279` | **Weather cache serves wrong city/supplemental data after config change.** Cache filename and `_load_from_cache()` only check `provider_name`, ignoring `lat`, `lon`, and supplemental `parameters`. Changing city in the UI serves cached data from the previous coordinates. | Include rounded `(lat, lon)` and sorted supplemental `(provider, tuple(parameters))` metadata inside the cached JSON payload (or cache key hash) and invalidate on mismatch; also allow "Force Update" to optionally bypass cache. |
| **BE-06** | **P1** | `config/config.yaml:8-11, 23-26, 44-48`<br>`backend/weather_provider_base.py:281-306` | **Broken out-of-the-box default configuration.** Default `config.yaml` pairs `smhi` (Nordic coverage only) with London (`51.5074, -0.1278`), and enables supplemental `AQICN` with `"YOUR_AQICN_TOKEN_HERE"` (which passes truthiness checks and fails HTTP calls). | Set a globally valid zero-key default in `config.yaml` (e.g., `open-meteo` or `metno`, or Stockholm coordinates for `smhi`), and add a helper `is_configured_secret(val)` that rejects empty strings and `YOUR_*_HERE` placeholders with a clear log warning instead of making doomed API calls. |
| **BE-07** | **P1** | `backend/dither.py:27-34`<br>`backend/display_drivers.py:48-71`<br>`backend/display_manager.py:88`<br>`app/main.py:246-274`<br>`backend/create_weather_info.py:53, 89` | **Spectra E6 palette mismatch, ignored driver dimensions & duplicated `/apply_dither`.**<br>1. `PALETTE_SPECTRA_6_RGB` (6 colors, no Orange) is unused; `SpectraE6Driver` and `DisplayOrchestrator` dither to 7-color ACeP (with Orange), which `reterminal_1002_mqtt.ino:112` maps to Red.<br>2. `WeatherService.generate_image(width, height, ...)` ignores `width, height` and re-reads `app_config` (which may lack `display_width/height` if `hardware_profile` wasn't saved via UI).<br>3. `/apply_dither` in `app/main.py` duplicates dithering & saving logic without using `_save_bmp_uncompressed` for `bmp8`. | 1. Give each `BaseDisplayDriver` subclass its authoritative `palette` (`PALETTE_SPECTRA_6_RGB` for `SpectraE6Driver`, `PALETTE_ACEP_7_RGB` for `SevenColorDriver`) and map `'orange'` in `SpectraE6Driver.get_rendering_colors()` to Red or dithered Yellow+Red.<br>2. Pass `width, height` through `WeatherService.generate_image()` into `generate_weather_image()`.<br>3. Route `/apply_dither` through `DisplayOrchestrator.reprocess_dither(method, saturation_boost)` so preview, `bmp8` output, and optional push stay unified. |
| **BE-08** | **P2** | `esp32fw/reterminal_1002/reterminal_1002_mqtt.ino:183-252, 380-388` | **ESP32 firmware reports `"Success"` when `/image` serves PNG or invalid BMP.** `drawBmpStream()` returns `void`; if `read16(bmpFile) != 0x4D42` (`Bad Sig`, e.g., backend still set to default `png`) or `biCompression != 0`, it returns early and `performUpdate()` still sets `lastStatus = "Idle"` and resets `lastSuccessfulUpdate`. | Change `bool drawBmpStream(const char *filename)` to validate `0x4D42`, `bmpDepth` (`8` or `24`), and `biCompression == 0`, returning `false` on error so `performUpdate()` reports `"Invalid BMP Format (Check Output Setting)"` over MQTT. |

---

### 2.4 Reliability, Concurrency, Security & Code Quality Findings

| ID | Priority | Location | Finding | Recommended Fix |
| :--- | :---: | :--- | :--- | :--- |
| **ARC-01** | **P1** | `backend/image_generator.py:28-29, 149-478`<br>`app/main.py:59, 137-152`<br>`agent.md:14-21` | **Global mutable state, massive duplicate axis code & event-loop blocking.**<br>1. `image_canvas` and `draw_context` are module globals in `image_generator.py`; concurrent triggers (scheduler + MQTT + UI) can race.<br>2. Left-axis (`lines 207-338`) and right-axis (`lines 344-477`) plotting blocks duplicate ~130 lines verbatim.<br>3. Pure-Python pixel loops in `dither.py` (384k iterations), Matplotlib, sync `requests.get` in `icon_handling.py`, and sync `upload.py` (`time.sleep(5)` + 269 HTTP POSTs) block the FastAPI async event loop.<br>4. 25+ bare `except: pass` blocks violate `agent.md:21`. | 1. Encapsulate `image_generator.py` into OOP classes (`WeatherImageRenderer` and `HourlyGraphRenderer`, eliminating global canvas state and merging left/right axis logic into `_render_axis_group(side, series_list)`).<br>2. Add an `asyncio.Lock` inside `DisplayOrchestrator` to serialize display updates.<br>3. Offload CPU rendering/dithering and sync legacy push via `asyncio.to_thread()`, and vectorize row math where feasible.<br>4. Replace all `except: pass` blocks with specific exception types and `logger.warning/error(..., exc_info=...)`. |
| **SEC-01** | **P1** | `backend/providers/provider_owm.py:121`<br>`backend/providers/provider_aqicn.py:102` | **API keys printed in plaintext URLs on error.** Both providers print `(URL: {url})` containing `?appid=<KEY>` or `?token=<TOKEN>`. Once `BE-01` surfaces provider logs in the Web UI, secrets would leak to any browser client. | Never interpolate full secret-bearing URLs in error logs, and add a regex log redaction filter (`(appid|token|key)=[^&\s]+ -> \1=***`) on `MemoryLogHandler`. Also render API key `<input>` fields as `type="password"` with a show/hide eye button. |
| **SEC-02** | **P1** | `app/main.py:276-291` | **Unsanitized filename in `/upload_photos`.** `os.path.join(PHOTOS_DIR, file.filename)` lacks `os.path.basename()`, allowed-extension checks, and image header verification (`Image.verify()`), creating a path traversal and arbitrary file upload risk. | Sanitize via `os.path.basename()`, enforce allowed extensions (`.jpg`, `.jpeg`, `.png`, `.bmp`, `.webp`) and max file size, and validate with `PIL.Image.open().verify()` before saving. |
| **OPS-01** | **P2** | `docker-compose.yaml:10-16`<br>`requirements.txt`<br>`backend/providers/provider_meteomatics.py:232` | **Operational & dependency polish.**<br>1. `docker-compose.yaml` omits `./photos:/app/photos`, so uploaded photos vanish on container recreate.<br>2. `requirements.txt` relies on transitive `numpy` (imported directly by `dither.py` and `image_generator.py`).<br>3. `provider_meteomatics.py:232` uses deprecated `datetime.utcnow()`. | 1. Add `- ./photos:/app/photos` to `docker-compose.yaml`.<br>2. Add `numpy` explicitly to `requirements.txt`.<br>3. Replace `datetime.utcnow()` with `datetime.now(timezone.utc)`. |
| **TST-01** | **P2** | `test/test_daily_strip_curve_colors.py:125-137`<br>`test/test_all_providers_image_generation.py`<br>`test/test_smhi.py`<br>`agent.md:29-31` | **Test suite execution & coverage gaps.**<br>1. `TestParserDailyDate` is defined *after* `unittest.main()` in `test_daily_strip_curve_colors.py`.<br>2. Live network scripts (`test_smhi.py`, `test_all_providers_image_generation.py`) share the `test_*.py` prefix with offline unit tests.<br>3. Zero automated tests for FastAPI routes, full `ConfigManager` form round-trips, `DitherProcessor`, `PhotoFrameGenerator`, or cache invalidation. | Move `unittest.main()` to EOF; isolate live network probes behind an opt-in env flag (`RUN_LIVE_API_TESTS=1`) or `scripts/`; add comprehensive regression tests covering API endpoints, `ConfigManager`, rendering (`pressure`, `aqi_pm25`, `show_x_grid`), dithering palettes, and cache invalidation. |

---

## 3. UI / UX Revision Specification (Aligned with `agent.md`)

### 3.1 App Shell: Expandable Left Sidebar & Mobile Drawer
Per `agent.md`:
- **Desktop (`>= 992px`):**
  - Left vertical navigation rail (`240px` expanded, collapsible to `64px` icon rail with state persisted in `localStorage`).
  - Slim top header bar showing current mode badge (`Weather Station` / `Photo Frame`), compact connection pills (`Auto: 15m`, `MQTT: Connected` *only if enabled*), save state (`Saved`), and primary **`Update Display`** button.
- **Small Screens / Phones (`< 992px`):**
  - Side panel **hidden by default**.
  - Compact sticky top header with **App Icon + Name** on the left and a **3-bar hamburger button (`☰`) on the right** that slides open the navigation panel with a backdrop overlay.
- **Visual Language:**
  - Lean spacing, compact typography (`0.85rem` body, crisp section headers), no oversized buttons or full-width permanent alert banners.
  - Cards/panels styled with subtle border (`1px solid rgba(0,0,0,0.07)`), soft elevation shadow, and smooth `:hover` lift/shadow transition (`transition: box-shadow 0.18s ease, transform 0.18s ease`).

```text
DESKTOP (>= 992px)
+--------------------+--------------------------------------------------------------+
| [=] E-Paper Studio |  Mode: Weather  |  Save: Saved  |       [🔄 Update Display]  |
+--------------------+--------------------------------------------------------------+
| > Dashboard        |  +--------------------------+  +--------------------------+  |
|   Weather & Layout |  | Source Preview (RGB)     |  | E-Ink Dithered (800x480) |  |
|   Graph Studio     |  |       [ 800 x 480 ]      |  |       [ 800 x 480 ]      |  |
|   Photo Frame      |  +--------------------------+  +--------------------------+  |
|   Hardware & Conn. |  [⚡ Preview out of date — Regenerate]                        |
|   System Logs (2)  |  Quick Dither: [Floyd-Steinberg v]  Sat: [===o=] 1.5x [Test] |
|                    |                                                              |
| ------------------ |  +------------------+ +------------------+ +---------------+ |
| [Collapse <<]      |  | Location & API   | | Hardware Profile | | Next Refresh  | |
+--------------------+--------------------------------------------------------------+

MOBILE (< 992px)
+-----------------------------------------+
| 🖥️ E-Paper Studio         [🔄]  [ ☰ ]   |  <-- 3-bar icon on right expands sidebar
+-----------------------------------------+
| [ Source | E-Ink ] segmented preview    |
| [        800 x 480 crisp view         ] |
| Quick Dither & Status Summary Cards     |
+-----------------------------------------+
```

### 3.2 Navigation Views (Replacing the Single Cluttered Page)
1. **Dashboard (Main View):**
   - Side-by-side `Source (RGB)` and `Dithered (E-Ink)` previews on desktop; clean segmented toggle (`E-Ink Output` | `RGB Source` | `Split`) on mobile phones so previews aren't tiny thumbnails, plus click-to-zoom lightbox.
   - **Stale Preview Bar:** Appears automatically when config edits haven't been rendered yet (`"Settings changed since last render — [Regenerate Now]"`).
   - **Quick Dither & Saturation Bar:** Directly synced with `dithering_method` and `saturation_boost` in config so experimenting never desynchronizes saved settings.
   - **At-a-Glance Summary Cards:** Active mode switcher (`Weather` / `Photo Frame`), current location & primary/supplemental provider health, hardware profile & output format (`Spectra E6 · 800×480 · BMP8`), and last update timestamp.
2. **Weather & Forecast Settings:**
   - **Location Card:** City search input (`Enter` key + `Search` button, isolated from auto-save) with inline dropdown/modal results showing Country, Region, Coordinates, and Timezone; Latitude & Longitude numeric fields.
   - **Primary & Supplemental Providers Card:**
     - Primary Provider dropdown (excluding `AQICN`) with automatic contextual credential input (OWM, Meteomatics, Google, or `"No API key required"` badge for Open-Meteo / SMHI / MET Norway) and password-visibility toggle.
     - Supplemental Providers builder using delegated auto-save, automatically prompting for `AQICN Token` / `Google Key` if selected and warning if a `YOUR_*_HERE` placeholder is still present.
     - Icon Pack selectors (`Main/Daily Icon Pack` and `Graph Icon Pack`).
   - **Layout & Daily Forecast Card:**
     - Temperature Unit (`°C` / `°F`), Cache TTL, Current Weather metric toggles (`Feels Like`, `Humidity`, `Wind`, `AQI`, `Sunrise/Sunset`).
     - **Segmented Forecast Style Switch (`Classic` vs `Strip`):** Selecting `Classic` shows Daily Metrics (`Temp`, `Rain`, `Wind`, `UV`, `AQI`), `Day/Night Dual Icons`, and 5 color pickers; selecting `Strip` smoothly swaps in the Strip Panel & Curve Colors, toggles, and line/opacity controls.
3. **Graph Studio:**
   - Dedicated view (with a compact collapsible mini-preview at the top so users can tweak series and immediately click **Regenerate Preview** without switching pages!).
   - Clean series table (`Temperature`, `Feels Like`, `Rain`, `Humidity`, `Pressure`, `UV Index`, `Wind Speed`, `Wind Gusts`) with expandable per-series drawers (including `Axis Label`, `Dual Color`, `Link Axis`, `Manual/Auto Range`, and `Weather Icons Overlay`).
   - Working `Standard Legend` vs `Peak Value Callouts` controls (clearly indicating mutual exclusivity when Peak Value Legend is active, per `image_generator.py:548`), `X/L/R Grid` toggles, `Wind Arrows`, and `Day/Night Shading`.
4. **Photo Frame:**
   - Unified view with a Quick Mode banner (`"Currently in Weather Station mode — [Switch to Photo Frame]"` when inactive).
   - Drag-and-drop multi-file uploader with client-side extension/size validation and upload progress.
   - Responsive **Photo Thumbnail Grid** showing image previews, filename, **`Display Now`** button (via `fetch`), and **`Delete`** button with confirmation.
5. **Hardware & Connectivity:**
   - Hardware Profile selector (`reTerminal Spectra E6`, `Waveshare 7.3"`, `Waveshare 5.65"`, `Generic`), revealing editable `Width × Height` inputs when `Generic` is chosen and read-only resolution badges otherwise.
   - Output Format (`PNG`, `BMP 8-bit`, `BMP 24-bit`) with smart hardware compatibility check (e.g., warning badge if `Spectra E6` + `PNG`), Dithering Method, Saturation Boost, and Auto-Update Interval.
   - Collapsible **ESP HTTP Push** and **MQTT Broker** cards whose inputs enable/expand when their master toggle is switched on.
6. **System Logs Drawer / Page:**
   - Live-refreshable log table fed by `GET /api/logs` (capturing **all** backend/provider loggers with redacted secrets), level filter pills (`All`, `Warnings`, `Errors`), and unread error count badge in the sidebar.

### 3.3 Persistent Error Toast System (`agent.md` Requirement)
- Bottom-right (desktop) / top-center below header (mobile) fixed stack (`#toastContainer`).
- **Errors & Warnings:** Red/amber border-left accent, error title, actionable detail message, timestamp, **no auto-hide timer**, and an accessible **`×` close button**.
- **Info / Action Success:** Subtle green/neutral toast (e.g., `"Display updated (14:32:08)"`, `"Uploaded 3 photos"`) that auto-dismisses after `4s` (also has `×`).
- **Auto-Save Status:** Never spams toasts on every slider/checkbox tweak—uses the quiet header indicator (`Saving...` -> `Saved`), popping a persistent **Error Toast** only if `/update_settings` fails validation or network transport.

---

## 4. Target Code Structure

Separating frontend assets from Jinja templates and modularizing backend responsibilities per `agent.md`:

```text
weather_station_seeed/
├── app/
│   ├── main.py                      # FastAPI app setup, StaticFiles mount, lifespan
│   ├── api_routes.py                # JSON API endpoints (/api/status, /api/display/refresh, /api/dither, /api/settings, /api/photos, /api/logs, /api/cities)
│   ├── static/
│   │   ├── css/
│   │   │   └── app.css              # Sidebar, mobile header/drawer, hover/shadow panels, compact controls, toasts
│   │   └── js/
│   │       ├── app.js               # Sidebar collapse, mobile drawer, view router, dirty-preview state
│   │       ├── api.js               # Fetch wrapper with JSON error parsing -> persistent error toasts
│   │       ├── toast.js             # Persistent error/warning toasts (manual 'x' close) & transient info toasts
│   │       ├── settings.js          # Delegated auto-save, conditional provider/style/hardware form visibility
│   │       ├── cities.js            # City geocoding lookup modal/dropdown
│   │       ├── photos.js            # Drag-and-drop upload, thumbnail grid actions (show/delete)
│   │       └── logs.js              # Log polling, filtering, error badge counter
│   └── templates/
│       ├── layout.html              # Responsive shell: mobile top bar (3-bar icon right), expandable left sidebar, toast stack
│       ├── index.html               # View containers including modular partials
│       └── partials/
│           ├── view_dashboard.html  # Previews, stale banner, quick dither bar, summary cards
│           ├── view_weather.html    # Location, providers, icon packs, metrics, classic/strip forecast panels
│           ├── view_graph.html      # Mini-preview bar + series/wind/global graph studio
│           ├── view_photos.html     # Unified photo frame settings, drag-drop upload & thumbnail gallery
│           ├── view_hardware.html   # Hardware profile, dimensions, format, schedule, ESP Push, MQTT
│           └── view_logs.html       # Filterable system logs viewer
├── backend/
│   ├── config_manager.py            # Non-destructive form merging, canonical provider IDs, clean schema
│   ├── logging_utils.py             # Root MemoryLogHandler + API key/token redaction filter
│   ├── display_manager.py           # DisplayOrchestrator with asyncio.Lock, unified reprocess_dither(), thread offloading
│   ├── display_drivers.py           # SpectraE6Driver (PALETTE_SPECTRA_6_RGB) & SevenColorDriver (PALETTE_ACEP_7_RGB)
│   ├── dither.py                    # Hardware-palette-aware DitherProcessor
│   ├── image_generator.py           # OOP WeatherImageRenderer & HourlyGraphRenderer (no global canvas, deduplicated axes, pressure/aqi_pm25/x-grid fixes)
│   ├── weather_data_parser.py       # Includes hourly pressure + unit formatting
│   ├── weather_provider_base.py     # Coordinate & supplement-aware cache validation + placeholder key guard
│   └── ...
└── test/
    ├── test_api_endpoints.py        # FastAPI TestClient regression tests
    ├── test_config_roundtrip.py     # Full ConfigManager form-to-YAML non-destructive round-trip tests
    ├── test_dither_and_drivers.py   # Palette mapping (Spectra 6 vs ACeP 7) & uncompressed 8-bit BMP header tests
    ├── test_cache_invalidation.py   # Coordinate/supplement cache invalidation & secret redaction tests
    └── ...                          # Existing unit tests (with test_daily_strip_curve_colors.py fixed)
```

---

## 5. Phased Implementation Roadmap

### Phase 1: Critical Backend, Logging, Security & Config Round-Trip Fixes
**Goal:** Eliminate silent data loss, broken metrics, cache staleness, and invisible errors before reshaping the UI.
1. **Unified Logging & Secret Redaction (`BE-01`, `SEC-01`):**
   - Create `backend/logging_utils.py` with `MemoryLogHandler` attached to the root logger and a `SecretRedactingFilter` masking `appid`, `token`, `key`, and `password` patterns.
   - Replace `print()` statements in `backend/` and `backend/providers/` with structured `logging` calls; remove raw URL interpolation from OWM and AQICN error logs.
   - Replace bare `except: pass` blocks (`ARC-01`) with explicit exception catches that log actual error details.
2. **Non-Destructive `ConfigManager` & Default Config (`CFG-01`..`CFG-04`, `BE-06`):**
   - Standardize provider IDs (`openweathermap` canonical, accepting `"owm"` alias); remove `aqicn` from primary provider options.
   - Fix `std_leg_enabled`, `std_leg_frame`, and `y_axis_tick_bins` persistence in `ConfigManager.update_from_form()`.
   - Preserve existing `x_axis_tick_font_weight`, `y_axis_tick_font_weight`, `data_occupancy_factor`, `axis_label`, and `wind_gust` + `fill_between_two_series` entries during form updates; expose `axis_label`, `display_width`/`display_height` (for `generic`), `icon_provider_display`, and `icon_provider_graph`.
   - Update `config/config.yaml` (`hardware_profile: generic`, working out-of-the-box default provider/coordinates, and placeholder secret detection `is_configured_secret()`).
3. **Parser, Renderer, Cache & Hardware Palette Fixes (`BE-02`..`BE-05`, `BE-07`):**
   - Add `'pressure'` to `WeatherData._parse_hourly_forecast()`.
   - Implement `'aqi_pm25'` rendering in `create_daily_forecast_display()` and honor `show_x_grid` in `create_24h_forecast_section()`.
   - Store and validate `(lat, lon, supplemental_signature)` in `WeatherProvider` JSON cache files; support `force_refresh=True` cache bypass when explicitly requested.
   - Wire `SpectraE6Driver` to `PALETTE_SPECTRA_6_RGB`, pass `(width, height)` through `WeatherService.generate_image()`, and unify `/apply_dither` with `DisplayOrchestrator` (fixing `bmp8` uncompressed saving and syncing `saturation_boost`).
4. **Photo Upload Hardening & Docker Persistence (`SEC-02`, `OPS-01`):**
   - Sanitize uploaded filenames with `os.path.basename()`, enforce extension/image verification, add `GET /photos/{filename}` for UI thumbnails, mount `./photos:/app/photos` in `docker-compose.yaml`, and add `numpy` to `requirements.txt`.

### Phase 2: JSON API Layer & Async Concurrency Safety
**Goal:** Give the frontend reliable, non-blocking JSON endpoints so errors surface accurately instead of being swallowed by `303` redirects.
1. **JSON Endpoints (`UX-01`, `UX-10`):**
   - `GET /api/status` — Returns `{mode, hardware_profile, resolution, output_format, last_update, mqtt_enabled, mqtt_connected, push_enabled, auto_interval, has_errors, error_count}`.
   - `POST /api/display/refresh` — Runs `DisplayOrchestrator.update_display()`, returning HTTP `200` `{success: true, last_update, message}` or HTTP `500/422` `{success: false, error, recent_logs}` (keep legacy `POST /trigger_now` redirecting for backward compatibility).
   - `POST /api/dither` — Re-dithers `latest_source.png` via `DisplayOrchestrator`, persists `dithering_method` & `saturation_boost`, and returns JSON.
   - `GET /api/photos`, `POST /api/photos/upload`, `POST /api/photos/display`, `DELETE /api/photos/{filename}` — Async photo operations returning JSON without full-page reloads.
   - `GET /api/logs` — Returns recent `MemoryLogHandler` entries for live UI log refresh.
2. **Concurrency & Event Loop Offloading (`ARC-01`):**
   - Refactor `image_generator.py` into `WeatherImageRenderer` / `HourlyGraphRenderer` classes (eliminating global `image_canvas` / `draw_context` and deduplicating left/right axis plotting).
   - Guard `DisplayOrchestrator.update_display()` with an module-level `asyncio.Lock` and offload Matplotlib/PIL/dithering/legacy-push work via `asyncio.to_thread()`.

### Phase 3: UI Shell, Responsive Sidebar, Persistent Toasts & UX Flows
**Goal:** Deliver a lean, responsive, predictable Web UI matching `agent.md`.
1. **Static Asset Separation (`UX-11`, `agent.md:26`):**
   - Mount `/static` in `app/main.py` and move all inline CSS and JavaScript out of templates into `app/static/css/app.css` and `app/static/js/*.js`.
2. **Responsive App Shell (`UX-04`, `UX-05`, `agent.md:6-10`):**
   - Implement `layout.html` with the collapsible left navigation sidebar (`Dashboard`, `Weather & Layout`, `Graph Studio`, `Photo Frame`, `Hardware & Connectivity`, `System Logs`), hover-elevated lean cards, and mobile header (app logo/name on left, **3-bar `☰` toggle on right**, sidebar hidden by default on `< 992px`).
   - Fix MQTT indicator so it never displays `MQTT Offline` when MQTT is disabled.
3. **Persistent Toast Notification System (`UX-03`, `agent.md:11`):**
   - Implement `toast.js` so all API, network, validation, geocoding, dither, and provider failures surface as **non-auto-dismissing error toasts with a close (`×`) button**, eliminating `window.alert()`.
4. **Scoped Auto-Save, Dirty-Preview Indicator & Contextual Forms (`UX-02`, `UX-06`..`UX-10`):**
   - Use event delegation on `[data-autosave]` forms only; trigger auto-save on dynamic supplemental provider add/remove; mark preview as **"Out of date — Regenerate"** when display settings change.
   - Add dynamic visibility for Primary/Supplemental provider credentials, Classic vs. Strip forecast options, Generic `Width × Height` inputs, Icon Pack selectors, Spectra E6 `BMP` format hints, and unified Photo Frame thumbnail gallery.

### Phase 4: ESP32 Firmware Validation & Regression Test Suite
**Goal:** Lock in end-to-end reliability across firmware and Python backend (`agent.md:29-31`).
1. **ESP32 BMP Validation (`BE-08`):**
   - Update `drawBmpStream()` in `esp32fw/reterminal_1002/reterminal_1002_mqtt.ino` to return `bool` after validating BMP magic bytes (`0x4D42`), bit depth (`8`/`24`), and uncompressed header (`biCompression == 0`), reporting meaningful status to MQTT/Home Assistant on failure.
2. **Automated Test Suite (`TST-01`):**
   - Fix `TestParserDailyDate` placement in `test/test_daily_strip_curve_colors.py`.
   - Gate live network tests behind `RUN_LIVE_API_TESTS=1` so `python -m unittest discover -s test` runs 100% deterministically offline.
   - Add unit & regression tests for `ConfigManager` round-trip integrity, FastAPI JSON & HTML routes, `WeatherImageRenderer` (`pressure`, `aqi_pm25`, `show_x_grid`), `WeatherProvider` coordinate cache invalidation, secret log redaction, and `DitherProcessor` / `SpectraE6Driver` palettes.

---

## 6. Acceptance & Verification Checklist

- [x] **Zero Silent Failures:** Triggering an update with an invalid API key or unreachable provider returns an error JSON payload, pops a **persistent error toast with a close `×` button**, and displays the exact redacted provider error in **System Logs**.
- [x] **Responsive Navigation (`agent.md`):** Left expandable sidebar cleanly switches views on desktop; on `< 992px` mobile screens the sidebar is hidden by default and toggled from the top-right **3-bar (`☰`)** header button.
- [x] **Clean HTML/JS Separation (`agent.md`):** Zero inline `<script>` blocks or inline `onclick` handlers remain in `app/templates/`; all JS/CSS lives in modular files under `app/static/`.
- [x] **Lossless Config Round-Trip:** Opening the UI and changing any single setting preserves `openweathermap` provider selection, `bold` graph font weights, `Temp. (C)` axis labels, `standard_legend` toggles, and `wind_gust` fill bands in `config/config.local.yaml` with zero leaked form keys.
- [x] **Complete Metric Rendering:** Hourly `Pressure`, daily `AQI` (`aqi_pm25`), graph `X-Grid` toggle, and `Main/Graph Icon Pack` selections all render and toggle accurately.
- [x] **Instant City Switch:** Selecting a new city via City Search and clicking **Update Display** fetches fresh forecast data for the new coordinates instead of serving stale cached data from the previous location.
- [x] **Hardware Fidelity:** Selecting `reTerminal Spectra E6` quantizes using the 6-color Spectra palette (`PALETTE_SPECTRA_6_RGB`), warns if output is set to `PNG` instead of `BMP`, and renders at `800×480`.
- [x] **Full Offline Test Pass:** `python -m unittest discover -s test` passes 100% offline with coverage across API routes, config round-trips, parser/renderers, dithering, and cache invalidation.

## 7. Implementation Status (2026-12-14)

All four phases are implemented. Verified with `python -m pytest` (136 offline tests, also passing under `python -m unittest discover -s test`).

| Area | Where |
| :--- | :--- |
| Logging, redaction, in-memory log | `backend/logging_utils.py` |
| Provider registry, aliases, credentials | `backend/providers/registry.py`, `backend/weather_provider_base.py` (cache signature, `force_refresh`) |
| Lossless, validated settings form | `backend/config_form_parser.py`, `backend/config_manager.py` (`USER_CONFIG_PATH`, legacy-key migration) |
| Rendering split | `backend/render_common.py`, `backend/image_generator.py`, `backend/hourly_graph_renderer.py` |
| Hardware palettes, BMP writer, update lock | `backend/display_drivers.py`, `backend/display_manager.py` |
| Photo storage (sanitised, validated) | `backend/photo_library.py` |
| JSON API and services | `app/api_routes.py`, `app/services.py`, `app/view_models.py`, `app/main.py` |
| UI shell, views, toasts | `app/templates/layout.html`, `app/templates/partials/view_*.html`, `app/static/css/app.css`, `app/static/js/*.js` |
| Firmware BMP validation | `esp32fw/reterminal_1002/reterminal_1002_mqtt.ino` (`drawBmpStream` returns `bool`) |
| Tests | `test/test_config_roundtrip.py`, `test/test_api_endpoints.py`, `test/test_backend_units.py`, `test/helpers.py`; live probes moved to `scripts/` |
| Ops | `docker-compose.yaml` (photos volume), `Dockerfile`, `requirements.txt` (numpy, paho-mqtt ≥ 2), `.gitignore` |

Removed endpoints (replaced by `/api/*`): `/apply_dither`, `/upload_photos`, `/delete_photo`, `/display_photo`, `/lookup_city`, `/update_settings`. `/trigger_now` is kept for Home Assistant automations.

**Review follow-up (Gemini 4 Carbon review, 2026-12-14):** fixed axis un-hiding (`show_y_axis_ticks`), `dashdot` line style, per-series `zorder`/`alpha`, MQTT/scheduler restarts on every save, cache signature for skipped/failed supplementals, bounded cache fallback (never on *Refetch weather*), dither-method validation, stale-preview tracking after quick dither, traceback redaction, photo symlink/extension checks and decompression bombs, atomic output writes, firmware download-length and truncated-BMP checks, quick-dither sync, serialised saves and log polling, and broken preview images. Each has a regression test where it can be tested offline.
