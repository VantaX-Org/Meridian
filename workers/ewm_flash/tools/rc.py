"""Root-cause aggregates: what moved each KPI between two windows. SAST days.
Usage: python3 -I rc.py <datadir> <kpi.json> <out.json>"""
import json, sys, collections as C, datetime as D

dd, kp, outp = sys.argv[1:4]
K = json.load(open(kp)); TODAY = D.date.fromisoformat(K['today'])
TZ = D.timedelta(hours=2)
def dt(s):
    if not s: return None
    try: return D.datetime.utcfromtimestamp(int(s[6:s.index('+') if '+' in s else -2]) / 1000) + TZ
    except Exception: return None
def f(x):
    try: return float(x)
    except Exception: return 0.0
B25 = D.date(2026, 11, 25); MON = TODAY - D.timedelta(TODAY.weekday())
W = {'before': (B25 - D.timedelta(6), B25), 'since': (B25 + D.timedelta(1), TODAY),
     'week': (MON, TODAY), 'lweek': (MON - D.timedelta(7), TODAY - D.timedelta(7))}
def win(d): return [k for k, (a, b) in W.items() if d and a <= d <= b]
PICK = {'HIGH', 'NORM', 'EMER'}; PUT = {'1010', '1011', '1012', '3060'}

st = {k: C.defaultdict(C.Counter) for k in W}; pr = {k: C.defaultdict(C.Counter) for k in W}
exc = {k: C.Counter() for k in W}; pt = {k: C.defaultdict(C.Counter) for k in W}
desc = {}
for w in json.load(open(f'{dd}/wt.json')):
    if w['WarehouseProcessType'] in PICK and not w['ProductName']: w['WarehouseProcessType'] = 'HUMV'  # handling-unit move, no product: not a pick
    p, s = w['WarehouseProcessType'], w['WarehouseTaskStatus']
    c = dt(w['CreationDateTime']); q = dt(w.get('ConfirmationUTCDateTime'))
    for k in win(c and c.date()):
        pt[k][p]['created'] += 1; pt[k][p]['cancelled'] += s == 'A'
    if s != 'C' or not q: continue
    for k in win(q.date()):
        pt[k][p]['confirmed'] += 1
        if p not in PICK: continue
        t, a = f(w['TargetQuantityInBaseUnit']), f(w['ActualQuantityInBaseUnit'])
        sh = f(w['DifferenceQuantityInBaseUnit']) > 0 or a < t; z = a == 0
        x = w['SourceStorageType'] or '(blank)'
        st[k][x]['picks'] += 1; st[k][x]['short'] += sh; st[k][x]['zero'] += z
        n = w['ProductName']; desc[n] = w.get('ProductDescription', '')
        pr[k][n]['picks'] += 1; pr[k][n]['short'] += sh; pr[k][n]['zero'] += z
        if w.get('WarehouseTaskExceptionCode'): exc[k][w['WarehouseTaskExceptionCode']] += 1

def ndays(k): return (W[k][1] - W[k][0]).days + 1
def decomp(a, b, m):
    """Change in m-rate (per 100 picks) split by storage type: share_b*rate_b - share_a*rate_a."""
    ta = sum(v['picks'] for v in st[a].values()) or 1; tb = sum(v['picks'] for v in st[b].values()) or 1
    r = []
    for x in set(st[a]) | set(st[b]):
        va, vb = st[a][x], st[b][x]
        r.append({'stype': x, 'picks_a': va['picks'], 'picks_b': vb['picks'],
                  f'{m}_a': va[m], f'{m}_b': vb[m],
                  'rate_a': round(100 * va[m] / va['picks'], 2) if va['picks'] else None,
                  'rate_b': round(100 * vb[m] / vb['picks'], 2) if vb['picks'] else None,
                  'contrib_pp': round(100 * (vb[m] / tb - va[m] / ta), 2)})
    return {'total_a': round(100 * sum(v[m] for v in st[a].values()) / ta, 2),
            'total_b': round(100 * sum(v[m] for v in st[b].values()) / tb, 2),
            'rows': sorted(r, key=lambda y: -abs(y['contrib_pp']))[:8]}
def movers(a, b, m, n=8):
    """Products by change in daily m-count between windows."""
    r = []
    for x in set(pr[a]) | set(pr[b]):
        da, db = pr[a][x][m] / ndays(a), pr[b][x][m] / ndays(b)
        if da or db: r.append({'product': x, 'desc': desc.get(x, ''), f'{m}_a': pr[a][x][m], f'{m}_b': pr[b][x][m], 'per_day_delta': round(db - da, 2)})
    r.sort(key=lambda y: y['per_day_delta'])
    return {'down': r[:n], 'up': r[::-1][:n]}

# outbound: GI lines by lateness at issue, and picked-not-GI flow
gi = {k: C.Counter() for k in W}
for i in json.load(open(f'{dd}/odoi.json')):
    a, p = dt(i['ActlGoodsIssueStartUTCDateTime']), dt(i['PlndGoodsIssueStartUTCDateTime'])
    if i['GoodsIssueStatus'] != '9' or not a: continue
    x = (a - p).total_seconds() / 86400 if p else None
    b = 'no plan date' if x is None else 'on time (<=1d)' if x <= 1 else '2-7d late' if x <= 7 else '8-30d late' if x <= 30 else '>30d late'
    for k in win(a.date()): gi[k][b] += 1

Dd = K['daily']
def flow(k):
    a, b = W[k]; ds = [(a + D.timedelta(n)).isoformat() for n in range(ndays(k))]
    prev = (a - D.timedelta(1)).isoformat()
    g = lambda d, m: (Dd.get(d) or {}).get(m) or 0
    o = {m: sum(g(d, m) for d in ds) for m in ('pick_conf', 'gi_lines', 'put_created', 'put_conf', 'pick_created', 'high_created', 'pick_cancelled', 'hold', 'pi_counted')}
    o['pngi_start'], o['pngi_end'] = g(prev, 'out_picked_not_gi'), g(ds[-1], 'out_picked_not_gi')
    o['putopen_start'], o['putopen_end'] = g(prev, 'put_open_eod'), g(ds[-1], 'put_open_eod')
    o['days'] = len(ds)
    return o

out = {'windows': {k: [a.isoformat(), b.isoformat()] for k, (a, b) in W.items()},
       'short': {'since': decomp('before', 'since', 'short'), 'week': decomp('lweek', 'week', 'short')},
       'zero': {'since': decomp('before', 'since', 'zero'), 'week': decomp('lweek', 'week', 'zero')},
       'zero_movers': {'since': movers('before', 'since', 'zero'), 'week': movers('lweek', 'week', 'zero')},
       'short_movers': {'since': movers('before', 'since', 'short')},
       'exc': {k: dict(v.most_common(8)) for k, v in exc.items()},
       'gi_lateness': {k: dict(v) for k, v in gi.items()},
       'ptype': {k: {p: dict(c) for p, c in v.items()} for k, v in pt.items()},
       'flow': {k: flow(k) for k in W}}
json.dump(out, open(outp, 'w'), indent=1)
print(json.dumps({k: out[k] for k in ('windows', 'exc', 'gi_lateness', 'flow')}, indent=0)[:4000])
for m in ('short', 'zero'):
    for w_ in ('since', 'week'):
        d = out[m][w_]; print(m, w_, d['total_a'], '->', d['total_b'])
        for r in d['rows'][:5]: print('  ', r)
print('zero movers since up', [(r['product'], r['per_day_delta']) for r in out['zero_movers']['since']['up'][:5]])
print('zero movers since down', [(r['product'], r['per_day_delta']) for r in out['zero_movers']['since']['down'][:5]])
print('ptype since', {p: v for p, v in out['ptype']['since'].items() if p in PICK | PUT})
print('ptype before', {p: v for p, v in out['ptype']['before'].items() if p in PICK | PUT})
