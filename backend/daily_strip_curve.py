"""Temperature curve, forecast uncertainty corridor and sub-daily rain buckets for the strip forecast.

Positions are measured in days from the left edge of the first day column
(day i spans i .. i+1). Where sub-daily data is available, the real hourly/6-hourly
temperatures are used across all available days; if a provider delivers shorter hourly
data than the shown day count, the tail continues smoothly via the daily min/max.

The shaded band represents forecast uncertainty (10th..90th percentile from the
provider where available, otherwise a calibrated lead-time widening spread around
the temperature curve — never the daily low/high range).
"""
import math

MIN_HOUR_FRACTION = 0.25   # daily minimum sits at ~06:00
MAX_HOUR_FRACTION = 0.625  # daily maximum sits at ~15:00
JOIN_MARGIN = 0.08         # synthetic key points closer than this to the hourly data are skipped

# Calibrated 80% confidence (P10..P90) half-spread in °C when a provider has no native percentiles:
# ~±0.85°C at t=0h widening smoothly to ~±3.1°C by day 7-8 (mirrors DWD MOSMIX / ICON-EPS spread growth).
BASE_SPREAD_C = 0.85
GROWTH_SPREAD_C = 0.42
GROWTH_EXPONENT = 0.85


def interpolate(keypoints, pos):
    """Cosine interpolation through sorted (position, value) key points; flat outside them."""
    if not keypoints:
        return None
    if pos <= keypoints[0][0]:
        return keypoints[0][1]
    if pos >= keypoints[-1][0]:
        return keypoints[-1][1]
    for (p0, v0), (p1, v1) in zip(keypoints, keypoints[1:]):
        if p0 <= pos <= p1:
            frac = (pos - p0) / (p1 - p0) if p1 > p0 else 0.0
            eased = (1 - math.cos(frac * math.pi)) / 2
            return v0 + (v1 - v0) * eased
    return keypoints[-1][1]


def interpolate_linear(points, pos):
    """Linear interpolation through sorted (position, value) points; flat outside them."""
    if not points:
        return None
    if pos <= points[0][0]:
        return points[0][1]
    if pos >= points[-1][0]:
        return points[-1][1]
    for (p0, v0), (p1, v1) in zip(points, points[1:]):
        if p0 <= pos <= p1:
            return v0 if p1 <= p0 else v0 + (v1 - v0) * (pos - p0) / (p1 - p0)
    return points[-1][1]


def _entry_position(first_date, day_count, dt):
    """Fractional day position [0, day_count) for an aware datetime, or None if outside."""
    if first_date is None or dt is None:
        return None
    pos = (dt.date() - first_date).days + (dt.hour * 60 + dt.minute) / 1440.0
    return pos if 0.0 <= pos < day_count else None


def hourly_to_points(daily, hourly):
    """Converts hourly entries ({'dt': aware datetime, 'temp': value}) to (position in days, temp)
    points. Needs daily[0]['date']; entries outside the shown days are dropped."""
    first_date = daily[0].get('date') if daily else None
    if first_date is None or not hourly:
        return []
    day_count = len(daily)
    points = []
    for h in hourly:
        pos = _entry_position(first_date, day_count, h.get('dt'))
        temp = h.get('temp')
        if pos is not None and temp is not None:
            points.append((pos, float(temp)))
    return sorted(points, key=lambda p: p[0])


def hourly_to_uncertainty(daily, hourly):
    """Extracts sorted ((pos, p10), (pos, p90)) point lists from hourly entries carrying native percentiles."""
    first_date = daily[0].get('date') if daily else None
    if first_date is None or not hourly:
        return [], []
    day_count = len(daily)
    p10_pts, p90_pts = [], []
    for h in hourly:
        pos = _entry_position(first_date, day_count, h.get('dt'))
        p10, p90 = h.get('temp_p10'), h.get('temp_p90')
        if pos is not None and p10 is not None and p90 is not None:
            lo, hi = min(float(p10), float(p90)), max(float(p10), float(p90))
            p10_pts.append((pos, lo))
            p90_pts.append((pos, hi))
    p10_pts.sort(key=lambda p: p[0])
    p90_pts.sort(key=lambda p: p[0])
    return p10_pts, p90_pts


def hourly_to_rain_buckets(daily, hourly, buckets_per_day=4):
    """Aggregates sub-daily precipitation into `buckets_per_day` (default 4 x 6h) buckets per day.

    Returns a list of length `len(daily)`: each element is either a list of `buckets_per_day` mm
    amounts when sub-daily precipitation exists for that day, or None when only daily totals exist.
    """
    if not daily:
        return []
    first_date = daily[0].get('date')
    if first_date is None or not hourly:
        return [None] * len(daily)

    day_count = len(daily)
    timed = []
    for h in hourly:
        pos = _entry_position(first_date, day_count, h.get('dt'))
        if pos is None:
            continue
        rain = h.get('rain')
        snow = h.get('snow')
        if rain is None and snow is None:
            continue
        rate_mm_per_h = max(0.0, float(rain or 0.0)) + max(0.0, float(snow or 0.0))
        timed.append((pos, rate_mm_per_h))

    if not timed:
        return [None] * day_count

    timed.sort(key=lambda item: item[0])
    buckets = [[0.0] * buckets_per_day for _ in range(day_count)]
    covered_days = set()

    for idx, (pos, rate) in enumerate(timed):
        if idx + 1 < len(timed):
            gap_hours = (timed[idx + 1][0] - pos) * 24.0
            step_hours = min(max(gap_hours, 0.5), 6.0) if gap_hours > 0 else 1.0
        else:
            step_hours = 1.0
        day_idx = min(int(pos), day_count - 1)
        frac = pos - day_idx
        b_idx = min(int(frac * buckets_per_day), buckets_per_day - 1)
        buckets[day_idx][b_idx] += rate * step_hours
        covered_days.add(day_idx)

    return [buckets[i] if i in covered_days else None for i in range(day_count)]


class TemperatureCurve:
    """Smooth temperature curve and uncertainty corridor over `day_count` equally wide day slots."""

    def __init__(self, daily, hourly=None, temperature_unit='C', band_mode='auto'):
        self.day_count = len(daily)
        self.temperature_unit = str(temperature_unit or 'C').upper()
        self.band_mode = band_mode if band_mode in ('auto', 'provider') else 'auto'

        self.min_points = []  # (position in days, daily minimum)
        self.max_points = []  # (position in days, daily maximum)
        for i, day in enumerate(daily):
            t_min, t_max = day.get('temp_min'), day.get('temp_max')
            if t_min is not None:
                self.min_points.append((i + MIN_HOUR_FRACTION, float(t_min)))
            if t_max is not None:
                self.max_points.append((i + MAX_HOUR_FRACTION, float(t_max)))
        self.keypoints = sorted(self.min_points + self.max_points, key=lambda p: p[0])

        self.hourly_points = hourly_to_points(daily, hourly)
        self.p10_points, self.p90_points = hourly_to_uncertainty(daily, hourly)
        self.has_provider_uncertainty = len(self.p10_points) >= 2 and len(self.p90_points) >= 2

        self._head = []  # synthetic key points leading up to the hourly data (hours already passed today)
        self._tail = []  # synthetic key points that continue after the hourly data
        if self.hourly_points:
            start_pos, start_temp = self.hourly_points[0]
            end_pos, end_temp = self.hourly_points[-1]
            self._head = [kp for kp in self.keypoints if kp[0] < start_pos - JOIN_MARGIN] + [(start_pos, start_temp)]
            self._tail = [(end_pos, end_temp)] + [kp for kp in self.keypoints if kp[0] > end_pos + JOIN_MARGIN]

    @property
    def start_pos(self):
        """Position where the live forecast begins (first hourly timestamp when present, else 0.0)."""
        return self.hourly_points[0][0] if self.hourly_points else 0.0

    @property
    def values(self):
        return [v for _, v in self.keypoints] + [v for _, v in self.hourly_points]

    def envelope_values(self, include_band=True, start_pos=0.0):
        """All temperature values needed to size the Y axis without clipping the curve or uncertainty band."""
        pts = [t for p, t in self.sample(samples_per_day=12, start_pos=start_pos) if t is not None]
        if not pts:
            return self.values
        if include_band:
            for i in range(max(12, self.day_count * 6)):
                pos = start_pos + (self.day_count - start_pos) * i / max(1, self.day_count * 6 - 1)
                bounds = self.band_at(pos)
                if bounds is not None:
                    pts.extend(bounds)
        return pts

    def value_at(self, pos):
        """Temperature at `pos` (in days)."""
        if self.hourly_points:
            if pos < self.hourly_points[0][0]:
                return interpolate(self._head, pos)
            if pos <= self.hourly_points[-1][0]:
                return interpolate_linear(self.hourly_points, pos)
            return interpolate(self._tail, pos)
        return interpolate(self.keypoints, pos)

    def _estimated_spread(self, pos):
        """Lead-time half-spread (P10..P90) around the forecast curve when native percentiles are absent."""
        anchor = self.start_pos
        lead_days = max(0.0, pos - anchor)
        spread_c = BASE_SPREAD_C + GROWTH_SPREAD_C * (lead_days ** GROWTH_EXPONENT)
        return spread_c * 1.8 if self.temperature_unit == 'F' else spread_c

    def band_at(self, pos):
        """(low, high) uncertainty corridor around the curve at `pos`, or None if unavailable."""
        value = self.value_at(pos)
        if value is None:
            return None

        if self.has_provider_uncertainty:
            end_u_pos = self.p10_points[-1][0]
            if pos <= end_u_pos:
                low = interpolate_linear(self.p10_points, pos)
                high = interpolate_linear(self.p90_points, pos)
            else:
                # Beyond the percentile horizon, preserve the last spread offsets around the tail curve.
                end_val = self.value_at(end_u_pos)
                low_offset = min(0.0, self.p10_points[-1][1] - end_val)
                high_offset = max(0.0, self.p90_points[-1][1] - end_val)
                low = value + low_offset
                high = value + high_offset
            return min(low, value), max(high, value)

        if self.band_mode == 'provider':
            return None

        spread = self._estimated_spread(pos)
        return value - spread, value + spread

    def sample(self, samples_per_day, start_pos=0.0):
        span = max(0.0, self.day_count - start_pos)
        n = max(2, int(round(max(1.0, span) * samples_per_day)))
        if span <= 0:
            val = self.value_at(start_pos)
            return [(start_pos, val), (self.day_count, val)]
        return [(start_pos + span * i / (n - 1), self.value_at(start_pos + span * i / (n - 1))) for i in range(n)]
