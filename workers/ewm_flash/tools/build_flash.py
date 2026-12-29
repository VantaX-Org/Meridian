"""Management flash + findings update for the warehouse (EWM), from kpi.json.
Usage: python3 -I build_flash.py <kpi.json> <outdir>"""
import json, os, sys, datetime as D, statistics as ST
HERE = os.path.dirname(os.path.abspath(__file__))
exec(open(os.path.join(HERE, 'build_pptx.py')).read())
# same look as the 25 Nov diagnosis deck: navy/amber, Cambria/Calibri
NIGHT, COBALT, SIGNAL, PAPER = NAVY, NAVY, AMBER, PALE

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.chart import LineChart, BarChart, Reference

K = json.load(open(sys.argv[1])); OUTD = sys.argv[2]
DD, SN = K['daily'], K['snapshot']
WIP = json.load(open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), 'wip.json')))
for d, x in DD.items():
    w = WIP['days'].get(d, {}); x['put_final'] = w.get('put_final', 0); x['pick_final'] = w.get('pick_final', 0)
TODAY = D.date.fromisoformat(K['today'])
PULLED = (D.datetime.fromisoformat(K['pulled_utc']) + D.timedelta(hours=2)).strftime('%H:%M')
DAYS = [D.date.fromisoformat(d) for d in K['days']]
STAMP = TODAY.strftime('%Y-%m-%d')
def dl(d): return f"{d.day} {d.strftime('%b')}"
def v(d, k): return (DD.get(d.isoformat()) or {}).get(k) or 0

# ---------------- metrics ----------------
# kind: S sum of flow, R ratio of sums, E end-of-period backlog, A daily average
M = [  # key, label, kind, a, b, fmt, better(+1 higher, -1 lower, 0 neutral)
    ('picks', 'Picks confirmed (source bin)', 'S', 'pick_final', None, 'n', 0),
    ('short', 'Short-pick rate', 'R', 'pick_short', 'pick_conf', 'p', -1),
    ('zero', 'Zero-pick rate', 'R', 'pick_zero', 'pick_conf', 'p', -1),
    ('fill', 'Unit fill rate on picks', 'R', 'units_got', 'units_req', 'p', 1),
    ('canc', 'Pick tasks cancelled', 'S', 'pick_cancelled', None, 'n', -1),
    ('high', 'High-priority share of new picks', 'R', 'high_created', 'pick_created', 'p', -1),
    ('puts', 'Putaways confirmed (final bin)', 'S', 'put_final', None, 'n', 0),
    ('gi', 'Lines goods-issued', 'S', 'gi_lines', None, 'n', 0),
    ('ontime', 'Goods issue on time (within 1 day of plan)', 'R', 'gi_ontime', 'gi_lines', 'p', 1),
    ('pngi', 'Picked, not goods-issued (end of day)', 'E', 'out_picked_not_gi', None, 'n', -1),
    ('rngi', 'Released, not goods-issued (end of day)', 'E', 'out_released_not_gi', None, 'n', -1),
    ('pkopen', 'Open pick tasks (end of day)', 'E', 'pick_open_eod', None, 'n', -1),
    ('ptopen', 'Open putaway tasks (end of day)', 'E', 'put_open_eod', None, 'n', -1),
    ('hold', 'Tasks sent to holding area', 'S', 'hold', None, 'n', -1),
    ('pi', 'Bin counts recorded', 'S', 'pi_counted', None, 'n', 1),
    ('ph', 'Median hours, pick task created to confirmed', 'A', 'pick_hours_median', None, 'd', -1),
]
MB = {m[0]: m for m in M}

def agg(m, ds, per_day=False):
    _, _, kind, a, b, _, _ = m
    if not ds: return None
    if kind == 'S':
        t = sum(v(d, a) for d in ds); return t / len(ds) if per_day else t
    if kind == 'R':
        n = sum(v(d, b) for d in ds); return sum(v(d, a) for d in ds) / n if n else None
    if kind == 'E':
        return ST.mean(v(d, a) for d in ds) if per_day else v(ds[-1], a)
    xs = [DD[d.isoformat()].get(a) for d in ds if DD.get(d.isoformat(), {}).get(a) is not None]
    return ST.mean(xs) if xs else None

def fv(x, f):
    if x is None: return '–'
    if f == 'p': return f"{x:.1%}" if x < 0.1 else f"{x:.0%}"
    if f == 'd': return f"{x:,.1f}"
    return f"{x:,.0f}"

def judge(m, now, ref):
    """green/red/neutral colour for a value against a reference"""
    if now is None or ref is None or m[6] == 0 or now == ref: return PALE
    return GREEN if (now - ref) * m[6] > 0 else RED

MON = TODAY - D.timedelta(TODAY.weekday())
WEEK = [d for d in DAYS if d >= MON]
LWEEK = [d - D.timedelta(7) for d in WEEK]
LWFULL = [MON - D.timedelta(7 - i) for i in range(7)]
YDAY = TODAY - D.timedelta(1)
PM = TODAY.replace(day=1) - D.timedelta(1); MN = PM.strftime('%B'); MS = PM.strftime('%b')  # previous full month
NOVWD = [d for d in DAYS if (d.year, d.month) == (PM.year, PM.month) and d.weekday() < 5]
WEEKS = sorted({d - D.timedelta(d.weekday()) for d in DAYS})
def wdays(w): return [d for d in DAYS if w <= d < w + D.timedelta(7)]
NOVW = [w for w in WEEKS if (w.year, w.month) == (PM.year, PM.month) or ((w + D.timedelta(6)).year, (w + D.timedelta(6)).month) == (PM.year, PM.month)]
LAST7 = [d for d in DAYS if TODAY - D.timedelta(7) <= d < TODAY]  # last 7 complete days

FOOT = [""]
def slide(title, kicker=None, dark=False, notes=""):
    s = prs.slides.add_slide(BLANK); N[0] += 1
    bg = s.background.fill; bg.solid(); bg.fore_color.rgb = rgb(NAVY if dark else WHITE)
    if kicker: tb(s, 0.6, 0.35, 12, 0.3, kicker.upper(), 11, True, AMBER)
    if title: tb(s, 0.6, 0.62, 12.1, 0.9, title, 26, True, WHITE if dark else NAVY, HEAD)
    if not dark:
        tb(s, 0.6, 7.05, 9, 0.25, FOOT[0], 9, color=GREY)
        tb(s, 12.2, 7.05, 0.5, 0.25, str(N[0]), 9, color=GREY, align=PP_ALIGN.RIGHT)
    if notes: s.notes_slide.notes_text_frame.text = notes
    return s

def cover(title, sub):
    s = slide(None, dark=True)
    tb(s, 0.8, 0.9, 11, 0.35, f"{FP.site_long}  |  EWM WAREHOUSE {FP.warehouse}", 13, True, AMBER)
    tb(s, 0.8, 1.45, 11.5, 1.9, title, 38, True, WHITE, HEAD)
    tb(s, 0.8, 3.45, 11, 0.9, sub, 17, color=PALE)
    tb(s, 0.8, 6.75, 11, 0.3, f"Prepared {TODAY.strftime('%d %B %Y')}, data to {PULLED} SAST  |  Read-only analysis of {FP.system} client {FP.client}", 11, color=PALE)
    return s

def new_deck(foot):
    global prs, BLANK
    prs = Presentation(); prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    BLANK = prs.slide_layouts[6]; N[0] = 0; FOOT[0] = foot

def tile(s, x, y, w, h, label, val, sub, accent):
    rect(s, x, y, w, h, LIGHT); rect(s, x, y, 0.08, h, accent)
    tb(s, x + 0.22, y + 0.12, w - 0.3, 0.3, label, 10.5, True, GREY)
    tb(s, x + 0.22, y + 0.4, w - 0.3, 0.6, val, 28, True, NAVY, HEAD)
    tb(s, x + 0.22, y + 1.02, w - 0.3, 0.4, sub, 9.5, color=GREY)

DEF_NOTE = ("Picks, short and zero picks, putaways and fill rate are dated by confirmation time. Cancellations, "
            "holding-area tasks and priority share are dated by task creation. Goods issue is dated by actual goods "
            "issue; on time means issued no more than one day after the planned goods issue. Backlogs are counted at "
            "23:59 South African time. Days run midnight to midnight, South African time.")

# ---------------- root cause (rc.json from rc.py) ----------------
RC = json.load(open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), 'rc.json')))
WP = {'since': ('before', 'since'), 'week': ('lweek', 'week')}
WS = {'since': 'Since 25 Nov', 'week': 'This week'}
def wd_(k): a, b = RC['windows'][k]; return f"{dl(D.date.fromisoformat(a))}–{dl(D.date.fromisoformat(b))}"
def pc(x): return '–' if x is None else f"{x:.2f}%"
def pd_(n, k): return n / max(RC['flow'][k]['days'], 1)
def rc_rows(wins, sign):
    r = []
    for w in wins:
        for m in ('short', 'zero'):
            for x in RC[m][w]['rows']:
                c = x['contrib_pp']
                if abs(c) >= 0.05 and (sign == 0 or c * sign > 0):
                    r.append((abs(c), [WS[w], x['stype'], 'Short' if m == 'short' else 'Zero', pc(x['rate_a']), pc(x['rate_b']),
                                       f"{c:+.2f}", f"{x['picks_a']:,} → {x['picks_b']:,}"]))
    return [y for _, y in sorted(r, key=lambda t: -t[0])][:8]
def mv_rows(w, side, n_zero, n_short):
    r = []
    for m, n in (('zero', n_zero), ('short', n_short)):
        src = RC[m + '_movers'].get(w)
        if not src or not n: continue
        for x in src[side][:n]:
            if x['per_day_delta'] == 0: continue
            r.append([x['product'], (x['desc'] or '')[:26], 'Zero' if m == 'zero' else 'Short',
                      f"{x[m + '_a']:,}", f"{x[m + '_b']:,}", f"{x['per_day_delta']:+.2f}"])
    return r
def rc_bullets(w):
    """(sign, text): sign +1 = worse, -1 = better. Every number from rc.json."""
    a, b = WP[w]; fa, fb = RC['flow'][a], RC['flow'][b]; out = []
    for m, nm in (('short', 'Short-pick'), ('zero', 'Zero-pick')):
        ta, tb_ = RC[m][w]['total_a'], RC[m][w]['total_b']
        if abs(tb_ - ta) >= 0.05: out.append((1 if tb_ > ta else -1, f"{nm} rate {ta:.2f}% → {tb_:.2f}% warehouse-wide."))
    for k, nm in (('pick_cancelled', 'Pick cancellations'), ('hold', 'Tasks to the holding area')):
        x, y = pd_(fa[k], a), pd_(fb[k], b)
        if x != y: out.append((1 if y > x else -1, f"{nm}: {x:,.0f} → {y:,.0f} per day."))
    if w == 'since':
        ga, gb = fa['pngi_end'] - fa['pngi_start'], fb['pngi_end'] - fb['pngi_start']
        out.append((1 if gb > 0 else -1, f"Picked, not goods-issued backlog {fb['pngi_start']:,} → {fb['pngi_end']:,} "
                    f"({gb:+,}), against {ga:+,} in the {fa['days']} days before."))
        if gb < ga: out.append((-1, f"Backlog growth slowed from {ga / fa['days']:+,.0f} to {gb / fb['days']:+,.0f} lines per day."))
        pa, pb = fb['putopen_start'], fb['putopen_end']
        if pb != pa:
            out.append((1 if pb > pa else -1, f"Open putaway tasks {pa:,} → {pb:,} at day end. Putaway tasks created fell "
                        f"{pd_(fa['put_created'], a):,.0f} → {pd_(fb['put_created'], b):,.0f} per day, so less inbound explains part of it."))
    g = RC['gi_lateness']; ot = 'on time (<=1d)'
    x, y = pd_(g[a].get(ot, 0), a), pd_(g[b].get(ot, 0), b)
    if x != y: out.append((1 if y < x else -1, f"Lines goods-issued on time: {x:,.0f} → {y:,.0f} per day."))
    x, y = pd_(g[a].get('8-30d late', 0), a), pd_(g[b].get('8-30d late', 0), b)
    if y > x: out.append((1, f"Lines issued 8 to 30 days late: {x:,.0f} → {y:,.0f} per day. Old late lines are now going out, "
                          "which clears backlog but lowers the on-time share."))
    x, y = pd_(RC['exc'][a].get('B', 0), a), pd_(RC['exc'][b].get('B', 0), b)
    if round(x) != round(y): out.append((1 if y > x else -1, f"Pick tasks with exception code B: {x:,.0f} → {y:,.0f} per day "
                                         "(code text not in OData)."))
    if not fb['pi_counted']: out.append((1, "No bin counts in the window; none since 8 Nov."))
    return out
HUMV = "Short and zero counts exclude handling-unit moves (pick tasks with no product)."
EFF = "Effect = points this storage type adds to or removes from the warehouse-wide rate."
def rc_slide(title, kicker, w, sign, chart_fn):
    s = slide(title, kicker, notes=DEF_NOTE + " " + EFF + " " + HUMV)
    rows = rc_rows([w] if sign == 0 else ['since', 'week'], sign)
    tb(s, 0.6, 1.25, 7.4, 0.3, "Storage types that moved the pick-quality rate", 11, True, NAVY)
    table(s, 0.6, 1.55, 7.4, ['Window', 'Storage type', 'Measure', 'Rate before', 'Rate after', 'Effect (pts)', 'Picks before → after'],
          rows or [['–'] * 7], [1.15, 0.95, 0.75, 0.95, 0.95, 0.95, 1.7], size=8.5, row_h=0.27)
    y = 1.55 + 0.27 * (len(rows or [0]) + 1) + 0.2
    if sign == 0: mv = mv_rows(w, 'up', 3, 0) + mv_rows(w, 'down', 3, 0)
    else: mv = mv_rows('since', 'up' if sign > 0 else 'down', 3, 2)
    tb(s, 0.6, y, 7.4, 0.3, "Products that moved most (count before → after, change per day)", 11, True, NAVY)
    table(s, 0.6, y + 0.3, 7.4, ['Product', 'Description', 'Measure', 'Before', 'After', 'Per day'],
          mv or [['–'] * 6], [1.45, 2.55, 0.8, 0.8, 0.8, 1.0], size=8.5, row_h=0.27)
    chart_fn(s)
    bl = [(sg, t) for sg, t in rc_bullets(w) if sign == 0 or sg == sign]
    txt = [f"{'Worse: ' if sign == 0 and sg > 0 else 'Better: ' if sign == 0 else ''}{t}" for sg, t in bl]
    tb(s, 8.3, 4.0, 4.5, 2.6, [f"• {t}" for t in txt] or ['• Nothing moved in this direction.'], 9, space=2)
    tb(s, 0.6, 6.62, 12.1, 0.4, f"{EFF} {HUMV} Windows: {wd_(WP[w][0])} vs {wd_(WP[w][1])}"
       + (f"; this week {wd_('lweek')} vs {wd_('week')}." if sign else "."), 8.5, color=GREY)
    return s

# =====================================================================
# FLASH DECK
# =====================================================================
new_deck(f"{FP.site} warehouse (EWM {FP.warehouse}) management flash  |  {TODAY.strftime('%A %d %B %Y')}, data to {PULLED}")
cover(f"{FP.site} warehouse management flash", f"EWM warehouse {FP.warehouse}. Today, this week and {MN} by week, with root cause for this week's moves.")

# 1 Today -------------------------------------------------------------
s = slide(f"Daily flash: {TODAY.strftime('%A %d %B')} (to {PULLED})", "Today", notes=DEF_NOTE)
TILES = ['picks', 'short', 'zero', 'fill', 'gi', 'ontime', 'pngi', 'ptopen']
for i, k in enumerate(TILES):
    m = MB[k]; x = 0.6 + (i % 4) * 3.07; y = 1.4 + (i // 4) * 1.55
    t, yv, nv = agg(m, [TODAY]), agg(m, [YDAY]), agg(m, NOVWD, per_day=True)
    ref = nv if m[2] != 'S' else None  # partial day: no colour on counts
    tile(s, x, y, 2.9, 1.42, m[1], fv(t, m[5]),
         f"Yesterday {fv(yv, m[5])}  |  {MS} working-day avg {fv(nv, m[5])}", judge(m, t, ref))
L14 = DAYS[-14:]; cats = [dl(d) for d in L14]
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 0.6, 4.55, 6.1, 2.45, cats,
      [('Picks confirmed (source bin)', [v(d, 'pick_final') for d in L14]), ('Lines goods-issued', [v(d, 'gi_lines') for d in L14])],
      [NAVY, AMBER], title='Last 14 days: picks and goods issue', size=9)
chart(s, XL_CHART_TYPE.LINE_MARKERS, 6.9, 4.55, 5.85, 2.45, cats,
      [('Picked, not issued', [v(d, 'out_picked_not_gi') for d in L14]),
       ('Open putaway tasks', [v(d, 'put_open_eod') for d in L14])],
      [RED, SLATE], title='Backlogs at day end', size=9)

# 2 This week ---------------------------------------------------------
wk_lbl = f"{dl(MON)} to {dl(TODAY)}"
s = slide(f"This week ({wk_lbl}) against the same days last week", "This week", notes=DEF_NOTE)
cols = ['Measure'] + [d.strftime('%a %d') for d in WEEK] + ['Week to date', 'Same days last week', 'Last full week']
rows, fills = [], {}
for r, m in enumerate(M):
    wtd, lw = agg(m, WEEK), agg(m, LWEEK)
    rows.append([m[1]] + [fv(agg(m, [d]), m[5]) for d in WEEK] + [fv(wtd, m[5]), fv(lw, m[5]), fv(agg(m, LWFULL), m[5])])
    c = judge(m, wtd, lw)
    if c != PALE: fills[(r, len(WEEK) + 1)] = 'DCEFE3' if c == GREEN else 'F6D5CE'
nw = len(WEEK)
table(s, 0.6, 1.35, 8.6, cols, rows, [3.2] + [0.9] * nw + [1.05, 1.15, 1.05][:3] if nw else [3.2, 1.05, 1.15, 1.05],
      size=8.5, row_h=0.29, fills=lambda r, c: fills.get((r, c)))
wd = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 9.4, 1.35, 3.4, 2.75, wd[:max(nw, 1)],
      [('This week', [v(d, 'pick_final') for d in WEEK]), ('Last week', [v(d, 'pick_final') for d in LWEEK])],
      [NAVY, PALE], title='Picks confirmed by day', size=9)
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 9.4, 4.2, 3.4, 2.75, wd[:max(nw, 1)],
      [('This week', [v(d, 'gi_lines') for d in WEEK]), ('Last week', [v(d, 'gi_lines') for d in LWEEK])],
      [AMBER, PALE], title='Lines goods-issued by day', size=9)

# 3 Month by week (table) ---------------------------------------------
def wl(w): return f"{dl(w)}" + ('*' if w + D.timedelta(6) > TODAY else '')
s = slide(f"{MN} week by week: volumes, rates and backlogs", "Previous month, by week",
          notes=DEF_NOTE + " * marks a week still in progress.")
cols = ['Measure'] + [f"Wk {wl(w)}" for w in NOVW]
rows = [[m[1]] + [fv(agg(m, wdays(w)), m[5]) for w in NOVW] for m in M]
table(s, 0.6, 1.35, 12.1, cols, rows, [4.1] + [8.0 / len(NOVW)] * len(NOVW), size=9, row_h=0.29)

# 4 Month by week (charts) --------------------------------------------
s = slide(f"{MN} by week in charts", "Previous month, by week", notes=DEF_NOTE)
wc = [wl(w) for w in NOVW]
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 0.6, 1.35, 6.0, 2.75, wc,
      [('Picks confirmed', [agg(MB['picks'], wdays(w)) for w in NOVW]),
       ('Putaways confirmed', [agg(MB['puts'], wdays(w)) for w in NOVW]),
       ('Lines goods-issued', [agg(MB['gi'], wdays(w)) for w in NOVW])],
      [NAVY, SLATE, AMBER], labels=True, title='Weekly volumes', size=9)
chart(s, XL_CHART_TYPE.LINE_MARKERS, 6.8, 1.35, 5.95, 2.75, wc,
      [(MB[k][1], [round(agg(MB[k], wdays(w)) or 0, 3) for w in NOVW]) for k in ('short', 'zero', 'high')],
      [RED, AMBER, SLATE], labels=True, fmt='0%', title='Pick quality and priority rates', size=9)
chart(s, XL_CHART_TYPE.LINE_MARKERS, 0.6, 4.2, 6.0, 2.8, wc,
      [(MB[k][1].replace(' (end of day)', ' (week end)'), [agg(MB[k], wdays(w)) for w in NOVW]) for k in ('pngi', 'rngi', 'ptopen')],
      [RED, AMBER, SLATE], labels=True, title='Backlogs at week end', size=9)
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 6.8, 4.2, 5.95, 2.8, wc,
      [('Goods issue on time', [round(agg(MB['ontime'], wdays(w)) or 0, 3) for w in NOVW]),
       ('Unit fill rate', [round(agg(MB['fill'], wdays(w)) or 0, 3) for w in NOVW])],
      [GREEN, NAVY], labels=True, fmt='0%', title='Service rates', size=9)

# 5 Scorecard ---------------------------------------------------------
NM = 'Not measured in this extract'
l7 = lambda k: agg(MB[k], LAST7)
gi7 = agg(MB['ontime'], LAST7)
SCB = FP.scorecard
SC = [  # id, KPI, baseline, now (number or None), now text, P1 target value, P1 text, stable text, better
    ('K01', 'Late goods issue share (last 7 days)', SCB['K01']['base'], None if gi7 is None else 1 - gi7, 'p', SCB['K01']['p1'], SCB['K01']['p1_txt'], SCB['K01']['stable'], -1),
    ('K02', 'Picked, not goods-issued (now)', SCB['K02']['base'], SN['out_picked_not_gi'], 'n', SCB['K02']['p1'], SCB['K02']['p1_txt'], SCB['K02']['stable'], -1),
    ('K03', 'Zero-quantity picks (last 7 days)', SCB['K03']['base'], sum(v(d, 'pick_zero') for d in LAST7), 'n', SCB['K03']['p1'], SCB['K03']['p1_txt'], SCB['K03']['stable'], -1),
    ('K04', 'Short picks (last 7 days)', SCB['K04']['base'], sum(v(d, 'pick_short') for d in LAST7), 'n', SCB['K04']['p1'], SCB['K04']['p1_txt'], SCB['K04']['stable'], -1),
    ('K05', 'Bin counts recorded (last 7 days, proxy for accuracy)', SCB['K05']['base'], sum(v(d, 'pi_counted') for d in LAST7), 'n', SCB['K05']['p1'], SCB['K05']['p1_txt'], SCB['K05']['stable'], 1),
    ('K06', 'Putaway tasks older than 1 day (now)', SCB['K06']['base'], SN['put_open_over_1d'], 'n', SCB['K06']['p1'], SCB['K06']['p1_txt'], SCB['K06']['stable'], -1),
    ('K07', 'Inbound lines more than 30 days past plan (now)', SCB['K07']['base'], SN['in_open_age'].get('>30d', 0), 'n', SCB['K07']['p1'], SCB['K07']['p1_txt'], SCB['K07']['stable'], -1),
    ('K13', 'High-priority share of new picks (last 7 days)', SCB['K13']['base'], l7('high'), 'p', SCB['K13']['p1'], SCB['K13']['p1_txt'], SCB['K13']['stable'], -1),
]
for k, t in [('K08', 'Failed interface queues'), ('K09', 'ECC/EWM stock differences'), ('K10', 'Products missing volume/weight'),
             ('K11', 'Counter wait'), ('K12', 'Containers on demurrage'), ('K14', 'Print failures'),
             ('K15', 'Branch receipts failing (code 3)'), ('K16', 'Critical/high problems open')]:
    SC.append((k, t, None, None, 'n', None, '', '', 0))
SC.sort(key=lambda r: r[0])
BASE_TXT, P1_TXT, STABLE_TXT = FP.base_txt, FP.p1_txt, FP.stable_txt
def sc_rows():
    out = []
    for i, b, nw_, f, p1, p1t, st_, bt in [(r[0], r[2], r[3], r[4], r[5], r[6], r[7], r[8]) for r in SC]:
        name = next(r[1] for r in SC if r[0] == i)
        if nw_ is None and b is None:
            out.append([i, name, BASE_TXT.get(i, ''), NM, '', P1_TXT.get(i, '—'), STABLE_TXT.get(i, '—'), '—']); continue
        trend = '—' if nw_ == b else ('Improved' if (nw_ - b) * bt > 0 else 'Deteriorated')
        met = 'Met' if (nw_ - p1) * bt >= 0 else 'Not met'
        out.append([i, name, fv(b, f), fv(nw_, f), trend, p1t, st_, met])
    return out
SCR = sc_rows()
s = slide("Programme scorecard against the optimisation targets", "KPI scorecard",
          notes="Baselines and targets from the optimisation programme workbook, KPIs sheet. " + DEF_NOTE)
def scf(r, c):
    t = SCR[r][c]
    return {'Improved': 'DCEFE3', 'Met': 'DCEFE3', 'Deteriorated': 'F6D5CE', 'Not met': 'F6D5CE'}.get(t)
table(s, 0.6, 1.3, 12.1, ['ID', 'KPI', 'Baseline', 'Now', 'Since baseline', 'Phase 1 target', 'Stable target', 'Phase 1'],
      SCR, [0.55, 4.6, 1.3, 1.6, 1.25, 1.25, 0.95, 0.6], size=9, row_h=0.32, fills=scf)
tb(s, 0.6, 6.45, 12.1, 0.3, "K03 and K04 baselines restated with handling-unit moves excluded (pick tasks with no product). "
   "Targets are unchanged and were set against the old count, so K03 and K04 targets now read easier than intended.", 9, color=GREY)
tb(s, 0.6, 6.75, 12.1, 0.3, "K08 to K12 and K14 to K16 need ECC queues, branch, yard and print logs. EWM OData does not hold them, "
   "so this extract does not refresh them.", 9, color=GREY)
def ch_week(s):
    g = RC['gi_lateness']; ks = ['on time (<=1d)', '2-7d late', '8-30d late', '>30d late']
    chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 8.3, 1.25, 4.5, 2.6, ['On time', '2-7 days', '8-30 days', '>30 days'],
          [('Same days last week', [round(pd_(g['lweek'].get(k, 0), 'lweek')) for k in ks]),
           ('This week', [round(pd_(g['week'].get(k, 0), 'week')) for k in ks])], [SLATE, AMBER], labels=True,
          title='Lines goods-issued per day by lateness', size=8)
nd = RC['flow']['week']['days']
rc_slide(f"What moved this week: {nd} days against the same {nd} days last week", "Root cause, this week", 'week', 0, ch_week)
s = slide("Work in progress: indication report", "Needs business validation")
tb(s, 0.6, 1.4, 12.1, 0.4, "Putaway is counted at the final bin only and picks at the source bin only. Stage definitions are inferred from storage types.", 12, color=GREY)
_w = WIP['days'].get(TODAY.isoformat(), {})
for i, (l, val, sub, a) in enumerate([("Inbound open tasks", WIP['in_total'], f"{WIP['in_over']:,} older than {WIP['in_h']} h", AMBER), ("Outbound open tasks", WIP['out_total'], f"{WIP['out_over']:,} older than {WIP['out_h']} h", AMBER),
        ("Putaways, final bin", _w.get('put_final', 0), "expected 700 to 900", NAVY), ("Picks, source bin", _w.get('pick_final', 0), "expected 700 to 1,500", NAVY)]):
    tile(s, 0.6 + i * 3.08, 1.95, 2.9, 1.45, l, f"{val:,}", sub, a)
_st = [(k, f"{n:,}", f"{WIP['in_stage_over'].get(k, 0):,}") for k, n in sorted(WIP['in_stage'].items(), key=lambda x: -x[1])]
_so = [(k, f"{n:,}", f"{WIP['out_stage_over'].get(k, 0):,}") for k, n in sorted(WIP['out_stage'].items(), key=lambda x: -x[1])]
table(s, 0.6, 3.65, 6.0, ["Inbound stage", "Open", f"> {WIP['in_h']} h"], _st, [3.6, 1.2, 1.2], size=9, row_h=0.32)
table(s, 6.8, 3.65, 5.9, ["Outbound stage", "Open", f"> {WIP['out_h']} h"], _so, [3.5, 1.2, 1.2], size=9, row_h=0.32)
FLASH = os.path.join(OUTD, f"EWM_{FP.site}_Management_Flash_{STAMP}.pptx"); prs.save(FLASH)

# =====================================================================
# FINDINGS UPDATE DECK
# =====================================================================
B = FP.B  # published baseline values
B25 = D.date(2026, 11, 25)
SINCE = [d for d in DAYS if d > B25]
BEFORE = [d for d in DAYS if B25 - D.timedelta(7) < d <= B25]
FU = [  # label, baseline, now, fmt, better, note
    ('Lines picked but not goods-issued', B['pngi'], SN['out_picked_not_gi'], 'n', -1, 'Point in time'),
    ('Open outbound lines', B['open_lines'], SN['out_open_lines'], 'n', -1, 'Point in time'),
    ('Open outbound deliveries', B['open_dlv'], SN['out_open_deliveries'], 'n', -1, 'Point in time'),
    ('Goods issues later than plan (since go-live)', B['late'], SN['gi_late_share'], 'p', -1, 'Cumulative, moves slowly'),
    ('Median days late at goods issue (since go-live)', B['late_med'], SN['gi_median_late_days'], 'd', -1, 'Cumulative'),
    ('Received but not put away', B['rnp'], SN['in_received_not_putaway'], 'n', -1, 'Point in time'),
    ('Open putaway lines (inbound)', B['open_put'], SN['in_open_putaway'], 'n', -1, 'Point in time'),
    (f'Lines on staging bay {FP.park_bay}', B['park'], SN['in_parkbay'], 'n', -1, 'Point in time'),
    ('Inbound lines more than 30 days past plan', B['in30'], SN['in_open_age'].get('>30d', 0), 'n', -1, 'Point in time'),
    ('Putaway tasks open more than 1 day', B['put1'], SN['put_open_over_1d'], 'n', -1, 'Point in time'),
    ('Picks confirmed with zero quantity (since go-live; 25 Nov restated)', B['zero'], SN['picks_zero_total'], 'n', -1, 'Cumulative'),
    ('Picks flagged short (since go-live; 25 Nov restated)', B['short'], SN['picks_short_total'], 'n', -1, 'Cumulative'),
    ('Pick tasks cancelled (since go-live; 25 Nov restated)', B['canc'], SN['picks_cancelled_total'], 'n', -1, 'Cumulative'),
    ('Products sent to holding area (since go-live)', B['hold'], SN['hold_products'], 'n', -1, 'Cumulative'),
    ('Bin counts after 8 Nov', B['pi'], SN['pi_counted_after_8nov'], 'n', 1, 'Cumulative'),
]
RATES = [(MB[k][1], agg(MB[k], BEFORE, per_day=True) if MB[k][2] in 'SE' else agg(MB[k], BEFORE),
          agg(MB[k], SINCE, per_day=True) if MB[k][2] in 'SE' else agg(MB[k], SINCE), MB[k][5], MB[k][6])
         for k in ('picks', 'short', 'zero', 'fill', 'canc', 'high', 'puts', 'gi', 'ontime', 'pi')]
def verdict(b, n, bt):
    if b is None or n is None or bt == 0 or n == b: return 'No change' if n == b else '—'
    return 'Improved' if (n - b) * bt > 0 else 'Deteriorated'
def chg(b, n, f):
    if b is None or n is None: return '–'
    d = n - b
    return f"{d * 100:+.0f} pts" if f == 'p' else f"{d:+,.1f}" if f == 'd' else f"{d:+,.0f}"
FUR = [[l, fv(b, f), fv(n, f), chg(b, n, f), 'Grew' if note == 'Cumulative' and f == 'n' and bt == -1 else verdict(b, n, bt), note]
       for l, b, n, f, bt, note in FU]
RTR = [[l, fv(b, f), fv(n, f), chg(b, n, f), verdict(b, n, bt)] for l, b, n, f, bt in RATES]
imp = [r[0] for r in FUR + RTR if r[4] == 'Improved']; det = [r[0] for r in FUR + RTR if r[4] in ('Deteriorated', 'Grew')]

new_deck(f"{FP.site} warehouse (EWM {FP.warehouse}) findings update  |  25 November baseline to {TODAY.strftime('%d %B %Y')} {PULLED}")
cover("Findings update since the 25 November diagnosis", f"EWM warehouse {FP.warehouse}. Each finding against today's extract, with root cause for what got worse and what got better.")
s = slide(f"Findings update: what has moved since the 25 November diagnosis", "Summary", notes=DEF_NOTE)
stat(s, 0.6, 1.5, 3.8, f"{len(imp)}", "measures improved", GREEN)
stat(s, 4.6, 1.5, 3.8, f"{len(det)}", "measures deteriorated or still growing", RED)
stat(s, 8.6, 1.5, 4.0, fv(SN['out_picked_not_gi'], 'n'), f"lines picked, not issued (2,817 on 25 Nov)", NAVY)
tb(s, 0.6, 3.3, 5.9, 0.35, "Improved", 14, True, GREEN)
tb(s, 0.6, 3.7, 5.9, 3.2, [f"• {x}" for x in imp] or ['• None'], 11, space=3)
tb(s, 6.8, 3.3, 5.9, 0.35, "Deteriorated or still growing", 14, True, RED)
tb(s, 6.8, 3.7, 5.9, 3.2, [f"• {x}" for x in det] or ['• None'], 11, space=3)

s = slide("Each 25 November finding against today's extract", "Baseline against now", notes=DEF_NOTE)
def fuf(r, c):
    return {'Improved': 'DCEFE3', 'Deteriorated': 'F6D5CE', 'Grew': 'FBE9CC'}.get(FUR[r][c]) if c == 4 else None
table(s, 0.6, 1.3, 12.1, ['Finding', '25 Nov', 'Now', 'Change', 'Verdict', 'Basis'], FUR,
      [5.0, 1.3, 1.3, 1.3, 1.4, 1.8], size=9, row_h=0.3, fills=fuf)
tb(s, 0.6, 6.55, 12.1, 0.45, "Cumulative counts can only grow; read them with the daily rates on the next slide. Interface findings "
   "(474 stuck transfers, 92 deliveries not in EWM) are not refreshed: they need ECC queue access, which EWM OData does not give.", 9, color=GREY)

s = slide("Daily rates in the week before 25 November and since", "Rates before and after", notes=DEF_NOTE)
def rtf(r, c): return {'Improved': 'DCEFE3', 'Deteriorated': 'F6D5CE'}.get(RTR[r][c]) if c == 4 else None
table(s, 0.6, 1.3, 7.6, [f'Measure (per day)', f'{dl(BEFORE[0])}–{dl(BEFORE[-1])}', f'{dl(SINCE[0])}–{dl(SINCE[-1])}', 'Change', 'Verdict'],
      RTR, [3.4, 1.1, 1.1, 0.9, 1.1], size=9, row_h=0.36, fills=rtf)
D30 = [d for d in DAYS if d >= B25 - D.timedelta(14)]
chart(s, XL_CHART_TYPE.LINE_MARKERS, 8.4, 1.3, 4.4, 2.8, [dl(d) for d in D30],
      [('Short-pick rate', [round(agg(MB['short'], [d]) or 0, 3) for d in D30]),
       ('Zero-pick rate', [round(agg(MB['zero'], [d]) or 0, 3) for d in D30])], [RED, AMBER], fmt='0%', title='Pick quality by day', size=8)
chart(s, XL_CHART_TYPE.LINE_MARKERS, 8.4, 4.2, 4.4, 2.8, [dl(d) for d in D30],
      [('Goods issue on time', [round(agg(MB['ontime'], [d]) or 0, 3) for d in D30])], [GREEN], legend=False,
      fmt='0%', title='Goods issue on time by day', size=8)

s = slide("Weekly activity since go-live, now including the last week", "Weekly trend", notes=DEF_NOTE + " Recomputed from today's extract.")
wk = [wl(w) for w in WEEKS]
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 0.6, 1.3, 12.1, 2.85, wk,
      [('Picks confirmed', [agg(MB['picks'], wdays(w)) for w in WEEKS]), ('Pick tasks cancelled', [agg(MB['canc'], wdays(w)) for w in WEEKS]),
       ('Putaways confirmed', [agg(MB['puts'], wdays(w)) for w in WEEKS]), ('Lines goods-issued', [agg(MB['gi'], wdays(w)) for w in WEEKS])],
      [NAVY, RED, SLATE, AMBER], title='Weekly volumes', size=9)
chart(s, XL_CHART_TYPE.LINE_MARKERS, 0.6, 4.25, 12.1, 2.75, wk,
      [('Picked, not issued (week end)', [agg(MB['pngi'], wdays(w)) for w in WEEKS]),
       ('Released, not issued (week end)', [agg(MB['rngi'], wdays(w)) for w in WEEKS])],
      [RED, AMBER], labels=True, title='Goods issue backlog at week end', size=9)

s = slide("Open work by age: 25 November against now", "Ageing", notes=DEF_NOTE)
BA = {'1011': [374, 214, 534, 232], '3060': [238, 118, 194, 73], 'HIGH': [509, 191, 152, 2], 'NORM': [116, 91, 4, 0]}
BK = ['0-2d', '3-7d', '8-30d', '>30d']
NAMES = {'1011': 'Putaway (1011)', '3060': 'Putaway of handling units (3060)', 'HIGH': 'Pick, high priority', 'NORM': 'Pick, normal priority'}
AG = [[NAMES[p]] + [f"{b:,} → {SN['open_age'].get(f'{p}|{k}', 0):,}" for b, k in zip(BA[p], BK)] +
      [f"{sum(BA[p]):,} → {sum(SN['open_age'].get(f'{p}|{k}', 0) for k in BK):,}"] for p in BA]
table(s, 0.6, 1.3, 12.1, ['Open warehouse tasks (25 Nov → now)', '0-2 days', '3-7 days', '8-30 days', 'More than 30 days', 'Total'],
      AG, [3.6, 1.7, 1.7, 1.7, 1.7, 1.7], size=10, row_h=0.36)
IB = {'future': 4728, '0-2d': 1431, '3-7d': 407, '8-30d': 1828, '>30d': 2047}
ia = SN['in_open_age']; oa = SN['out_open_age']
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 0.6, 3.4, 6.0, 3.55, ['Future', '0-2 days', '3-7 days', '8-30 days', '>30 days'],
      [('25 Nov', [IB[k] for k in IB]), ('Now', [ia.get(k, 0) for k in IB])], [PALE, NAVY], labels=True,
      title='Open inbound lines against planned date', size=9)
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 6.8, 3.4, 5.95, 3.55, ['Future', '0-2 days', '3-7 days', '8-30 days', '>30 days', 'No date'],
      [('Now', [oa.get(k, 0) for k in ('future', '0-2d', '3-7d', '8-30d', '>30d', 'no date')])], [AMBER], legend=False, labels=True,
      title='Open outbound lines against planned goods issue (now)', size=9)
def ch_late(s):
    g = RC['gi_lateness']; ks = ['on time (<=1d)', '2-7d late', '8-30d late', '>30d late']
    chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 8.3, 1.25, 4.5, 2.6, ['On time', '2-7 days', '8-30 days', '>30 days'],
          [(f"Before ({wd_('before')})", [round(pd_(g['before'].get(k, 0), 'before')) for k in ks]),
           (f"Since ({wd_('since')})", [round(pd_(g['since'].get(k, 0), 'since')) for k in ks])], [SLATE, AMBER], labels=True,
          title='Lines goods-issued per day by lateness', size=8)
def ch_put(s):
    chart(s, XL_CHART_TYPE.LINE_MARKERS, 8.3, 1.25, 4.5, 2.6, [dl(d) for d in D30],
          [('Open putaway tasks', [v(d, 'put_open_eod') for d in D30])], [COBALT], legend=False,
          title='Open putaway tasks at day end', size=8)
rc_slide("What drove the deterioration since 25 November", "Root cause: deterioration", 'since', 1, ch_late)
rc_slide("What drove the improvement since 25 November", "Root cause: improvement", 'since', -1, ch_put)
UPD = os.path.join(OUTD, f"EWM_{FP.site}_Findings_Update_{STAMP}.pptx"); prs.save(UPD)

# =====================================================================
# WORKBOOKS
# =====================================================================
HF = PatternFill('solid', fgColor=NAVY); HFont = Font(bold=True, color=WHITE, name=BODY); BF = Font(name=BODY)
def sheet(wb, title, head, rows, note=None, widths=None):
    ws = wb.create_sheet(title); r0 = 1
    ws.cell(1, 1, title).font = Font(bold=True, size=14, color=NAVY, name=HEAD)
    if note: ws.cell(2, 1, note).font = Font(italic=True, color=GREY, name=BODY); r0 = 2
    r0 += 2
    for c, h in enumerate(head, 1):
        x = ws.cell(r0, c, h); x.fill = HF; x.font = HFont; x.alignment = Alignment(wrap_text=True, vertical='center')
    for i, row in enumerate(rows, 1):
        for c, val in enumerate(row, 1): ws.cell(r0 + i, c, val).font = BF
    for c, w in enumerate(widths or [44] + [14] * (len(head) - 1), 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width = w
    ws.freeze_panes = ws.cell(r0 + 1, 2)
    return ws, r0
def raw(m, x):
    return None if x is None else round(x, 4) if m[5] == 'p' else round(x, 1)
def fmt_col(ws, r0, n, col, f):
    for r in range(r0 + 1, r0 + n + 1):
        ws.cell(r, col).number_format = '0.0%' if f == 'p' else '#,##0.0' if f == 'd' else '#,##0'

wb = openpyxl.Workbook(); wb.remove(wb.active)
ws, r0 = sheet(wb, 'Daily', ['Measure', f'Today {dl(TODAY)} (to {PULLED})', f'Yesterday {dl(YDAY)}', f'{MS} working-day avg'],
               [[m[1], raw(m, agg(m, [TODAY])), raw(m, agg(m, [YDAY])), raw(m, agg(m, NOVWD, per_day=True))] for m in M], DEF_NOTE)
for i, m in enumerate(M, 1):
    for c in (2, 3, 4): ws.cell(r0 + i, c).number_format = '0.0%' if m[5] == 'p' else '#,##0.0' if m[5] == 'd' else '#,##0'
ws, r0 = sheet(wb, 'This Week', ['Measure'] + [d.strftime('%a %d %b') for d in WEEK] + ['Week to date', 'Same days last week', 'Last full week'],
               [[m[1]] + [raw(m, agg(m, [d])) for d in WEEK] + [raw(m, agg(m, WEEK)), raw(m, agg(m, LWEEK)), raw(m, agg(m, LWFULL))] for m in M], DEF_NOTE)
for i, m in enumerate(M, 1):
    for c in range(2, len(WEEK) + 5): ws.cell(r0 + i, c).number_format = '0.0%' if m[5] == 'p' else '#,##0.0' if m[5] == 'd' else '#,##0'
ws, r0 = sheet(wb, 'Month by Week', ['Measure'] + [f"Week of {wl(w)}" for w in NOVW],
               [[m[1]] + [raw(m, agg(m, wdays(w))) for w in NOVW] for m in M], DEF_NOTE + ' * week in progress.')
for i, m in enumerate(M, 1):
    for c in range(2, len(NOVW) + 2): ws.cell(r0 + i, c).number_format = '0.0%' if m[5] == 'p' else '#,##0.0' if m[5] == 'd' else '#,##0'
sheet(wb, 'Scorecard', ['ID', 'KPI', 'Baseline', 'Now', 'Since baseline', 'Phase 1 target', 'Stable target', 'Phase 1'], SCR,
      'Baselines and targets from the optimisation programme workbook.', [6, 50, 16, 26, 14, 16, 14, 10])
DK = [m for m in M]
ws, r0 = sheet(wb, 'Daily Data', ['Date', 'Weekday'] + [m[1] for m in DK],
               [[d, d.strftime('%a')] + [raw(m, agg(m, [d])) for m in DK] for d in DAYS], DEF_NOTE, [12, 9] + [14] * len(DK))
for i in range(1, len(DAYS) + 1):
    ws.cell(r0 + i, 1).number_format = 'dd mmm yyyy'
    for j, m in enumerate(DK, 3):
        ws.cell(r0 + i, j).number_format = '0.0%' if m[5] == 'p' else '#,##0.0' if m[5] == 'd' else '#,##0'
lc = LineChart(); lc.title = 'Daily backlogs'; lc.height, lc.width = 9, 24
for k in ('pngi', 'rngi', 'ptopen'):
    col = 3 + DK.index(MB[k]); lc.add_data(Reference(ws, min_col=col, min_row=r0, max_row=r0 + len(DAYS)), titles_from_data=True)
lc.set_categories(Reference(ws, min_col=1, min_row=r0 + 1, max_row=r0 + len(DAYS))); ws.add_chart(lc, f"B{r0 + len(DAYS) + 3}")
bc = BarChart(); bc.title = 'Daily picks and goods issue'; bc.height, bc.width = 9, 24
for k in ('picks', 'gi'):
    col = 3 + DK.index(MB[k]); bc.add_data(Reference(ws, min_col=col, min_row=r0, max_row=r0 + len(DAYS)), titles_from_data=True)
bc.set_categories(Reference(ws, min_col=1, min_row=r0 + 1, max_row=r0 + len(DAYS))); ws.add_chart(bc, f"B{r0 + len(DAYS) + 23}")
DEFS = [(m[1], {'S': 'Count in the period', 'R': 'Ratio of period totals', 'E': 'Value at the end of the period (23:59)',
                'A': 'Average of daily values'}[m[2]]) for m in M] + [
    ('Short pick', 'Pick confirmed with a difference quantity, or actual below target'),
    ('Zero pick', 'Pick confirmed with actual quantity 0'),
    ('Released, not goods-issued', 'Delivery line with a pick task created and no goods issue yet'),
    ('Picked, not goods-issued', 'Delivery line whose last pick is confirmed and no goods issue yet'),
    ('Source', f"{FP.system} (EWM prod) client {FP.client}, warehouse {FP.warehouse}, OData extract {TODAY} {PULLED} SAST. Read-only."),
    ('Not covered', 'Interface queues, ECC/EWM stock differences, counter wait, demurrage, print failures, branch receipts: not in EWM OData.')]
sheet(wb, 'Definitions', ['Term', 'Definition'], DEFS, DEF_NOTE, [44, 110])
_cols = ['Task', 'Product', 'Delivery', 'Stage', 'From', 'To', 'Age (h)']
_r = lambda L: [[i['task'], i['product'], i['delivery'], i['stage'], i['from'], i['to'], i['age_h']] for i in L]
sheet(wb, 'Work in progress', ['Stage', 'Open tasks', 'Older than threshold'], [[f'In: {k}', n, WIP['in_stage_over'].get(k, 0)] for k, n in WIP['in_stage'].items()] + [[f'Out: {k}', n, WIP['out_stage_over'].get(k, 0)] for k, n in WIP['out_stage'].items()],
      f"Indication, needs business validation. Thresholds: inbound {WIP['in_h']} h, outbound {WIP['out_h']} h.", [46, 14, 20])
sheet(wb, 'Oldest inbound', _cols, _r(WIP['oldest_in']), None, [14, 18, 14, 36, 16, 16, 10])
sheet(wb, 'Oldest outbound', _cols, _r(WIP['oldest_out']), None, [14, 18, 14, 36, 16, 16, 10])
sheet(wb, 'Short-picked bins', ['Storage type', 'Bin', 'Short picks'], [[b['type'], b['bin'], b['short']] for b in WIP['short_bins']], 'Source bins, yesterday.', [16, 20, 14])
FX = os.path.join(OUTD, f"EWM_{FP.site}_Management_Flash_{STAMP}.xlsx"); wb.save(FX)

wb = openpyxl.Workbook(); wb.remove(wb.active)
ws, r0 = sheet(wb, 'Baseline vs Now', ['Finding', '25 Nov', 'Now', 'Change', 'Verdict', 'Basis'],
               [[l, b, n, None, r[4], note] for (l, b, n, f, bt, note), r in zip(FU, FUR)],
               'Published 25 Nov values against today. Change = Now minus 25 Nov.', [50, 12, 12, 12, 14, 24])
for i, (_, _, _, f, _, _) in enumerate(FU, 1):
    ws.cell(r0 + i, 4, f"=C{r0 + i}-B{r0 + i}")
    for c in (2, 3, 4): ws.cell(r0 + i, c).number_format = '0.0%' if f == 'p' else '#,##0.0' if f == 'd' else '#,##0'
ws, r0 = sheet(wb, 'Rates Before and After', ['Measure (per day)', f'{dl(BEFORE[0])}–{dl(BEFORE[-1])}', f'{dl(SINCE[0])}–{dl(SINCE[-1])}', 'Change', 'Verdict'],
               [[l, b, n, None, r[4]] for (l, b, n, f, bt), r in zip(RATES, RTR)], DEF_NOTE, [44, 16, 16, 12, 14])
for i, (_, _, _, f, _) in enumerate(RATES, 1):
    ws.cell(r0 + i, 4, f"=C{r0 + i}-B{r0 + i}")
    for c in (2, 3, 4): ws.cell(r0 + i, c).number_format = '0.0%' if f == 'p' else '#,##0.0'
ws, r0 = sheet(wb, 'Weekly Since Go-Live', ['Week of'] + [m[1] for m in M],
               [[w] + [raw(m, agg(m, wdays(w))) for m in M] for w in WEEKS], DEF_NOTE + ' Recomputed from today\'s extract.', [12] + [14] * len(M))
for i in range(1, len(WEEKS) + 1):
    ws.cell(r0 + i, 1).number_format = 'dd mmm'
    for j, m in enumerate(M, 2): ws.cell(r0 + i, j).number_format = '0.0%' if m[5] == 'p' else '#,##0.0' if m[5] == 'd' else '#,##0'
lc = LineChart(); lc.title = 'Goods issue backlog at week end'; lc.height, lc.width = 9, 24
for k in ('pngi', 'rngi'):
    col = 2 + M.index(MB[k]); lc.add_data(Reference(ws, min_col=col, min_row=r0, max_row=r0 + len(WEEKS)), titles_from_data=True)
lc.set_categories(Reference(ws, min_col=1, min_row=r0 + 1, max_row=r0 + len(WEEKS))); ws.add_chart(lc, f"B{r0 + len(WEEKS) + 3}")
sheet(wb, 'Ageing Then vs Now', ['Open warehouse tasks', '0-2 days', '3-7 days', '8-30 days', 'More than 30 days', 'Total'], AG,
      'Each cell: 25 Nov → now.', [36, 16, 16, 16, 18, 16])
sheet(wb, 'Inbound and Outbound Age', ['Age against plan', 'Inbound 25 Nov', 'Inbound now', 'Outbound now'],
      [[lab, IB.get(k), ia.get(k, 0), oa.get(k, 0)] for lab, k in [('Future', 'future'), ('0-2 days', '0-2d'), ('3-7 days', '3-7d'),
                                                                   ('8-30 days', '8-30d'), ('More than 30 days', '>30d'), ('No date', 'no date')]],
      None, [24, 16, 16, 16])
sheet(wb, 'Definitions', ['Term', 'Definition'], DEFS, DEF_NOTE, [44, 110])
UX = os.path.join(OUTD, f"EWM_{FP.site}_Findings_Update_{STAMP}.xlsx"); wb.save(UX)
print('\n'.join([FLASH, UPD, FX, UX]))
print('improved', imp); print('deteriorated', det)
