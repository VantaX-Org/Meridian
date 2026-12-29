"""EWM PDC management flash as PDF: daily (1 page), weekly, monthly (by week).
HTML + inline SVG, rendered with weasyprint.
Usage: python3 -I pdf.py <kpi.json> <ext.json> <outdir>"""
import json, sys, os, datetime as D, statistics as S, html
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flash_profile as FP
from weasyprint import HTML

FONTDIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'fonts')
TECHPATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tech.png')
K = json.load(open(sys.argv[1])); E = json.load(open(sys.argv[2])); OUT = sys.argv[3]
DY = {D.date.fromisoformat(k): v for k, v in K['daily'].items()}
for d, v in DY.items():
    v['gi_dlv'] = E['gi_deliveries'].get(d.isoformat(), 0)
WIP = json.load(open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), 'wip.json')))
for d, v in DY.items():  # final-bin putaway and source-bin pick counts come from wip.py
    w = WIP['days'].get(d.isoformat(), {}); v['put_final'] = w.get('put_final', 0); v['pick_final'] = w.get('pick_final', 0)
SN = K['snapshot']; TODAY = D.date.fromisoformat(K['today']); YDAY = TODAY - D.timedelta(1)
PULL = (D.datetime.fromisoformat(K['pulled_utc']) + D.timedelta(hours=2)).strftime('%d %b %Y %H:%M')
MON = TODAY - D.timedelta(TODAY.weekday())
def rng(a, b): return [a + D.timedelta(n) for n in range((b - a).days + 1) if a + D.timedelta(n) in DY]
def worked(ds): return [d for d in ds if DY[d].get('pick_conf', 0) + DY[d].get('put_conf', 0) > 0]
WEEK = rng(MON, TODAY); LWSAME = [d - D.timedelta(7) for d in WEEK]; LWFULL = rng(MON - D.timedelta(7), MON - D.timedelta(1))
PM = TODAY.replace(day=1) - D.timedelta(1); PPM = PM.replace(day=1) - D.timedelta(1)  # previous full month, and the one before
NOV = rng(PM.replace(day=1), PM); OCT = rng(PPM.replace(day=1), PPM)
MN, ON, MS, OS = PM.strftime('%B'), PPM.strftime('%B'), PM.strftime('%b'), PPM.strftime('%b'); MY = PM.strftime('%B %Y'); ME = PM.strftime('%-d %b')
def wk(d): return d - D.timedelta(d.weekday())
NOVW = sorted({wk(d) for d in NOV})
def novweek(w): return [d for d in NOV if wk(d) == w]

# ---------------- metrics ----------------
# key, label, kind, a, b, fmt, better (+1 higher good, -1 lower good, 0 neutral)
M = [
    ('picks', 'Picks confirmed (source bin)', 'sum', 'pick_final', None, 'n', 1),
    ('short', 'Short-pick rate', 'ratio', 'pick_short', 'pick_conf', 'p', -1),
    ('zero', 'Zero-pick rate', 'ratio', 'pick_zero', 'pick_conf', 'p', -1),
    ('fill', 'Unit fill rate', 'ratio', 'units_got', 'units_req', 'p', 1),
    ('canc', 'Pick cancel rate', 'ratio', 'pick_cancelled', 'pick_created', 'p', -1),
    ('high', 'HIGH-priority share of picks', 'ratio', 'high_created', 'pick_created', 'p', -1),
    ('emer', 'EMER picks created', 'sum', 'emer_created', None, 'n', -1),
    ('puts', 'Putaways confirmed (final bin)', 'sum', 'put_final', None, 'n', 1),
    ('gi', 'Goods-issue lines', 'sum', 'gi_lines', None, 'n', 1),
    ('gid', 'Deliveries goods-issued', 'sum', 'gi_dlv', None, 'n', 1),
    ('ontime', 'GI on time (within 1 day of plan)', 'ratio', 'gi_ontime', 'gi_lines', 'p', 1),
    ('gilate', 'Median days late at GI', 'mean', 'gi_late_median', None, 'd', -1),
    ('pngi', 'Picked, not goods-issued', 'last', 'out_picked_not_gi', None, 'n', -1),
    ('rngi', 'Released, not goods-issued', 'last', 'out_released_not_gi', None, 'n', -1),
    ('pkopen', 'Open pick tasks', 'last', 'pick_open_eod', None, 'n', -1),
    ('ptopen', 'Open putaway tasks', 'last', 'put_open_eod', None, 'n', -1),
    ('hold', 'Tasks sent to HOLD', 'sum', 'hold', None, 'n', -1),
    ('ph', 'Pick lead time, median', 'mean', 'pick_hours_median', None, 'h', -1),
    ('ph90', 'Pick lead time, 90th pct', 'mean', 'pick_hours_p90', None, 'h', -1),
    ('pi', 'Bin counts (PI)', 'sum', 'pi_counted', None, 'n', 1),
]
MB = {m[0]: m for m in M}
def agg(k, ds, per_day=False):
    _, _, kind, a, b, _, _ = MB[k]
    if not ds: return None
    if kind == 'sum':
        v = sum(DY[d].get(a, 0) or 0 for d in ds)
        if per_day: w = worked(ds); return v / len(w) if w else None
        return v
    if kind == 'ratio':
        n = sum(DY[d].get(b, 0) or 0 for d in ds)
        return sum(DY[d].get(a, 0) or 0 for d in ds) / n if n else None
    if kind == 'mean':
        v = [DY[d][a] for d in worked(ds) if DY[d].get(a) is not None]
        return S.mean(v) if v else None
    return DY[ds[-1]].get(a)
def fv(x, f):
    if x is None: return '–'
    if f == 'p': return f'{x * 100:.1f}%'
    if f == 'h': return f'{x:.1f} h'
    if f == 'd': return f'{x:.1f} d'
    return f'{x:,.0f}' if abs(x) >= 10 or x == int(x) else f'{x:,.1f}'
def delta(k, now, ref):
    """(arrow text, css class) for now vs ref."""
    f, bt = MB[k][5], MB[k][6]
    if now is None or ref is None: return '', 'flat'
    dv = now - ref
    if abs(dv) < 1e-9: return '= no change', 'flat'
    txt = (f'{dv * 100:+.1f} pts' if f == 'p' else f'{dv:+.1f}' if f in 'hd' else f'{dv:+,.0f}')
    if f not in 'p' and ref: txt += f' ({dv / ref * 100:+.0f}%)'
    cls = 'flat' if bt == 0 else 'good' if dv * bt > 0 else 'bad'
    return ('▲ ' if dv > 0 else '▼ ') + txt, cls

# ---------------- svg charts ----------------
C = ['#2E5BFF', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6']
INK, INK2, GRID = '#0b0b0b', '#52514e', '#e4e3df'
def nice(m):
    if not m or m <= 0: return 1
    import math
    e = 10 ** math.floor(math.log10(m)); r = m / e
    return (1 if r <= 1 else 2 if r <= 2 else 2.5 if r <= 2.5 else 5 if r <= 5 else 10) * e
def yf(v, f):
    if f == 'p': return f'{v * 100:.0f}%'
    if v >= 1000: return f'{v / 1000:.1f}k'.replace('.0k', 'k')
    return f'{v:g}'
def esc(s): return html.escape(str(s))
def frame(w, h, ymax, f, pl=34, pb=16, pt=6, pr=6):
    g = []
    for i in range(5):
        v = ymax * i / 4; y = pt + (h - pt - pb) * (1 - i / 4)
        g.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}" stroke-width="{1 if i else 1.2}"/>'
                 f'<text x="{pl - 4}" y="{y + 3:.1f}" text-anchor="end" class="ax">{yf(v, f)}</text>')
    return ''.join(g)
def legend(series):
    return '<div class="lg">' + ''.join(
        f'<span><i style="background:{c}{";opacity:.5" if dash else ""}"></i>{esc(n)}</span>' for n, _, c, dash in series) + '</div>'
def xlabels(labels, xs, h, pb, every=1):
    return ''.join(f'<text x="{x:.1f}" y="{h - pb + 11}" text-anchor="{"end" if i == len(xs) - 1 and len(xs) > 1 else "middle"}" class="ax">{esc(l)}</text>'
                   for i, (l, x) in enumerate(zip(labels, xs)) if i % every == 0 or i == len(xs) - 1)
def line(title, labels, series, w=350, h=130, f='n', every=1, ymax=None, sub=''):
    """series: [(name, values, color, dashed)] — one y axis."""
    pl, pb, pt, pr = 34, 16, 6, 8
    vals = [v for _, vs, _, _ in series for v in vs if v is not None]
    ym = ymax or nice(max(vals) if vals else 1)
    n = len(labels); xs = [pl + (w - pl - pr) * (i / (n - 1) if n > 1 else .5) for i in range(n)]
    def Y(v): return pt + (h - pt - pb) * (1 - min(v, ym) / ym)
    s = [frame(w, h, ym, f, pl, pb, pt, pr), xlabels(labels, xs, h, pb, every)]
    for nm, vs, c, dash in series:
        pts = [(x, Y(v)) for x, v in zip(xs, vs) if v is not None]
        segs, cur = [], []
        for x, v in zip(xs, vs):
            if v is None:
                if cur: segs.append(cur); cur = []
            else: cur.append((x, Y(v)))
        if cur: segs.append(cur)
        da = 'stroke-dasharray="4 3"' if dash else ''
        for sg in segs:
            pp = ' '.join(f'{x:.1f},{y:.1f}' for x, y in sg)
            s.append(f'<polyline fill="none" stroke="{c}" stroke-width="{1.5 if dash else 2}" stroke-linejoin="round" {da} points="{pp}"/>')
        if pts and not dash:
            x, y = pts[-1]
            s.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.6" fill="{c}" stroke="#fff" stroke-width="1"/>')
    lg = legend(series) if len(series) > 1 else ''
    return f'<div class="ch"><div class="ct">{esc(title)}<span>{esc(sub)}</span></div>{lg}<svg width="{w}" height="{h}">{"".join(s)}</svg></div>'
def bars(title, labels, groups, w=350, h=130, f='n', every=1, sub='', overlay=None, vlab=False):
    """groups: [(name, values, color)] grouped bars, one axis. overlay: (name, values, color) dashed line."""
    pl, pb, pt, pr = 34, 16, 8, 6
    vals = [v for _, vs, _ in groups for v in vs if v is not None] + ([v for v in overlay[1] if v is not None] if overlay else [])
    ym = nice(max(vals) if vals else 1)
    n = len(labels); slot = (w - pl - pr) / n; g = len(groups); bw = max(2, min(22, (slot - 3) / g - 1))
    def Y(v): return pt + (h - pt - pb) * (1 - min(v, ym) / ym)
    s = [frame(w, h, ym, f, pl, pb, pt, pr)]
    xs = [pl + slot * (i + .5) for i in range(n)]
    s.append(xlabels(labels, xs, h, pb, every))
    for gi, (nm, vs, c) in enumerate(groups):
        for i, v in enumerate(vs):
            if not v: continue
            x = xs[i] - g * (bw + 1) / 2 + gi * (bw + 1); y = Y(v); hh = h - pb - y
            s.append(f'<path d="M{x:.1f},{h - pb} v{-max(hh - 2, 0):.1f} q0,-2 2,-2 h{bw - 4:.1f} q2,0 2,2 v{max(hh - 2, 0):.1f} z" fill="{c}"/>')
            if vlab and g == 1: s.append(f'<text x="{x + bw / 2:.1f}" y="{y - 2:.1f}" text-anchor="middle" class="vl">{fv(v, f)}</text>')
    ser = [(nm, None, c, False) for nm, _, c in groups]
    if overlay:
        nm, vs, c = overlay
        pts = ' '.join(f'{x:.1f},{Y(v):.1f}' for x, v in zip(xs, vs) if v is not None)
        s.append(f'<polyline fill="none" stroke="{c}" stroke-width="1.5" stroke-dasharray="4 3" points="{pts}"/>')
        ser.append((nm, None, c, True))
    lg = legend(ser) if len(ser) > 1 else ''
    return f'<div class="ch"><div class="ct">{esc(title)}<span>{esc(sub)}</span></div>{lg}<svg width="{w}" height="{h}">{"".join(s)}</svg></div>'
def hbar(title, items, w=350, color=C[0], f='n', sub=''):
    """items: [(label, value)] horizontal bars, value labels."""
    if not items: return f'<div class="ch"><div class="ct">{esc(title)}</div><p class="note">No data.</p></div>'
    lw, rh = 92, 15; h = rh * len(items) + 4; ym = max(v for _, v in items) or 1; bw = w - lw - 46
    s = []
    for i, (l, v) in enumerate(items):
        y = 2 + i * rh; L = bw * v / ym
        s.append(f'<text x="{lw - 5}" y="{y + 10}" text-anchor="end" class="ax2">{esc(l)}</text>'
                 f'<rect x="{lw}" y="{y + 2}" width="{max(L, 1):.1f}" height="{rh - 5}" rx="2" fill="{color}"/>'
                 f'<text x="{lw + L + 4:.1f}" y="{y + 10}" class="vl">{fv(v, f)}</text>')
    return f'<div class="ch"><div class="ct">{esc(title)}<span>{esc(sub)}</span></div><svg width="{w}" height="{h}">{"".join(s)}</svg></div>'

# ---------------- page pieces ----------------
CSS = """
@font-face { font-family: "Inter"; src: url("file://""" + FONTDIR + """/inter-latin-8kRkwJBP.woff2"); font-weight: 100 900; }
@font-face { font-family: "Space Grotesk"; src: url("file://""" + FONTDIR + """/space-grotesk-latin-DPT1xrvW.woff2"); font-weight: 300 700; }
@font-face { font-family: "Plex Mono"; src: url("file://""" + FONTDIR + """/ibm-plex-mono-latin-500-C820gu2e.woff2"); font-weight: 500; }
@page cover { size: A4; margin: 0; @bottom-left { content: none; } @bottom-right { content: none; } }
.cover { page: cover; height: 297mm; background: #04050D url("file://""" + TECHPATH + """") center 62% / 100% auto no-repeat; color: #EAF0FF; padding: 22mm 18mm; position: relative; }
.cover .wm { font-family: "Space Grotesk"; font-size: 30pt; font-weight: 700; letter-spacing: 1px; display: flex; align-items: center; }
.cover .wm svg { margin: 0 1px; }
.cover h1 { font-family: "Space Grotesk"; font-size: 30pt; line-height: 1.08; margin: 48mm 0 6mm; font-weight: 600; }
.cover .sub { font-size: 11pt; color: #b9c4ec; line-height: 1.5; }
.cover .ft { position: absolute; bottom: 18mm; left: 18mm; right: 18mm; font-family: "Plex Mono"; font-size: 7.5pt; color: #8f9bc7; border-top: 1px solid #2E5BFF; padding-top: 4mm; line-height: 1.6; }
.cover ol { font-size: 10pt; color: #EAF0FF; line-height: 1.8; padding-left: 16px; margin-top: 10mm; }
@page { size: A4; margin: 9mm 9mm 10mm 9mm;
  @bottom-left { content: """ + '"' + FP.customer + " " + FP.site + " - EWM warehouse " + FP.warehouse + " - source: EWM prod OData, read-only pull " + PULL + """ SAST"; font: 6.5pt Inter; color: #6b7399; }
  @bottom-right { content: """ + '"' + FP.brand + """ - Page " counter(page) " of " counter(pages); font: 6.5pt Inter; color: #6b7399; } }
* { box-sizing: border-box; }
body { font-family: Inter, Helvetica, Arial, sans-serif; color: #04050D; font-size: 7.6pt; margin: 0; background: #fff; }
.hd { display: flex; justify-content: space-between; align-items: center; background: #04050D; color: #EAF0FF; border-bottom: 2px solid #2E5BFF; padding: 6px 9px; margin-bottom: 7px; border-radius: 3px; }
.hd h1 { font-family: "Space Grotesk"; font-weight: 600; font-size: 14pt; margin: 0; white-space: nowrap; letter-spacing: -.2px; } .hd .k { font-size: 7.2pt; color: #b9c4ec; flex: 1 1 auto; min-width: 0; padding-left: 12px; text-align: right; line-height: 1.35; }
.hd > div:first-child { flex: 0 0 auto; }
.row > * { min-width: 0; }
td .pill { white-space: nowrap; }
.hd .tag { display: inline-block; background: #2E5BFF; color: #fff; font-family: "Plex Mono"; font-size: 7pt; font-weight: 700; padding: 2px 6px; border-radius: 3px; margin-right: 6px; vertical-align: 3px; }
h2 { font-family: "Space Grotesk"; font-weight: 600; font-size: 9.5pt; color: #121A52; margin: 9px 0 4px; padding-bottom: 2px; border-bottom: 1px solid #c9d3f5; }
.tiles { display: grid; grid-template-columns: repeat(6, 1fr); gap: 4px; }
.t { background: #EEF2FD; border-radius: 4px; padding: 4px 6px 4px; }
.t .l { font-size: 6.4pt; color: #52514e; height: 20px; line-height: 1.15; }
.t .v { font-size: 13pt; font-weight: 700; letter-spacing: -.3px; line-height: 1.15; }
.t .c { font-size: 6.2pt; color: #52514e; } .t svg { display: block; margin-top: 1px; }
.good { color: #0a7f0a; font-weight: 700; } .bad { color: #c22f2f; font-weight: 700; } .flat { color: #52514e; }
.row { display: flex; gap: 10px; justify-content: space-between; } .row > * { flex: 1 1 0; min-width: 0; }
.ch { break-inside: avoid; } .ct { font-weight: 700; font-size: 7.4pt; margin-bottom: 1px; } .ct span { font-weight: 400; color: #52514e; margin-left: 5px; }
.lg { font-size: 6.4pt; color: #52514e; margin-bottom: 1px; } .lg span { margin-right: 8px; white-space: nowrap; }
.lg i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 3px; vertical-align: -1px; }
svg text.ax { font-size: 6.2px; fill: #6f6e69; } svg text.ax2 { font-size: 6.8px; fill: #0b0b0b; } svg text.vl { font-size: 6.4px; fill: #0b0b0b; }
table { border-collapse: collapse; width: 100%; font-size: 6.9pt; break-inside: avoid; }
th { text-align: right; font-weight: 700; color: #121A52; border-bottom: 1px solid #121A52; padding: 2px 4px; font-size: 6.5pt; }
td { text-align: right; padding: 1.6px 4px; border-bottom: 1px solid #ecebe7; white-space: nowrap; }
th:first-child, td:first-child { text-align: left; } td.desc { text-align: left; color: #52514e; max-width: 120px; overflow: hidden; text-overflow: ellipsis; }
tr.sec td { background: #E3E9FB; font-weight: 700; color: #0b0b0b; text-align: left; }
.pill { display: inline-block; padding: 0 5px; border-radius: 8px; font-size: 6.2pt; font-weight: 700; color: #fff; }
.p-g { background: #0ca30c; } .p-w { background: #b37f00; } .p-c { background: #d03b3b; }
.note { font-size: 6.6pt; color: #52514e; margin: 3px 0 0; line-height: 1.35; }
ul.calls { margin: 0; padding-left: 12px; font-size: 7.2pt; line-height: 1.4; } ul.calls li { margin-bottom: 1px; }
.pb { break-before: page; }
table.fx { table-layout: fixed; } table.fx td { overflow: hidden; text-overflow: ellipsis; }
"""
def spark(vals, bt, w=96, h=18):
    v = [x for x in vals if x is not None]
    if len(v) < 2: return ''
    lo, hi = min(v), max(v); hi = hi if hi > lo else lo + 1
    xs = [w * i / (len(vals) - 1) for i in range(len(vals))]
    pts = ' '.join(f'{x:.1f},{h - 2 - (h - 4) * (y - lo) / (hi - lo):.1f}' for x, y in zip(xs, vals) if y is not None)
    lx, ly = pts.split()[-1].split(',')
    return f'<svg width="{w}" height="{h}"><polyline fill="none" stroke="#2E5BFF" stroke-width="1.4" points="{pts}"/><circle cx="{lx}" cy="{ly}" r="1.8" fill="#2E5BFF"/></svg>'
def tile(k, ds, ref, reflabel, trend, per_day=False, label=None):
    now = agg(k, ds, per_day); r = agg(k, ref, per_day) if ref else None
    t, cls = delta(k, now, r)
    tr = [d if not isinstance(d, str) and not hasattr(d, 'year') else agg(k, [d]) for d in trend]
    return (f'<div class="t"><div class="l">{esc(label or MB[k][1])}</div><div class="v">{fv(now, MB[k][5])}</div>'
            f'<div class="c"><span class="{cls}">{esc(t)}</span> {esc(reflabel) if t else ""}</div>{spark(tr, MB[k][6])}</div>')
MARK = lambda bg, sz: '<svg width="{sz}" height="{sz}" viewBox="0 0 32 32"><path d="M5 5 27 27M27 5 5 27" stroke="#2E5BFF" stroke-width="5" stroke-linecap="square" fill="none"/><rect x="10.5" y="10.5" width="11" height="11" transform="rotate(45 16 16)" fill="{bg}"/><rect x="13" y="13" width="6" height="6" transform="rotate(45 16 16)" fill="#18D6FF"/></svg>'.replace('{bg}', bg).replace('{sz}', str(sz))
WM = lambda bg, sz, fs: f'<span style="font-family:Space Grotesk;font-weight:700;font-size:{fs}pt;letter-spacing:.5px;white-space:nowrap">GON' + MARK(bg, sz) + 'T</span>'
def header(tag, title, sub):
    return (f'<div class="hd"><div><h1><span class="tag">{tag}</span>{esc(title)}</h1></div>'
            f'<div class="k">{sub}<br>Data to {PULL} SAST - warehouse {FP.warehouse}</div><div style="margin-left:10px;color:#EAF0FF">' + WM('#04050D', 12, 10) + '</div></div>')
def ddm(d): return d.strftime('%-d %b')
def dwd(d): return d.strftime('%a %-d')

TARGETS = [  # code, label, baseline 25 Nov programme, interim, target, now, fmt, status thresholds (good<=, warn<=)
    ('K01', 'GI later than plan (share, since go-live)', .79, .40, .10, SN['gi_late_share'], 'p'),
    ('K02', 'Lines picked not goods-issued', 2817, 200, 50, SN['out_picked_not_gi'], 'n'),
    ('K06', 'Putaway tasks open more than 1 day', 766, 400, 20, SN['put_open_over_1d'], 'n'),
    ('K07', 'Inbound lines more than 30 days past plan', 2047, 1500, 100, SN['in_open_age'].get('>30d', 0), 'n'),
]
def target_table():
    r = ['<table><tr><th>KPI</th><th>Measure</th><th>25 Nov</th><th>Now</th><th>Interim</th><th>Target</th><th></th></tr>']
    for c, l, b, i, t, n, f in TARGETS:
        st = ('p-g', 'On target') if n <= t else ('p-w', 'Ahead of interim') if n <= i else ('p-c', 'Off')
        mv = 'better' if n < b else 'worse' if n > b else 'same'
        r.append(f'<tr><td><b>{c}</b></td><td class="desc" style="max-width:none">{esc(l)}</td><td>{fv(b, f)}</td>'
                 f'<td><b class="{"good" if mv == "better" else "bad" if mv == "worse" else "flat"}">{fv(n, f)}</b></td>'
                 f'<td>{fv(i, f)}</td><td>{fv(t, f)}</td><td><span class="pill {st[0]}">{st[1]}</span></td></tr>')
    return ''.join(r) + '</table>'
CG = '<colgroup><col style="width:31%"><col style="width:43%"><col style="width:13%"><col style="width:13%"></colgroup>'
def prod_table(per, n=8):
    z = [x for x in E['top_zero'][per] if x['product']][:n]; s = [x for x in E['top_short'][per] if x['product']][:n]
    blank = next((x['zero'] for x in E['top_zero'][per] if not x['product']), 0)
    def rows(L, key):
        return ''.join(f'<tr><td>{esc(x["product"])}</td><td class="desc">{esc(x["desc"])}</td><td>{x["picks"]}</td><td><b>{x[key]}</b></td></tr>' for x in L)
    out = ('<div class="row"><div><div class="ct">Top products, zero picks</div><table class="fx">' + CG + '<tr><th>Product</th><th>Description</th><th>Picks</th><th>Zero</th></tr>'
           + rows(z, 'zero') + '</table></div><div><div class="ct">Top products, short picks</div><table class="fx">' + CG + '<tr><th>Product</th><th>Description</th><th>Picks</th><th>Short</th></tr>'
           + rows(s, 'short') + '</table></div></div>')
    if blank: out += f'<p class="note">{blank:,} zero-quantity pick confirmations carry no product number on the task; they are excluded from the product lists.</p>'
    return out
def stype_table(per):
    r = ['<table><tr><th>Storage type</th><th>Picks</th><th>Short</th><th>Short %</th><th>Zero %</th></tr>']
    for k, v in E['stype'][per].items():
        p = v.get('picks', 0) or 1
        r.append(f'<tr><td>{esc(k)}</td><td>{v.get("picks", 0):,}</td><td>{v.get("short", 0):,}</td><td>{v.get("short", 0) / p * 100:.1f}%</td><td>{v.get("zero", 0) / p * 100:.1f}%</td></tr>')
    return ''.join(r) + '</table>'
def age_chart(title, src, w):
    order = ['0-2d', '3-7d', '8-30d', '>30d', 'no date', 'future']
    return hbar(title, [(o, src.get(o, 0)) for o in order if o in src], w=w, color=C[0])
def hourly(ds, metric):
    w = worked(ds); H = range(6, 22)
    return [sum(E['hourly'].get(d.isoformat(), {}).get(f'{metric}|{h}', 0) for d in w) / (len(w) or 1) for h in H]
HL = [f'{h:02d}' for h in range(6, 22)]
def calls(rows):
    """rows: [(k, now, ref, reflabel)] -> bullet list of the biggest moves."""
    sc = []
    for k, now, ref, rl in rows:
        if now is None or ref is None or MB[k][6] == 0 or (ref == 0 and MB[k][5] != 'p'): continue
        rel = abs(now - ref) / (abs(ref) if MB[k][5] != 'p' else max(abs(ref), .01))
        if rel < .05: continue
        t, cls = delta(k, now, ref)
        sc.append((rel, cls, f'<li><span class="{cls}">{"Better" if cls == "good" else "Worse"}:</span> {esc(MB[k][1])} {fv(now, MB[k][5])} vs {fv(ref, MB[k][5])} {esc(rl)} ({esc(t[2:])}).</li>'))
    sc.sort(key=lambda x: (x[1] != 'bad', -x[0]))
    return '<ul class="calls">' + ''.join(x[2] for x in sc[:7]) + '</ul>'
def standing():
    return ('<p class="note"><b>Standing gaps:</b> ExecutingResource is blank on every warehouse task, so resource and productivity '
            f'per person cannot be measured. No bin counts since 8 Nov ({SN["pi_items_total"]:,} PI items on file). '
            'Inbound items carry no goods-receipt date, so dock-to-stock time cannot be measured from EWM OData.</p>')
def render(body, name):
    p = os.path.join(OUT, name)
    for c, a in (('ax', 'font-size="6.2" fill="#6f6e69"'), ('ax2', 'font-size="6.8" fill="#0b0b0b"'), ('vl', 'font-size="6.4" fill="#0b0b0b"')):
        body = body.replace(f'class="{c}"', f'{a} font-family="Inter, Helvetica"')  # weasyprint ignores CSS on svg text
    HTML(string=f'<html><head><meta charset="utf-8"><style>{CSS}</style></head><body>{body}</body></html>').write_pdf(p)
    return p

# =============================== DAILY ===============================
L14 = rng(TODAY - D.timedelta(20), TODAY)
LW = TODAY - D.timedelta(7)
T = [TODAY]; ref = [YDAY]
tiles = ''.join([
    tile('picks', T, ref, 'vs yesterday', L14), tile('short', T, ref, 'vs yesterday', L14), tile('zero', T, ref, 'vs yesterday', L14),
    tile('fill', T, ref, 'vs yesterday', L14), tile('canc', T, ref, 'vs yesterday', L14), tile('high', T, ref, 'vs yesterday', L14),
    tile('puts', T, ref, 'vs yesterday', L14), tile('gi', T, ref, 'vs yesterday', L14), tile('gid', T, ref, 'vs yesterday', L14),
    tile('ontime', T, ref, 'vs yesterday', L14), tile('gilate', T, ref, 'vs yesterday', L14), tile('ph', T, ref, 'vs yesterday', L14),
    tile('pngi', T, ref, 'vs yesterday end', L14, label='Picked, not GI (now)'), tile('rngi', T, ref, 'vs yesterday end', L14, label='Released, not GI (now)'),
    tile('pkopen', T, ref, 'vs yesterday end', L14, label='Open pick tasks (now)'), tile('ptopen', T, ref, 'vs yesterday end', L14, label='Open putaway tasks (now)'),
    tile('hold', T, ref, 'vs yesterday', L14), tile('emer', T, ref, 'vs yesterday', L14),
])
P4 = worked(rng(TODAY - D.timedelta(28), YDAY))
hw = 228
hr = '<div class="row">' + ''.join(
    bars(t, HL, [('Today', hourly([TODAY], m), c)], w=hw, h=96, every=2, overlay=('4-week avg per working day', hourly(P4, m), INK2))
    for t, m, c in [('Picks confirmed by hour', 'pick', C[0]), ('Putaways confirmed by hour', 'put', C[2]), ('GI lines by hour', 'gi', C[1])]) + '</div>'
lab = [dwd(d) if d.weekday() == 0 or d == L14[0] else d.strftime('%-d') for d in L14]
def S_(k, ds): return [agg(k, [d]) for d in ds]
tr = ('<div class="row">'
      + bars('Throughput, last 21 days', [d.strftime('%-d') for d in L14], [('Picks', S_('picks', L14), C[0]), ('Putaways', S_('puts', L14), C[2]), ('GI lines', S_('gi', L14), C[1])], w=350, h=110, sub='per day')
      + line('Pick quality and GI timeliness, last 21 days', [d.strftime('%-d') for d in L14],
             [('Short-pick rate', S_('short', L14), C[1], False), ('Zero-pick rate', S_('zero', L14), C[4], False), ('GI on time', S_('ontime', L14), C[0], False)], w=350, h=110, f='p', every=2)
      + '</div><div class="row">'
      + line('Backlog at end of day, last 21 days', [d.strftime('%-d') for d in L14],
             [('Released, not GI', S_('rngi', L14), C[6], False), ('Picked, not GI', S_('pngi', L14), C[1], False),
              ('Open putaway tasks', S_('ptopen', L14), C[2], False), ('Open pick tasks', S_('pkopen', L14), C[0], False)], w=350, h=110, every=2, sub='today = now')
      + '<div class="row" style="gap:6px">' + age_chart('Open outbound lines by days past planned GI', SN['out_open_age'], 172)
      + age_chart('Open inbound lines by days past planned delivery', SN['in_open_age'], 172) + '</div></div>')
body = (header('DAILY', f'Warehouse flash - {TODAY.strftime("%A %-d %B %Y")}', f'Today to {PULL[-5:]} vs yesterday (Mon {ddm(YDAY)}) - sparkline = last 21 days')
        + '<div class="tiles">' + tiles + '</div>'
        + '<div class="row" style="margin-top:6px"><div style="flex:1.05"><h2 style="margin-top:0">Calls for today</h2>'
        + calls([(k, agg(k, T), agg(k, ref), 'yesterday') for k in ('short', 'zero', 'fill', 'canc', 'ontime', 'pngi', 'pkopen', 'ptopen', 'picks', 'puts', 'gi', 'hold')])
        + '</div><div style="flex:1.4"><h2 style="margin-top:0">Programme targets</h2>' + target_table() + '</div></div>'
        + '<h2>Today by hour</h2>' + hr + '<h2>Trends and backlog</h2>' + tr
        + '<h2>Where today\'s pick exceptions came from</h2><div class="row"><div style="flex:2.1">' + prod_table('today', 6)
        + '</div><div style="flex:1">' + stype_table('today').replace('<table>', '<div class="ct">Picks by source storage type</div><table>', 1) + '</div></div>'
        + standing())
BODY = [body]

# =============================== WEEKLY ===============================
WL = f'{ddm(WEEK[0])}–{ddm(WEEK[-1])}'
tiles = ''.join(tile(k, WEEK, LWSAME, 'vs same days last week', rng(TODAY - D.timedelta(55), TODAY), per_day=(MB[k][2] == 'sum'),
                     label=(MB[k][1] + (' per working day' if MB[k][2] == 'sum' else '') if k not in ('pngi', 'rngi', 'pkopen', 'ptopen') else MB[k][1] + ' (now)'))
                for k in ('picks', 'short', 'zero', 'fill', 'canc', 'high', 'puts', 'gi', 'gid', 'ontime', 'gilate', 'ph',
                          'pngi', 'rngi', 'pkopen', 'ptopen', 'hold', 'emer'))
# day-by-day this week vs last week
DD = rng(MON - D.timedelta(7), TODAY)
cols = [('Metric', None)] + [(dwd(d), d) for d in DD]
def daytable(keys, ds, extra=None):
    r = ['<table><tr>' + ''.join(f'<th>{esc(c)}</th>' for c in ['Metric'] + [dwd(d) for d in ds] + (extra or [])) + '</tr>']
    for k in keys:
        r.append(f'<tr><td>{esc(MB[k][1])}</td>' + ''.join(f'<td>{fv(agg(k, [d]), MB[k][5])}</td>' for d in ds) + '</tr>')
    return r
r = [f'<table><tr><th>Metric</th><th>This week</th><th>Same days last week</th><th>Change</th><th>Last full week</th><th>{MS} avg week</th><th>{OS} avg week</th></tr>']
def wav(k, ds):  # average week value for a month
    if MB[k][2] in ('sum',): w = worked(ds); return agg(k, ds) / len(w) * 5 if w else None
    return agg(k, ds)
for sec, keys in [('Pick quality', ['picks', 'short', 'zero', 'fill', 'canc', 'high', 'emer', 'ph', 'ph90']),
                  ('Outbound', ['gi', 'gid', 'ontime', 'gilate', 'pngi', 'rngi', 'pkopen']),
                  ('Inbound and stock', ['puts', 'ptopen', 'hold', 'pi'])]:
    r.append(f'<tr class="sec"><td colspan="7">{sec}</td></tr>')
    for k in keys:
        a, b = agg(k, WEEK), agg(k, LWSAME); t, cls = delta(k, a, b)
        r.append(f'<tr><td>{esc(MB[k][1])}</td><td><b>{fv(a, MB[k][5])}</b></td><td>{fv(b, MB[k][5])}</td><td class="{cls}">{esc(t)}</td>'
                 f'<td>{fv(agg(k, LWFULL), MB[k][5])}</td><td>{fv(wav(k, NOV), MB[k][5])}</td><td>{fv(wav(k, OCT), MB[k][5])}</td></tr>')
r.append(f'</table><p class="note">Sum measures in the {MS} and {OS} columns are scaled to a 5-working-day week. Backlog measures show the end-of-period value. Rates are pooled over the period.</p>')
wtab = ''.join(r)
W8 = sorted({wk(d) for d in DY if d >= MON - D.timedelta(7 * 9)})
wl = [ddm(w) for w in W8]
def WS(k, per_day=False): return [agg(k, rng(w, min(w + D.timedelta(6), TODAY)), per_day) for w in W8]
p2 = ('<div class="row">'
      + bars('Picks per working day, by week', wl, [('Picks', WS('picks', True), C[0])], w=350, h=110, vlab=True, sub='week starting')
      + bars('Putaways and GI lines per working day, by week', wl, [('Putaways', WS('puts', True), C[2]), ('GI lines', WS('gi', True), C[1])], w=350, h=110, sub='week starting')
      + '</div><div class="row">'
      + line('Pick quality by week', wl, [('Short-pick rate', WS('short'), C[1], False), ('Zero-pick rate', WS('zero'), C[4], False), ('Pick cancel rate', WS('canc'), C[3], False)], w=350, h=110, f='p')
      + line('GI on time and unit fill rate by week', wl, [('GI on time', WS('ontime'), C[0], False), ('Unit fill rate', WS('fill'), C[2], False)], w=350, h=110, f='p', ymax=1)
      + '</div><div class="row">'
      + line('Backlog at week end', wl, [('Released, not GI', WS('rngi'), C[6], False), ('Picked, not GI', WS('pngi'), C[1], False),
                                          ('Open putaway tasks', WS('ptopen'), C[2], False), ('Open pick tasks', WS('pkopen'), C[0], False)], w=350, h=110, sub='current week = now')
      + line('Pick lead time by week', wl, [('Median', WS('ph'), C[0], False), ('90th percentile', WS('ph90'), C[1], False)], w=350, h=110, sub='hours, create to confirm, avg of daily values')
      + '</div>')
dl = [dwd(d) for d in DD]
p1c = ('<div class="row">'
       + bars('Picks by day, last week and this week', dl, [('Picks', S_('picks', DD), C[0])], w=350, h=100, vlab=True)
       + bars('GI lines and putaways by day', dl, [('Putaways', S_('puts', DD), C[2]), ('GI lines', S_('gi', DD), C[1])], w=350, h=100)
       + '</div><div class="row">'
       + line('Short and zero-pick rate by day', dl, [('Short-pick rate', S_('short', DD), C[1], False), ('Zero-pick rate', S_('zero', DD), C[4], False)], w=350, h=100, f='p')
       + line('Backlog at end of day', dl, [('Released, not GI', S_('rngi', DD), C[6], False), ('Picked, not GI', S_('pngi', DD), C[1], False),
                                            ('Open putaway tasks', S_('ptopen', DD), C[2], False), ('Open pick tasks', S_('pkopen', DD), C[0], False)], w=350, h=100)
       + '</div>')
hrw = '<div class="row">' + ''.join(
    bars(t, HL, [('This week', hourly(WEEK, m), c)], w=228, h=90, every=2, overlay=(f'{MS} avg', hourly(NOV, m), INK2), sub='avg per working day')
    for t, m, c in [('Picks by hour', 'pick', C[0]), ('Putaways by hour', 'put', C[2]), ('GI lines by hour', 'gi', C[1])]) + '</div>'
body = (header('WEEKLY', f'Warehouse flash - week of {WL}', f'Week to date ({len(WEEK)} days) vs same days last week ({ddm(LWSAME[0])}–{ddm(LWSAME[-1])}) - sparkline = 8 weeks daily')
        + '<div class="tiles">' + tiles + '</div>'
        + '<div class="row" style="margin-top:6px"><div><h2 style="margin-top:0">Calls for the week</h2>'
        + calls([(k, agg(k, WEEK, MB[k][2] == 'sum'), agg(k, LWSAME, MB[k][2] == 'sum'), 'same days last week') for k in ('short', 'zero', 'fill', 'canc', 'ontime', 'pngi', 'rngi', 'pkopen', 'ptopen', 'picks', 'puts', 'gi', 'hold')])
        + '</div><div style="flex:1.4"><h2 style="margin-top:0">Programme targets</h2>' + target_table() + '</div></div>'
        + '<h2>Last week and this week, day by day</h2>' + p1c + '<h2>Hourly profile</h2>' + hrw
        + '<div class="pb"></div>' + header('WEEKLY', 'Scorecard and 8-week trends', f'Week of {WL}')
        + wtab + '<h2>8-week trends</h2>' + p2
        + '<div class="pb"></div>' + header('WEEKLY', 'Exceptions and stock position', f'Week of {WL}')
        + '<h2>Pick exceptions this week</h2><div class="row"><div style="flex:2.1">' + prod_table('week', 10)
        + '</div><div style="flex:1"><div class="ct">Picks by source storage type</div>' + stype_table('week') + '</div></div>'
        + '<h2>Open work by age (now)</h2><div class="row">' + age_chart('Open outbound lines by days past planned GI', SN['out_open_age'], 230)
        + age_chart('Open inbound lines by days past planned delivery', SN['in_open_age'], 230)
        + hbar('Open warehouse tasks by process type', sorted(((p, sum(v for kk, v in SN['open_age'].items() if kk.split('|')[0] == p)) for p in {kk.split('|')[0] for kk in SN['open_age']}), key=lambda x: -x[1]), w=230, color=C[6]) + '</div>'
        + f'<p class="note">Outbound: {SN["out_open_lines"]:,} open lines on {SN["out_open_deliveries"]:,} deliveries; {SN["out_picked_not_gi"]:,} fully picked and waiting for goods issue. '
          f'Inbound: {SN["in_open_putaway"]:,} lines not put away, {SN["in_received_not_putaway"]:,} received but not put away, {SN["in_parkbay"]:,} on {FP.park_bay}. '
          f'{SN["hold_products"]:,} products have been sent to HOLD since go-live.</p>' + standing())
BODY.append(body)

# =============================== MONTHLY ===============================
wn = [f'{ddm(novweek(w)[0])}–{ddm(novweek(w)[-1])}' if len(novweek(w)) > 1 else ddm(novweek(w)[0]) for w in NOVW]
def MW(k, per_day=False): return [agg(k, novweek(w), per_day) for w in NOVW]
tiles = ''.join(tile(k, NOV, OCT, f'vs {ON}', [agg(k, novweek(w), MB[k][2] == 'sum') for w in NOVW], per_day=(MB[k][2] == 'sum'),
                     label=(MB[k][1] + (' per working day' if MB[k][2] == 'sum' else '') if k not in ('pngi', 'rngi', 'pkopen', 'ptopen') else MB[k][1] + f' ({ME})'))
                for k in ('picks', 'short', 'zero', 'fill', 'canc', 'high', 'puts', 'gi', 'gid', 'ontime', 'gilate', 'ph',
                          'pngi', 'rngi', 'pkopen', 'ptopen', 'hold', 'pi'))
r = ['<table><tr><th>Metric</th>' + ''.join(f'<th>{esc(x)}</th>' for x in wn) + f'<th>{MN}</th><th>{ON}</th><th>{MS} vs {OS}</th></tr>']
for sec, keys in [('Volume (total for the week)', ['picks', 'puts', 'gi', 'gid', 'emer', 'hold', 'pi']),
                  ('Pick quality', ['short', 'zero', 'fill', 'canc', 'high', 'ph', 'ph90']),
                  ('Outbound timeliness', ['ontime', 'gilate']),
                  ('Backlog at week end', ['pngi', 'rngi', 'pkopen', 'ptopen'])]:
    r.append(f'<tr class="sec"><td colspan="{len(wn) + 4}">{sec}</td></tr>')
    for k in keys:
        a, b = agg(k, NOV, MB[k][2] == 'sum'), agg(k, OCT, MB[k][2] == 'sum'); t, cls = delta(k, a, b)
        r.append(f'<tr><td>{esc(MB[k][1])}</td>' + ''.join(f'<td>{fv(v, MB[k][5])}</td>' for v in MW(k))
                 + f'<td><b>{fv(agg(k, NOV), MB[k][5])}</b></td><td>{fv(agg(k, OCT), MB[k][5])}</td><td class="{cls}">{esc(t)}</td></tr>')
r.append(f'</table><p class="note">Weeks run Monday to Sunday, clipped to {MN}. {MS} vs {OS} compares volumes per working day, rates pooled, and backlog at month end.</p>')
mtab = ''.join(r)
nl = [d.strftime('%-d') for d in NOV]
WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
def wdavg(k): return [S.mean([agg(k, [d]) or 0 for d in NOV if d.weekday() == i]) if any(d.weekday() == i for d in NOV) else None for i in range(7)]
body = (header('MONTHLY', f'Warehouse flash - {MY} by week', f'{MN} vs {ON} - sparkline = {MN} by week')
        + '<div class="tiles">' + tiles + '</div>'
        + '<div class="row" style="margin-top:6px"><div><h2 style="margin-top:0">Calls for the month</h2>'
        + calls([(k, agg(k, NOV, MB[k][2] == 'sum'), agg(k, OCT, MB[k][2] == 'sum'), f'in {ON}') for k in ('short', 'zero', 'fill', 'canc', 'ontime', 'gilate', 'pngi', 'rngi', 'pkopen', 'ptopen', 'picks', 'puts', 'gi', 'hold', 'ph')])
        + '</div><div style="flex:1.4"><h2 style="margin-top:0">Programme targets (now)</h2>' + target_table() + '</div></div>'
        + f'<h2>{MN} by week</h2><div class="row">'
        + bars('Volume per working day', wn, [('Picks', MW('picks', True), C[0]), ('Putaways', MW('puts', True), C[2]), ('GI lines', MW('gi', True), C[1])], w=350, h=110)
        + line('Pick quality and GI timeliness', wn, [('Short-pick rate', MW('short'), C[1], False), ('Zero-pick rate', MW('zero'), C[4], False),
                                                      ('Pick cancel rate', MW('canc'), C[3], False), ('GI on time', MW('ontime'), C[0], False)], w=350, h=110, f='p')
        + '</div><div class="row">'
        + line('Backlog at week end', wn, [('Released, not GI', MW('rngi'), C[6], False), ('Picked, not GI', MW('pngi'), C[1], False),
                                           ('Open putaway tasks', MW('ptopen'), C[2], False), ('Open pick tasks', MW('pkopen'), C[0], False)], w=350, h=110)
        + line('Pick lead time and GI lateness', wn, [('Pick lead time median (h)', MW('ph'), C[0], False), ('Median days late at GI', MW('gilate'), C[1], False)], w=350, h=110,
               sub='avg of daily values')
        + '</div>'
        + '<div class="pb"></div>' + header('MONTHLY', 'Weekly scorecard', f'{MY} by week') + mtab
        + f'<h2>{MN} day by day</h2><div class="row">'
        + bars('Picks and putaways per day', nl, [('Picks', S_('picks', NOV), C[0]), ('Putaways', S_('puts', NOV), C[2])], w=350, h=105, every=2)
        + bars('GI lines per day', nl, [('GI lines', S_('gi', NOV), C[1])], w=350, h=105, every=2, overlay=('Deliveries goods-issued', S_('gid', NOV), INK2))
        + '</div><div class="row">'
        + line('Short and zero-pick rate per day', nl, [('Short-pick rate', S_('short', NOV), C[1], False), ('Zero-pick rate', S_('zero', NOV), C[4], False)], w=350, h=105, f='p', every=2)
        + line('Backlog at end of day', nl, [('Released, not GI', S_('rngi', NOV), C[6], False), ('Picked, not GI', S_('pngi', NOV), C[1], False),
                                              ('Open putaway tasks', S_('ptopen', NOV), C[2], False), ('Open pick tasks', S_('pkopen', NOV), C[0], False)], w=350, h=105, every=2)
        + '</div>'
        + '<div class="pb"></div>' + header('MONTHLY', 'Work patterns and exceptions', f'{MY}')
        + '<h2>When the work happens</h2><div class="row">'
        + bars('Average by weekday', WD, [('Picks', wdavg('picks'), C[0]), ('Putaways', wdavg('puts'), C[2]), ('GI lines', wdavg('gi'), C[1])], w=350, h=110)
        + bars(f'Average by hour, {MN} working days', HL, [('Picks', hourly(NOV, 'pick'), C[0]), ('Putaways', hourly(NOV, 'put'), C[2]), ('GI lines', hourly(NOV, 'gi'), C[1])], w=350, h=110, every=2)
        + f'</div><h2>Pick exceptions in {MN}</h2><div class="row"><div style="flex:2.1">' + prod_table('month', 12)
        + '</div><div style="flex:1"><div class="ct">Picks by source storage type</div>' + stype_table('month') + '</div></div>'
        + '<h2>Since go-live</h2><div class="row">'
        + line('Picks and putaways per week since go-live', [ddm(w) for w in sorted({wk(d) for d in DY})],
               [('Picks', [agg('picks', rng(w, min(w + D.timedelta(6), TODAY)), True) for w in sorted({wk(d) for d in DY})], C[0], False),
                ('Putaways', [agg('puts', rng(w, min(w + D.timedelta(6), TODAY)), True) for w in sorted({wk(d) for d in DY})], C[2], False)], w=350, h=105, every=2, sub='per working day')
        + line('Backlog since go-live, weekly', [ddm(w) for w in sorted({wk(d) for d in DY})],
               [('Released, not GI', [agg('rngi', rng(w, min(w + D.timedelta(6), TODAY))) for w in sorted({wk(d) for d in DY})], C[6], False),
                ('Picked, not GI', [agg('pngi', rng(w, min(w + D.timedelta(6), TODAY))) for w in sorted({wk(d) for d in DY})], C[1], False),
                ('Open putaway tasks', [agg('ptopen', rng(w, min(w + D.timedelta(6), TODAY))) for w in sorted({wk(d) for d in DY})], C[2], False)], w=350, h=105, every=2)
        + '</div>' + standing())
BODY.append(body)

# =============================== WIP PAGE 1 ===============================
def _tbl(rows, cols):
    return '<table class="fx"><tr>' + ''.join(f'<th>{esc(c)}</th>' for c in cols) + '</tr>' + ''.join('<tr>' + ''.join(f'<td class="desc">{esc(c)}</td>' for c in r) + '</tr>' for r in rows) + '</table>'
def _stg(tot, over, h):
    return _tbl([(k, f'{n:,}', f'{over.get(k, 0):,}') for k, n in sorted(tot.items(), key=lambda x: -x[1])], ['Stage', 'Open tasks', f'Older than {h} h'])
def _old(L):
    return _tbl([(i['task'], i['product'], i['delivery'], i['stage'], i['from'], i['to'], f"{i['age_h']:.0f} h") for i in L[:10]], ['Task', 'Product', 'Delivery', 'Stage', 'From', 'To', 'Age'])
_py, _pk = DY[TODAY].get('put_final', 0), DY[TODAY].get('pick_final', 0)
_flag = lambda t, n, lo, hi: '' if lo <= n <= hi else f' <span class="pill p-w">{t} OUTSIDE range: review filter</span>'

_w = WIP['days'].get(TODAY.isoformat(), {})
_tiles = ''.join(f'<div class="t"><div class="l">{l}</div><div class="v">{v}</div><div class="c">{c}</div></div>' for l, v, c in [
    ('Inbound open tasks', f"{WIP['in_total']:,}", f"{WIP['in_over']:,} older than {WIP['in_h']} h"),
    ('Outbound open tasks', f"{WIP['out_total']:,}", f"{WIP['out_over']:,} older than {WIP['out_h']} h"),
    ('Putaways, final bin', f'{_py:,}', 'expected 700 to 900'),
    ('Picks, source bin', f'{_pk:,}', 'expected 700 to 1,500'),
    ('Short picks, source bin', f"{_w.get('short', 0):,}", f"{_w.get('zero', 0):,} zero"),
    ('Cancelled pick tasks', f"{_w.get('cancelled', 0):,}", 'created today')])
wipbody = (header('WIP', 'Work in progress and yesterday', 'Indication only')
    + '<p class="note" style="font-size:7.6pt"><b>Work in progress, needs business validation.</b> Putaway is counted at the final bin only and picks at the source bin only. Stage and final-bin definitions are inferred from storage types and are not yet confirmed.</p>'
    + '<div class="tiles" style="grid-template-columns:repeat(6,1fr);margin-top:6px">' + _tiles + '</div>'
    + _flag('Putaways', _py, 700, 900) + _flag('Picks', _pk, 700, 1500)
    + '<div class="row" style="margin-top:6px"><div><div class="ct">Inbound WIP by stage</div>' + _stg(WIP['in_stage'], WIP['in_stage_over'], WIP['in_h'])
    + '</div><div><div class="ct">Outbound WIP by stage</div>' + _stg(WIP['out_stage'], WIP['out_stage_over'], WIP['out_h']) + '</div></div>'
    + '<h2>Oldest 10 inbound tasks</h2>' + _old(WIP['oldest_in']) + '<h2>Oldest 10 outbound tasks</h2>' + _old(WIP['oldest_out']))
BODY.insert(0, wipbody)
cover = (f'<div class="cover"><div class="wm" style="font-size:26pt">GON{MARK("#04050D", 30)}T</div>'
         f'<h1>EWM warehouse flash<br>{FP.customer} {FP.site} - warehouse {FP.warehouse}</h1>'
         f'<div class="sub">{TODAY.strftime("%A %-d %B %Y")} - data to {PULL} SAST</div>'
         f'<ol><li>Daily: today against yesterday</li><li>Weekly: week to date against the same days last week</li><li>Monthly: {MY} by week, against {ON}</li></ol>'
         f'<div class="ft">Source: SAP EWM production OData, warehouse {FP.warehouse}, read-only pull.<br>'
         'Picks = HIGH, NORM, EMER tasks with a product, counted at the source bin; putaways counted at the final bin only.<br>'
         'Days are South African time (UTC+2). Weeks start Monday.</div></div>')
print(render(cover + ''.join('<div class="pb"></div>' + b for b in BODY), f'EWM_{FP.site}_Flash_{TODAY}.pdf'))
