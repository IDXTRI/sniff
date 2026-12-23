"""Draws docs/media/noise.svg from docs/results/sigrok-sweep.json."""

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINES = [("sniff", "SNIFF, told nothing", "#008a6a"), ("smoothed", "sigrok, told the wires, spikes removed first", "#c9680f"),
         ("sigrok", "sigrok, told the wires", "#8a2a63")]
INK, QUIET, GRID, SHEET = "#3b2136", "#6f4f63", "#ecd3c2", "#fff5ec"


def main() -> None:
    groups = defaultdict(list)
    for row in json.loads((ROOT / "docs/results/sigrok-sweep.json").read_text("utf8")):
        groups[float(row["group"].split()[0])].append(row)
    volts = sorted(groups)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 430" font-family="system-ui, sans-serif" font-size="14" fill="{INK}">',
           f'<rect width="960" height="430" rx="18" fill="{SHEET}"/>']
    x = 32
    for _, name, tint in LINES:
        out.append(f'<path d="M{x} 34h22" stroke="{tint}" stroke-width="3" stroke-linecap="round"/><text x="{x + 30}" y="39">{name}</text>')
        x += 62 + len(name) * 6.4
    for panel, (title, part, top) in enumerate((("Bytes read correctly", 0, 1.0), ("Bytes that were wrong without any warning", 2, 0.4))):
        left, right, high, low = 70 + panel * 470, 470 + panel * 470, 116, 360
        out.append(f'<text x="{left - 38}" y="84" font-size="17" font-weight="700">{title}</text>')
        for k in range(5):
            y = low - (low - high) * k / 4
            out.append(f'<path d="M{left} {y:.1f}H{right}" stroke="{GRID}"/><text x="{left - 8}" y="{y + 5:.1f}" text-anchor="end" fill="{QUIET}" font-size="13">{top * k / 4:.0%}</text>')
        for v in volts:
            if v != 0.3:
                out.append(f'<text x="{left + (right - left) * v:.1f}" y="380" text-anchor="middle" fill="{QUIET}" font-size="13">{v:g}</text>')
        out.append(f'<text x="{(left + right) / 2}" y="406" text-anchor="middle" fill="{QUIET}">Noise on the wires, in volts (3.3 V signals)</text>')
        for key, _, tint in reversed(LINES):
            points = []
            for v in volts:
                counts = [sum(r[key][i] for r in groups[v]) for i in range(3)]
                points.append((left + (right - left) * v, low - (low - high) * counts[part] / sum(counts) / top))
            out.append(f'<path d="M{" L".join(f"{a:.1f} {b:.1f}" for a, b in points)}" fill="none" stroke="{tint}" stroke-width="2.5" stroke-linejoin="round"/>')
            out += [f'<circle cx="{a:.1f}" cy="{b:.1f}" r="4" fill="{tint}" stroke="{SHEET}" stroke-width="2"/>' for a, b in points]
    out.append("</svg>")
    path = ROOT / "docs/media/noise.svg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
    print(f"Wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
