"""Extra task-level aggregates for the PDF flash (hourly, products, storage types,
exception codes, putaway cycle, deliveries goods-issued). SAST days.
Usage: python3 -I ext.py <datadir> <kpi.json> <out.json>"""
import json, sys, collections as C, datetime as D, statistics as S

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
MON = TODAY - D.timedelta(TODAY.weekday())
PM = TODAY.replace(day=1) - D.timedelta(1); PPM1 = (PM.replace(day=1) - D.timedelta(1)).replace(day=1)  # previous full month, start of month before
PER = {'today': (TODAY, TODAY), 'week': (MON, TODAY), 'month': (PM.replace(day=1), PM)}
def pers(d): return [p for p, (a, b) in PER.items() if d and a <= d <= b]
PICK = {'HIGH', 'NORM', 'EMER'}; PUT = {'1010', '1011', '1012', '3060'}

hour = C.defaultdict(C.Counter)          # (date) -> counter of metric|hour
prod = {p: C.defaultdict(C.Counter) for p in PER}   # period -> product -> counts
desc = {}
styp = {p: C.defaultdict(C.Counter) for p in PER}
exc = {p: C.Counter() for p in PER}
putc = C.defaultdict(list)
prio = C.defaultdict(C.Counter)
for w in json.load(open(f'{dd}/wt.json')):
    if w['WarehouseProcessType'] in PICK and not w['ProductName']: w['WarehouseProcessType'] = 'HUMV'  # handling-unit move, no product: not a pick
    p, s = w['WarehouseProcessType'], w['WarehouseTaskStatus']
    if s != 'C': continue
    q = dt(w.get('ConfirmationUTCDateTime')); c = dt(w['CreationDateTime'])
    if not q: continue
    d = q.date()
    if p in PICK:
        hour[d][f'pick|{q.hour}'] += 1
        prio[d][p] += 1
        t, a = f(w['TargetQuantityInBaseUnit']), f(w['ActualQuantityInBaseUnit'])
        sh = f(w['DifferenceQuantityInBaseUnit']) > 0 or a < t; z = a == 0
        for pp in pers(d):
            pr = w['ProductName']; desc[pr] = w.get('ProductDescription', '')
            prod[pp][pr]['picks'] += 1; prod[pp][pr]['short'] += sh; prod[pp][pr]['zero'] += z
            st = w['SourceStorageType'] or '(blank)'
            styp[pp][st]['picks'] += 1; styp[pp][st]['short'] += sh; styp[pp][st]['zero'] += z
            if w.get('WarehouseTaskExceptionCode'): exc[pp][w['WarehouseTaskExceptionCode']] += 1
    elif p in PUT:
        hour[d][f'put|{q.hour}'] += 1
        if c: putc[d].append((q - c).total_seconds() / 3600)

it = json.load(open(f'{dd}/odoi.json'))
gidl = C.defaultdict(set)
for i in it:
    a = dt(i['ActlGoodsIssueStartUTCDateTime'])
    if i['GoodsIssueStatus'] == '9' and a:
        hour[a.date()][f'gi|{a.hour}'] += 1
        gidl[a.date()].add(i['OutboundDeliveryOrder'])

def top(cnt, key, n=10):
    r = sorted(cnt.items(), key=lambda x: -x[1][key])[:n]
    return [{'product': k, 'desc': desc.get(k, ''), **v} for k, v in r if v[key]]
out = {
    'hourly': {d.isoformat(): dict(c) for d, c in hour.items() if d >= PPM1},
    'top_zero': {p: top(prod[p], 'zero') for p in PER},
    'top_short': {p: top(prod[p], 'short') for p in PER},
    'stype': {p: {k: dict(v) for k, v in sorted(styp[p].items(), key=lambda x: -x[1]['picks'])[:10]} for p in PER},
    'exc': {p: dict(exc[p].most_common(8)) for p in PER},
    'put_hours_median': {d.isoformat(): round(S.median(v), 1) for d, v in putc.items() if v},
    'gi_deliveries': {d.isoformat(): len(v) for d, v in gidl.items()},
    'prio_conf': {d.isoformat(): dict(c) for d, c in prio.items()},
}
json.dump(out, open(outp, 'w'))
print('ok', {p: len(out['top_zero'][p]) for p in PER}, out['exc'])
