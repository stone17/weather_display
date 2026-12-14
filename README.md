# ESP32 E-Paper Weather Display & Photo Frame

This project generates high-contrast weather dashboards and dithered photos for multi-color e-Paper displays—such as the **Waveshare 5.65" / 7.3" 7-Color (ACeP)** modules and the **Seeed Studio reTerminal E1002 (Spectra E6)**—powered by an ESP32.

A Python **FastAPI** backend fetches data asynchronously from multiple weather and air-quality providers, renders a customizable forecast layout, applies e-ink-tuned color quantization and dithering, and delivers the final image either via an **HTTP pull endpoint** (`/image`, paired with MQTT/Home Assistant) or **direct HTTP push** to the ESP32. Everything is configured live through a built-in **Web UI**.

<div align="center">
  <img src="images/weather.png" alt="Weather Display" />
</div>

<div align="center">
  <img src="images/build.jpg" alt="Build" />
</div>

## Features

### Weather & Forecast Rendering
* **Current Conditions:** Displays current temperature, weather icon, and selectable details (`Feels Like`, `Humidity`, `Wind Speed`, `AQI` with dominant pollutant, and astronomical `Sunrise / Sunset` times).
* **Built-in "Feels Like" Calculator:** Automatically computes apparent temperature using JAG/TI Wind Chill (with smooth 10–20 °C roll-off) and NOAA Rothfusz Heat Index when a provider does not supply `feels_like` natively (e.g., SMHI, MET Norway, Meteomatics).
* **Advanced Hourly Forecast Graph (24h / 48h+):**
  * Plot any combination of Temperature, Feels Like, Rain, Wind Speed, Wind Gusts, Humidity, Pressure, and UV Index.
  * Dual-color lines (e.g., distinct colors above and below 0 °C), area fills, and shaded wind-to-gust bands.
  * Linked Y-axes (e.g., locking `Feels Like` to the `Temperature` scale), auto-padded scaling with configurable padding %, or manual min/max bounds.
  * Wind direction arrow overlays, weather icon overlays at configurable hour intervals, standard legends, and in-graph **Peak Value (High/Low)** callouts.
* **5-Day Forecast Summary:** Shows daily high/low temperatures, precipitation, wind, UV index, and daily PM2.5 AQI, with customizable metric colors and optional **dual Day/Night icons** per day.
* **Strip Forecast Style:** Optionally render the 5-day forecast as alternating coloured day panels (day, icon, low \| high) with a continuous temperature curve (green above 0, blue below), a shaded min/max area and rain bars underneath. Every colour is configurable in the Weather tab (`daily_forecast_style: strip`, `daily_forecast_strip`). The curve uses the real hourly temperatures for the first ~48h and continues from the daily min/max values; text, grid and the min/max area automatically adapt to light or dark panel colours (switchable).
* **Astronomical Day/Night Awareness:** Uses solar calculations (`astral`) for your coordinates to shade nighttime hours on the graph and select accurate day/night (`d`/`n`) weather symbols across timezones.

### Weather Providers & Caching
* **7 Supported Data Sources:** Open-Meteo, SMHI (with automatic direct `snow1g` v1 API fallback), MET Norway (`api.met.no`), OpenWeatherMap (One Call 3.0), Meteomatics, Google Weather API, and AQICN.
* **Mix & Match Supplemental Data:** Combine a primary forecast provider with specific parameters (such as `uvi`, `aqi`, or `aqi_pm25_avg`) from one or more supplemental providers.
* **Selectable Icon Packs:** Independently choose OpenWeatherMap, Google, or Meteomatics icons for the main/daily display vs. the hourly graph.
* **Smart Caching:** Provider- and supplement-aware JSON caching with configurable cache duration. The cache records the location and the supplemental providers that actually delivered data, so moving the location, changing supplements or fixing a supplemental API key never serves stale data. On a transient API error the last data (up to 6 hours old) is reused and the error is logged; **Refetch weather** on the Dashboard bypasses the cache and never falls back to it.

### Web UI & Photo Frame Mode
* **Live Auto-Saving Web Interface:** A sidebar app (Dashboard, Weather, Graph, Photos, Hardware, Logs) with a collapsible side panel and a phone-friendly off-canvas menu. Every change is saved automatically (with a *Saving… / Saved* indicator) to `config/config.local.yaml` so your secrets stay separate from the base `config/config.yaml`. Invalid values are rejected with a warning instead of being stored.
* **Interactive City Search:** Built-in city geocoding lookup (via Open-Meteo Geocoding) to resolve Latitude and Longitude without leaving the UI.
* **Live Preview Dashboard:** Inspect the e-ink output, the raw RGB render, or both side by side, with a **Quick Dither** bar to compare dithering algorithms without re-fetching weather data. The dashboard shows mode, panel, provider, missing credentials, last update and a *preview out of date* hint after visual settings change.
* **Photo Frame Mode:** Switch between **Weather Station** and **Photo Frame** modes. Upload photos (`.jpg`, `.png`, `.bmp`, `.webp`), cycle through them in **Random** or **Sequential (A–Z)** order on a schedule, or push any uploaded photo to the screen immediately.
* **In-Browser System Logs:** A Logs view with level filters and an error badge in the sidebar. Errors are shown as persistent toasts (close with ×). API keys and passwords are redacted from all log output.

### Display Hardware, Dithering & Connectivity
* **Hardware Profiles:** Pre-configured profiles for **reTerminal Spectra E6** (`800×480` with strict hardware palette mapping for crisp text), **Waveshare 7.3"** (`800×480`), **Waveshare 5.65"** (`600×448`), and **Generic** custom dimensions.
* **9 Quantization & Dithering Modes:** `None (Nearest)`, `Floyd-Steinberg`, `Floyd-Steinberg (Redmean perceptual)`, Ordered (`Bayer 2×2`, `Bayer 4×4`), and Error Diffusion (`Stucki`, `Jarvis-Judice-Ninke`, `Burkes`, `Sierra-3`), paired with a **Saturation Boost** slider (`1.0×–4.0×`).
* **Multiple Output Formats:** Serve `PNG`, uncompressed `8-bit BMP`, or `24-bit BMP` at `/image`.
* **Flexible Scheduling & Home Assistant / MQTT Integration:** Built-in auto-update timer, server-side MQTT trigger topic, and reTerminal ESP32 firmware with **Home Assistant MQTT Auto-Discovery**, WiFi/status telemetry, DC Always-On mode, Battery Deep-Sleep mode, and a 24-hour refresh watchdog.

---

## Hardware Requirements

* ESP32 board (or integrated ESP32-S3 device such as the reTerminal E1002)
* Supported Color E-Paper Displays:
  * **Seeed Studio reTerminal E1002** (7.3" E Ink Spectra 6 / E6, `800×480`)
  * **Waveshare 7.3-inch 7-Color (F)** e-Paper display (`800×480`)
  * **Waveshare 5.65-inch 7-Color (F)** e-Paper display (`600×448`)
* Jumper wires (when wiring a bare Waveshare panel to an ESP32 dev board)

**Default Pin Connections (ESP32 to Waveshare e-Paper):**

| e-Paper Pin | ESP32 Pin |
| :--- | :--- |
| VCC | 3V3 |
| GND | GND |
| DIN (MOSI) | GPIO 14 |
| CLK (SCK) | GPIO 13 |
| CS | GPIO 15 |
| DC | GPIO 27 |
| RST | GPIO 26 |
| BUSY | GPIO 25 |

<div align="center">
  <img src="images/circuit_image.jpg" alt="Wire Diagram" />
</div>

### Hardware Resources
* [Waveshare 5.65" e-Paper Module (F) Wiki](https://www.waveshare.com/wiki/5.65inch_e-Paper_Module_(F)_Manual#Overview)
* [Waveshare ESP32 Driver Board Example Code](https://files.waveshare.com/upload/5/50/E-Paper_ESP32_Driver_Board_Code.7z)

---

## Setup

### 1. Run the Backend & Web UI

#### Option A: Docker Compose (Recommended)

1. Edit `docker-compose.yaml` if you want to adjust your local timezone (`TZ`, default `Europe/Stockholm`). The compose file mounts the config, cache and photo folders so settings, renders and uploaded photos persist across container rebuilds:
   ```yaml
   volumes:
     - ./config:/app/config
     - ./cache:/app/cache
     - ./photos:/app/photos
   ```
2. Build and start the container:
   ```bash
   docker compose up -d --build
   ```
3. Open `http://localhost:8000` in your browser.

#### Option B: Local Python Environment

* **Python 3.9+** is required (for `zoneinfo` timezone support; Python 3.11+ recommended).
* Install dependencies from `requirements.txt`:
  ```bash
  pip install -r requirements.txt
  ```
* Start the FastAPI server with Uvicorn:
  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port 8000
  ```
* Open `http://localhost:8000` in your browser.

---

### 2. Flash the ESP32 Firmware

Two Arduino sketches are provided under `esp32fw/` depending on your hardware and preferred delivery workflow:

#### Workflow 1: HTTP Pull + MQTT (`esp32fw/reterminal_1002/`)
Designed for the **reTerminal E1002 / GxEPD2 7-color panels**. Instead of running a web server on the ESP32, the device downloads the rendered BMP directly from the backend's `/image` endpoint.
1. Install the **ESP32** Arduino core along with `GxEPD2`, `PubSubClient`, and `ArduinoJson`.
2. Open `esp32fw/reterminal_1002/reterminal_1002_mqtt.ino` and configure:
   * `POWER_MODE`: `MODE_DC` (always on, listens for MQTT commands, publishes Home Assistant discovery entities) or `MODE_BATTERY` (wakes from deep sleep on `UPDATE_INTERVAL_MS`, fetches `/image`, draws, and sleeps).
   * `WIFI_SSID` / `WIFI_PASSWORD`
   * `MQTT_SERVER`, `MQTT_PORT`, `MQTT_USER`, `MQTT_PASS` (for `MODE_DC`)
   * `currentImageUrl`: Set to `http://<YOUR_SERVER_IP>:8000/image`
   * Verify SPI pins and `GxEPD2_DRIVER_CLASS` match your panel.
3. In the Web UI (**General** tab), set **Output** to `BMP 8-bit` (recommended) or `BMP 24-bit`, as the firmware streams uncompressed BMP files row-by-row.

#### Workflow 2: Direct HTTP Push (`esp32fw/waveshare_epd5in65f/`)
Designed for **Waveshare 5.65" (F)** and compatible modules running the Waveshare WiFi loader server.
1. Open `esp32fw/waveshare_epd5in65f/Loader_esp32wf.ino`.
2. Update your WiFi credentials in `srvr.h`:
   ```c
   const char *ssid = "your ssid";
   const char *password = "your password";
   ```
3. Verify the SPI pin definitions in `epd.h` match your wiring:
   ```c
   #define PIN_SPI_SCK  13
   #define PIN_SPI_DIN  14
   #define PIN_SPI_CS   15
   #define PIN_SPI_BUSY 25
   #define PIN_SPI_RST  26
   #define PIN_SPI_DC   27
   ```
4. Flash the sketch and check the Arduino Serial Monitor for the ESP32's IP address.
5. In the Web UI (**General** tab), enable **Enable ESP Push** and enter the ESP32's IP address.

---

### 3. Configure via the Web UI

Navigate to `http://localhost:8000` to configure your display:
* **Dashboard:** Switch between *Weather Station* and *Photo Frame* modes, see the current status, preview the output and run **Update display** (optionally forcing a fresh weather fetch). The quick dither bar re-dithers the last render.
* **Weather:** Pick your primary provider (only the credentials it needs are shown), search for your city (or enter Latitude/Longitude), add supplemental providers (e.g., Open-Meteo for `uvi` or AQICN for `aqi`), choose `°C` or `°F`, pick icon packs, current/daily details, the classic or strip daily style and its colours.
* **Graph:** Toggle hourly series, customize colors/widths/fills and axes, link axes, overlay wind direction arrows or weather symbols, and configure legends and day/night shading.
* **Photos:** Choose Random or Sequential photo order, drag & drop uploads (with progress), delete images, or display a specific photo immediately.
* **Hardware:** Hardware profile (`reTerminal Spectra E6`, `Waveshare 7.3"`, `Waveshare 5.65"`, or `Generic` with custom size), dithering, output format (with a warning when the format does not suit the panel), saturation, auto-update interval, ESP push and MQTT.
* **Logs:** Recent log entries, filterable by level.

> **Note:** All changes made in the Web UI are automatically saved to `config/config.local.yaml`, leaving the tracked `config/config.yaml` untouched as defaults. Override the base config path with `CONFIG_PATH` and the user config path with `USER_CONFIG_PATH`. Older user configs (`hardware:` key, `owm`/`AQICN` provider ids) are migrated automatically on load.

---

## Endpoints & MQTT Reference

### HTTP Endpoints
| Endpoint | Method | Description |
| :--- | :---: | :--- |
| `/` | `GET` | Main Web UI dashboard, live previews, settings, and system logs. |
| `/image` | `GET` | Serves the latest dithered image (`PNG` or `BMP`) with `no-cache` headers for ESP32 pull clients. |
| `/image/source` | `GET` | Serves the latest pre-dithered RGB source PNG for previewing. |
| `/image/dithered` | `GET` | Serves the latest quantized/dithered preview image. |
| `/trigger_now` | `POST` | Legacy trigger (e.g. Home Assistant): generates a new image (and pushes to the ESP32 if enabled), then redirects to the UI. |
| `/photos/{name}` | `GET` | Serves an uploaded photo (thumbnails in the UI). |

The Web UI uses a JSON API under `/api`. Failures return a non-2xx status with an `error` message.

| Endpoint | Method | Description |
| :--- | :---: | :--- |
| `/api/status` | `GET` | Mode, panel, provider, missing credentials, last update/result, stale-preview flag, MQTT and error counts. |
| `/api/display/refresh?force=true` | `POST` | Runs an update now (`force` bypasses the weather cache). Returns `502` with the reason and recent errors on failure. |
| `/api/dither` | `POST` | Re-dithers the last render (`method`, `saturation_boost` 0–4). `409` if nothing was rendered yet. |
| `/api/settings` | `POST` | Saves the settings form. Returns validation `warnings` and the new status. |
| `/api/cities?q=` | `GET` | City search (Open-Meteo geocoding). |
| `/api/photos` | `GET` / `POST` | Lists photos / uploads `files` (images only, max 25 MB each). |
| `/api/photos/{name}/display` | `POST` | Shows a specific photo now. |
| `/api/photos/{name}` | `DELETE` | Deletes a photo. |
| `/api/logs?since=&level=warning\|error` | `GET` / `DELETE` | Reads / clears the in-memory log. |

### MQTT Topics
| Topic | Component | Payload / Purpose |
| :--- | :--- | :--- |
| `weather_display/update` | Backend Server | Any message triggers the backend to regenerate the display image. |
| `weather_display/control` | `reterminal_1002` FW | Send `{"command":"update"}` (optional `"url":"..."`) to trigger an immediate HTTP download & screen refresh. |
| `weather_display/status` | `reterminal_1002` FW | Publishes JSON telemetry (`ip`, `rssi`, `status`, `last_success_sec`, `failure_mode`). Auto-discovered by Home Assistant. |

---

## Weather Provider Parameter Support

The table below reflects the parameters **implemented and parsed** by each provider module in this project:

| Parameter / Feature | `open-meteo` | `smhi` | `metno` | `openweathermap` | `meteomatics` | `google` | `aqicn` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Credentials Required** | Free (None) | Free (None) | Free (None) | API Key (One Call 3.0) | User / Pass | API Key | Free Token |
| `temp` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| `feels_like` | ✅ | ✅\* | ✅\* | ✅ | ✅\* | ✅ | ❌ |
| `humidity` | ✅ | ✅ | ✅ | ✅ | ❌\*\* | ✅ | ❌ |
| `pressure` | ✅ | ✅ | ✅ | ✅ | ❌\*\* | ✅ | ❌ |
| `uvi` | ✅ | ❌ | ✅ | ✅ | ✅ | ✅ | ❌ |
| `wind_speed` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| `wind_gust` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| `wind_deg` | ✅ | ✅ | ✅ | ✅ | ❌\*\* | ✅ | ❌ |
| `rain` / `precipitation` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| `snow` | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ❌ |
| `aqi` (current) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ |
| `aqi_pm25_avg` (daily) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ |

*\* Calculated automatically from temperature, wind speed, and humidity using Wind Chill / Heat Index (`calculate_feels_like`).*  
*\*\* The Meteomatics integration targets the 10-parameter Basic plan and uses placeholder defaults for humidity, pressure, and wind direction—pair with a supplemental provider if needed.*  
*➖ Included in total precipitation (`rain`) rather than separated into snow.*

> **Tip:** A great zero-cost Nordic/European setup is **SMHI** (or **MET Norway** globally) as the primary provider, supplemented with **Open-Meteo** for `uvi` and **AQICN** for `aqi` and `aqi_pm25_avg`.

---

## Customization & Development

* **Fonts:** `backend/render_common.py` (`FONT_PATHS`, `FONT_SIZES`) uses `Arial` on Windows and `Liberation Sans` (`fonts-liberation`) on Linux/Docker, falling back to Pillow's default font. Edit those to use custom TrueType fonts.
* **Code layout:** `backend/image_generator.py` (screen layout), `backend/hourly_graph_renderer.py` (hourly graph), `backend/providers/registry.py` (provider list, credentials and aliases: add new providers here), `backend/config_form_parser.py` (settings form validation), `app/api_routes.py` + `app/services.py` (web API), `app/static/js/` (UI modules).
* **Display Drivers & Palettes:** Add or tune hardware color palettes and dithering kernels in `backend/dither.py` and `backend/display_drivers.py`.
* **Running Tests:** The offline unit, rendering and API tests are in `test/` (no network needed):
  ```bash
  pip install pytest httpx
  python -m pytest
  ```
  Live provider probes that call the real APIs are in `scripts/` and are run manually, e.g. `python scripts/probe_all_providers.py`.

## Troubleshooting

* **Check System Logs First:** Open the **Logs** view in the Web UI (the sidebar badge counts errors)—it surfaces provider HTTP errors (401/403/429), config issues, and image generation errors directly in the browser.
* **reTerminal / GxEPD2 Not Drawing Image:** Ensure **Output format** in the Hardware view is set to `BMP 8-bit` or `BMP 24-bit` (not `PNG`; the UI warns about this), and verify `http://<SERVER_IP>:8000/image` is reachable from the ESP32's subnet. The firmware reports `Invalid BMP Format (Check Output Setting)` as its MQTT status when it receives something else.
* **Wrong Local Time on Graph / Sunrise-Sunset:** In Docker, verify the `TZ` environment variable in `docker-compose.yaml` matches your timezone (e.g., `TZ=Europe/Stockholm` or `TZ=America/New_York`). Locally, ensure `tzdata` is installed (`pip install -r requirements.txt`).
* **Missing or Corrupted Weather Icons:** Delete the cached icons inside `cache/icon_cache/` and click **Update display** in the Web UI to re-download them.
* **API Errors:** Double-check API keys in the **Weather** tab (OpenWeatherMap requires an active *One Call API 3.0* subscription; Google Weather API requires billing enabled on Google Cloud and may incur usage costs).

## Contributing

Contributions are welcome! Feel free to open issues or submit pull requests for bug fixes, new providers, display drivers, or UI improvements.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
