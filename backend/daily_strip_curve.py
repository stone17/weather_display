"""Temperature curve and min/max band of the strip forecast.

Positions are measured in days from the left edge of the first day column
(day i spans i .. i+1). Where hourly data is available (providers deliver ~48h)
the real hourly temperatures are used; further out the curve is derived from the
daily min/max: the minimum is placed in the early morning and the maximum in the
afternoon, joined by a smooth cosine interpolation.
"""
import math

MIN_HOUR_FRACTION = 0.25   # daily minimum sits at ~06:00
MAX_HOUR_FRACTION = 0.625  # daily maximum sits at ~15:00
JOIN_MARGIN = 0.08         # synthetic key points closer than this to the hourly data are skipped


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
    if pos <= points[0][0]:
        return points[0][1]
    if pos >= points[-1][0]:
        return points[-1][1]
    for (p0, v0), (p1, v1) in zip(points, points[1:]):
        if p0 <= pos <= p1:
            return v0 if p1 <= p0 else v0 + (v1 - v0) * (pos - p0) / (p1 - p0)
    return points[-1][1]


def hourly_to_points(daily, hourly):
    """Converts hourly entries ({'dt': aware datetime, 'temp': value}) to (position in days, temp)
    points. Needs daily[0]['date']; entries outside the shown days are dropped."""
    first_date = daily[0].get('date') if daily else None
    if first_date is None or not hourly:
        return []
    points = []
    for h in hourly:
        dt, temp = h.get('dt'), h.get('temp')
        if dt is None or temp is None:
            continue
        pos = (dt.date() - first_date).days + (dt.hour * 60 + dt.minute) / 1440
        if 0 <= pos < len(daily):
            points.append((pos, float(temp)))
    return sorted(points, key=lambda p: p[0])


class TemperatureCurve:
    """Smooth temperature curve over `day_count` equally wide day slots."""

    def __init__(self, daily, hourly=None):
        self.day_count = len(daily)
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
        self._head = []  # synthetic key points leading up to the hourly data (hours already passed today)
        self._tail = []  # synthetic key points that continue after the hourly data
        if self.hourly_points:
            start_pos, start_temp = self.hourly_points[0]
            end_pos, end_temp = self.hourly_points[-1]
            self._head = [kp for kp in self.keypoints if kp[0] < start_pos - JOIN_MARGIN] + [(start_pos, start_temp)]
            self._tail = [(end_pos, end_temp)] + [kp for kp in self.keypoints if kp[0] > end_pos + JOIN_MARGIN]

    @property
    def values(self):
        return [v for _, v in self.keypoints] + [v for _, v in self.hourly_points]

    def value_at(self, pos):
        """Temperature at `pos` (in days)."""
        if self.hourly_points:
            if pos < self.hourly_points[0][0]:
                return interpolate(self._head, pos)
            if pos <= self.hourly_points[-1][0]:
                return interpolate_linear(self.hourly_points, pos)
            return interpolate(self._tail, pos)
        return interpolate(self.keypoints, pos)

    def band_at(self, pos):
        """(low, high) envelope: smooth line through the daily minima / maxima, never excluding the curve."""
        value = self.value_at(pos)
        if value is None:
            return None
        low = interpolate(self.min_points, pos)
        high = interpolate(self.max_points, pos)
        low = value if low is None else min(low, value)
        high = value if high is None else max(high, value)
        return low, high

    def sample(self, samples_per_day):
        n = max(2, self.day_count * samples_per_day)
        return [(self.day_count * i / (n - 1), self.value_at(self.day_count * i / (n - 1))) for i in range(n)]
