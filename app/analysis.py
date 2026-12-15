"""Identification and performance measures on continuous, MCU-timed runs."""

import numpy as np
from scipy.optimize import least_squares
from scipy.integrate import trapezoid


def columns(rows):
    a = np.asarray(rows, dtype=float)
    if a.ndim != 2 or len(a) < 100:
        raise ValueError("Rekaman terlalu pendek")
    dt = np.diff(a[:, 1]) % 2**32 * 1e-6
    if (
        np.any(np.diff(a[:, 0]) % 65536 != 1)
        or np.any((dt < 0.010) | (dt > 0.035))
        or np.any(a[:, 2] == 4)
    ):
        raise ValueError("Frame hilang, waktu terputus, atau terjadi fault")
    return np.r_[0, np.cumsum(dt)], a


def segments(rows, phase):
    t, a = columns(rows)
    flags = a[:, 12].astype(int)
    ph = (flags >> 6) & 3
    step = np.flatnonzero((ph == phase) & ((flags & 256) != 0))
    if len(step) != 1:
        raise ValueError("Penanda perubahan perintah tidak lengkap")
    i = step[0]
    before = (t >= t[i] - 1) & (t < t[i])
    after = (t >= t[i]) & (ph == phase)
    if before.sum() < 45 or after.sum() < 140:
        raise ValueError("Durasi baseline atau step terlalu pendek")
    return t[after] - t[i], a[after], a[before]


def identify(rows, phase):
    t, a, b = segments(rows, phase)
    y = a[:, 7] / 400
    baseline = np.mean(b[:, 7]) / 400
    du = np.mean(a[-25:, 9] - np.mean(b[:, 9])) / 10
    dy = y[-25:].mean() - baseline
    if abs(du) < 1 or dy / du <= 0 or abs(dy) < max(0.15, 5 * np.std(b[:, 7] / 400)):
        raise ValueError("Perubahan PWM atau respons RPM terlalu kecil / salah arah")

    def residual(p):
        k, tau, theta = p
        return baseline + k * du * (-np.expm1(-np.maximum(t - theta, 0) / tau)) - y

    fit = least_squares(
        residual, [dy / du, 0.2, 0.02], bounds=([1e-6, 0.02, 0], [np.inf, 5, 0.5])
    )
    r2 = 1 - np.sum(fit.fun**2) / max(1e-12, np.sum((y - y.mean()) ** 2))
    if r2 < 0.95 or t[-1] < 5 * fit.x[1]:
        raise ValueError(
            f"Fit ditolak: R²={r2:.3f}, τ={fit.x[1]:.3f} s, durasi={t[-1]:.1f} s"
        )
    return [*fit.x, r2]


def tune(runs, pid=False, factor=2):
    if len(runs) < 3:
        raise ValueError("Perlu 3 ulangan")
    fits = np.array([[identify(rows, p) for p in (2, 3)] for rows in runs])
    taus = fits[:, :, 1]
    if np.any(taus.std(axis=0, ddof=1) / taus.mean(axis=0) >= 0.15):
        raise ValueError("Variasi τ antarulangan mencapai 15%")
    k, tau, theta = fits[:, :, :3].mean(axis=(0, 1))
    delay = theta + 0.01
    kc = tau / (k * (factor + 1) * delay)
    ti = min(tau, 4 * (factor + 1) * delay)
    td = delay / 3 if pid else 0
    gains = (kc * (1 + td / ti), kc / ti, kc * td)
    if any(v > lim for v, lim in zip(gains, (10, 100, 5))):
        raise ValueError("Gain di luar batas firmware. Pilih τc lebih konservatif.")
    return (k, tau, theta), gains, fits[:, :, 3].min()


def metrics(rows, target, base):
    t, a, b = segments(rows, 2)
    if t[-1] < 8:
        raise ValueError("Perlu 8 s setelah step")
    y = a[:, 7] / 10
    y0 = np.mean(b[:, 7]) / 10
    tail = y[t >= t[-1] - 2]
    yf = tail.mean()
    delta = yf - y0
    if delta <= 0:
        raise ValueError("Respons tidak naik")
    sigma = tail.std()

    def crossing(p):
        idx = np.flatnonzero(y >= y0 + p * delta)
        if not len(idx):
            return np.nan
        j = idx[0]
        return (
            np.interp(y0 + p * delta, y[j - 1 : j + 1], t[j - 1 : j + 1]) if j else 0.0
        )

    overshoot = max(0, y.max() - yf)
    outside = np.flatnonzero(abs(y - yf) > max(0.02 * delta, 3 * sigma))
    w = t <= 8
    e = (target - y) / 40

    def area(v):
        return trapezoid(np.r_[v[w], np.interp(8, t, v)], np.r_[t[w], 8])

    d = np.diff(a[w, 9] / 10, prepend=b[-1, 9] / 10)
    return {
        "rise_s": crossing(0.9) - crossing(0.1),
        "OS_pct": 100 * overshoot / delta if overshoot > 3 * sigma else 0,
        "peak_s": t[y.argmax()] if overshoot > 3 * sigma else np.nan,
        "settle_s": (t[outside[-1] + 1] if outside[-1] + 1 < len(t) else np.nan)
        if len(outside)
        else 0,
        "error_rpm": target - yf,
        "error_pct": 100 * (target - yf) / (target - base),
        "IAE": area(abs(e)),
        "ISE": area(e**2),
        "TV_pct": sum(abs(d)),
        "RMS_du": np.mean(d * d) ** 0.5,
        "sat_pct": area((a[:, 12].astype(int) & 3) != 0) * 12.5,
        "energy_J_est": area(a[:, 10] * a[:, 11] * 1e-6),
    }


def predict(
    model, gains, base, target, limit, tf=0.06, aw=True, offset=0, quantize=False
):
    k, tau, theta = model
    y = base / 40
    duty = (y - offset) / k
    prev = y
    deriv = 0
    kp, ki, kd = gains
    integ = duty - kp * (base / 40 - y) if ki else 0.0
    delay = [duty] * round(theta / 0.001)
    from collections import deque

    lag = deque(delay)
    times = []
    speed = []
    for n in range(12001):
        if n % 20 == 0:
            measured = round(y * 40 / 3.75) * 3.75 / 40 if quantize else y
            e = target / 40 - measured
            deriv += ((measured - prev) / 0.02 - deriv) * 0.02 / (tf + 0.02)
            prev = measured
            change = ki * e * 0.02
            pd = kp * e - kd * deriv
            trial = pd + integ + change
            if not aw or not (
                (trial > limit and change > 0) or (trial < 0 and change < 0)
            ):
                integ += change
            duty = np.clip(pd + integ, 0, limit)
            if quantize:
                duty = round(duty * 255 / 100) * 100 / 255
            times.append(n * 0.001)
            speed.append(measured * 40)
        lag.append(duty)
        y += (offset + k * lag.popleft() - y) * (-np.expm1(-0.001 / tau))
    return np.array(times), np.array(speed)
