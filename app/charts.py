"""Pure-Python responsive SVG chart renderer for longitudinal lab results."""

from __future__ import annotations

import html
from typing import Any


def _nice_bounds(values: list[float], ref_low: float | None, ref_high: float | None) -> tuple[float, float]:
    candidates = list(values)
    if ref_low is not None:
        candidates.append(ref_low)
    if ref_high is not None:
        candidates.append(ref_high)
    lo = min(candidates)
    hi = max(candidates)
    if lo == hi:
        pad = max(abs(lo) * 0.15, 1.0)
        return lo - pad, hi + pad
    span = hi - lo
    pad = span * 0.14
    y_min = lo - pad
    if lo >= 0 and y_min < 0:
        y_min = 0.0
    return y_min, hi + pad


def _fmt_num(val: float) -> str:
    if abs(val) >= 100:
        return f"{val:.0f}"
    if abs(val) >= 10:
        return f"{val:.1f}".rstrip("0").rstrip(".")
    return f"{val:.2f}".rstrip("0").rstrip(".")


def render_test_chart_svg(test_summary: dict[str, Any]) -> str:
    """Return a clean, static, light-theme SVG chart for one lab test."""
    points = test_summary["points"]
    ref_low = test_summary["ref_low"]
    ref_high = test_summary["ref_high"]
    unit = test_summary["unit"]

    width = 520
    height = 200
    pad_left = 54
    pad_right = 26
    pad_top = 18
    pad_bottom = 34
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    values = [float(p["value"]) for p in points]
    y_min, y_max = _nice_bounds(values, ref_low, ref_high)
    y_span = max(y_max - y_min, 1e-6)

    def x_pos(idx: int) -> float:
        if len(points) == 1:
            return pad_left + plot_w / 2.0
        return pad_left + (idx / (len(points) - 1)) * plot_w

    def y_pos(val: float) -> float:
        ratio = (val - y_min) / y_span
        return pad_top + plot_h - (ratio * plot_h)

    elements: list[str] = []

    # Target reference band (soft green tint)
    if ref_low is not None or ref_high is not None:
        band_top_val = ref_high if ref_high is not None else y_max
        band_bot_val = ref_low if ref_low is not None else y_min
        band_top_y = max(pad_top, min(pad_top + plot_h, y_pos(band_top_val)))
        band_bot_y = max(pad_top, min(pad_top + plot_h, y_pos(band_bot_val)))
        band_h = max(0.0, band_bot_y - band_top_y)
        if band_h > 0:
            elements.append(
                f'<rect x="{pad_left}" y="{band_top_y:.1f}" width="{plot_w}" '
                f'height="{band_h:.1f}" fill="#eef6f2" />'
            )
        if ref_high is not None and y_min <= ref_high <= y_max:
            ry = y_pos(ref_high)
            elements.append(
                f'<line x1="{pad_left}" y1="{ry:.1f}" x2="{pad_left + plot_w}" '
                f'y2="{ry:.1f}" stroke="#7bc4a0" stroke-width="1" stroke-dasharray="4,3" />'
            )
        if ref_low is not None and y_min <= ref_low <= y_max and ref_low > 0:
            ry = y_pos(ref_low)
            elements.append(
                f'<line x1="{pad_left}" y1="{ry:.1f}" x2="{pad_left + plot_w}" '
                f'y2="{ry:.1f}" stroke="#7bc4a0" stroke-width="1" stroke-dasharray="4,3" />'
            )

    # Horizontal gridlines & Y labels (4 ticks)
    for step in range(4):
        frac = step / 3.0
        val = y_min + frac * y_span
        gy = y_pos(val)
        elements.append(
            f'<line x1="{pad_left}" y1="{gy:.1f}" x2="{pad_left + plot_w}" '
            f'y2="{gy:.1f}" stroke="#e6ebed" stroke-width="1" />'
        )
        elements.append(
            f'<text x="{pad_left - 8}" y="{gy + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="#526066">{html.escape(_fmt_num(val))}</text>'
        )

    # Chart border
    elements.append(
        f'<rect x="{pad_left}" y="{pad_top}" width="{plot_w}" height="{plot_h}" '
        f'fill="none" stroke="#d0d9dc" stroke-width="1" />'
    )

    # Polyline connecting points
    coords = [(x_pos(i), y_pos(float(p["value"]))) for i, p in enumerate(points)]
    if len(coords) > 1:
        pts_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
        elements.append(
            f'<polyline fill="none" stroke="#0f5c6e" stroke-width="2" points="{pts_str}" />'
        )

    # X-axis labels (avoid crowding if many points)
    max_x_labels = 5
    if len(points) <= max_x_labels:
        label_indices = set(range(len(points)))
    else:
        label_indices = {0, len(points) - 1}
        step_sz = (len(points) - 1) / (max_x_labels - 1)
        for k in range(1, max_x_labels - 1):
            label_indices.add(round(k * step_sz))

    for i, p in enumerate(points):
        cx, cy = coords[i]
        val = float(p["value"])
        in_rng = (
            (ref_low is None or val >= ref_low)
            and (ref_high is None or val <= ref_high)
        )
        dot_fill = "#0f5c6e" if in_rng else "#b42318"
        title_txt = html.escape(f"{p['test_date']}: {_fmt_num(val)} {unit}")
        elements.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.5" fill="{dot_fill}" '
            f'stroke="#ffffff" stroke-width="1.5"><title>{title_txt}</title></circle>'
        )
        if len(points) <= 8:
            label_y = cy - 9 if cy > pad_top + 20 else cy + 16
            elements.append(
                f'<text x="{cx:.1f}" y="{label_y:.1f}" text-anchor="middle" '
                f'font-size="11" font-weight="600" fill="#111827">{html.escape(_fmt_num(val))}</text>'
            )
        if i in label_indices:
            anchor = "middle"
            if len(points) > 1:
                if i == 0:
                    anchor = "start"
                elif i == len(points) - 1:
                    anchor = "end"
            elements.append(
                f'<text x="{cx:.1f}" y="{height - 10}" text-anchor="{anchor}" '
                f'font-size="11" fill="#4b5563">{html.escape(p["test_date"])}</text>'
            )

    aria = html.escape(
        f"{test_summary['test_name']} over time chart ({test_summary['status_label']})"
    )
    return (
        f'<svg viewBox="0 0 {width} {height}" class="trend-svg" role="img" '
        f'aria-label="{aria}" xmlns="http://www.w3.org/2000/svg">'
        + "".join(elements)
        + "</svg>"
    )
