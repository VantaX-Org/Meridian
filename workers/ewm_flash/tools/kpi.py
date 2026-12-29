"""EWM PDC KPI engine: snapshot at pull time (same definitions as an1/an3/an4/an6
on 25 Nov) plus daily series 1 Nov..today for the management flash.
Usage: python3 -I kpi.py <datadir> <out.json>
Days are South African time (UTC+2)."""
import os, json, sys, collections as C, datetime as D, statistics as S

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flash_profile as FP
dd, outp = sys.argv[1], sys.argv[2]
def L(f): return json.load(open(f'{dd}/{f}.json'))
def dt(s):
    if not s: return None
    try: return D.datetime.utcfromtimestamp(int(s[6:s.index('+') if '+' in s else -2]) / 1000)
    except Exception: return None
def f(x):
    try: return float(x)
    except Exception: return 0.0
TZ = D.timedelta(hours=2)
def day(d): return (d + TZ).date() if d else None
NOW = D.datetime.strptime(open(f'{dd}/pulltime.txt').read().strip(), '%a %d %b %Y %H:%M:%S UTC')
TODAY = day(NOW)
START = D.date(2026, 9, 14)  # go-live week
DAYS = [START + D.timedelta(n) for n in range((TODAY - START).days + 1)]
PICK = {'HIGH', 'NORM', 'EMER'}; PUT = {'1010', '1011', '1012', '3060'}
def bucket(a): return '0-2d' if a <= 2 else '3-7d' if a <= 7 else '8-30d' if a <= 30 else '>30d'
def med(v): return round(S.median(v), 1) if v else None
def pct(v, q): v = sorted(v); return round(v[min(len(v) - 1, int(len(v) * q))], 1) if v else None

out = {'pulled_utc': NOW.isoformat(), 'today': TODAY.isoformat(), 'days': [d.isoformat() for d in DAYS]}
daily = C.defaultdict(C.Counter)          # day -> counter
dlists = C.defaultdict(lambda: C.defaultdict(list))  # day -> metric -> values

# ---------------- warehouse tasks ----------------
wt = L('wt')
snap = {}
ag = C.Counter()
open_by_t = []  # (created, closed or None, group)
put1 = put30 = 0
for w in wt:
    if w['WarehouseProcessType'] in PICK and not w['ProductName']: w['WarehouseProcessType'] = 'HUMV'  # handling-unit move, no product: not a pick
    p, s = w['WarehouseProcessType'], w['WarehouseTaskStatus']
    c = dt(w['CreationDateTime']); q = dt(w.get('ConfirmationUTCDateTime'))
    g = 'pick' if p in PICK else 'put' if p in PUT else 'other'
    if s == '' and c:
        ag[(p, bucket((NOW - c).days))] += 1
        if p in PUT: put1 += (NOW - c).days >= 1; put30 += (NOW - c).days > 30
    # time series
    if c:
        daily[day(c)][g + '_created'] += 1
        if s == 'A': daily[day(c)][g + '_cancelled'] += 1
        if w.get('DestinationStorageType') == 'HOLD': daily[day(c)]['hold'] += 1
        if p in PICK: daily[day(c)][p.lower() + '_created'] += 1
    if s == 'C' and q:
        dq = day(q)
        daily[dq][g + '_conf'] += 1
        if w.get('ExecutingResource'):
            dlists[dq]['res'].append(w['ExecutingResource'])
        if g == 'pick':
            t, a = f(w['TargetQuantityInBaseUnit']), f(w['ActualQuantityInBaseUnit'])
            short = f(w['DifferenceQuantityInBaseUnit']) > 0 or a < t
            daily[dq]['pick_short'] += short
            daily[dq]['pick_zero'] += (a == 0)
            daily[dq]['units_req'] += t; daily[dq]['units_got'] += a
            if c: dlists[dq]['pick_hours'].append((q - c).total_seconds() / 3600)
    if g in ('pick', 'put') and c:
        closed = q if s == 'C' else (q or dt(w.get('LastChangeDateTime')) or c) if s == 'A' else None
        open_by_t.append((c, closed, g))

pk = [w for w in wt if w['WarehouseProcessType'] in PICK and w['WarehouseTaskStatus'] == 'C']
snap['picks_confirmed_total'] = len(pk)
snap['picks_short_total'] = sum(1 for w in pk if f(w['DifferenceQuantityInBaseUnit']) > 0 or f(w['ActualQuantityInBaseUnit']) < f(w['TargetQuantityInBaseUnit']))
snap['picks_zero_total'] = sum(1 for w in pk if f(w['ActualQuantityInBaseUnit']) == 0)
snap['picks_cancelled_total'] = sum(1 for w in wt if w['WarehouseProcessType'] in PICK and w['WarehouseTaskStatus'] == 'A')
snap['hold_products'] = len({w['ProductName'] for w in wt if w.get('DestinationStorageType') == 'HOLD'})
snap['open_age'] = {f'{p}|{b}': n for (p, b), n in ag.items()}
snap['open_tasks'] = sum(ag.values())
snap['put_open_over_1d'] = put1
snap['put_open_over_30d'] = put30
del wt

# open-task backlog at each day end (SAST 23:59)
for d in DAYS:
    E = D.datetime.combine(d, D.time(23, 59, 59)) - TZ
    if E > NOW: E = NOW
    for g in ('pick', 'put'):
        daily[d][g + '_open_eod'] = sum(1 for c, cl, gg in open_by_t if gg == g and c <= E and (cl is None or cl > E))
del open_by_t

# ---------------- outbound ----------------
it = L('odoi')
op = [i for i in it if i['GoodsIssueStatus'] != '9' and i['CompletionStatus'] != '9']
snap['out_open_lines'] = len(op)
snap['out_open_deliveries'] = len({i['OutboundDeliveryOrder'] for i in op})
snap['out_pick_status'] = dict(C.Counter(i['PickingStatus'] for i in op))
snap['out_picked_not_gi'] = sum(1 for i in it if i['PickingStatus'] == '9' and i['GoodsIssueStatus'] != '9')
oag = C.Counter()
for i in op:
    p = dt(i['PlndGoodsIssueStartUTCDateTime']); a = (NOW - p).days if p else None
    oag['no date' if a is None else 'future' if a < 0 else bucket(a)] += 1
snap['out_open_age'] = dict(oag)
dl = []
for i in it:
    p, a = dt(i['PlndGoodsIssueStartUTCDateTime']), dt(i['ActlGoodsIssueStartUTCDateTime'])
    if i['GoodsIssueStatus'] == '9' and a:
        daily[day(a)]['gi_lines'] += 1
        if p:
            x = (a - p).total_seconds() / 86400; dl.append(x)
            dlists[day(a)]['gi_late'].append(x)
            daily[day(a)]['gi_ontime'] += (x <= 1)
snap['gi_median_late_days'] = med(dl); snap['gi_late_share'] = round(sum(1 for x in dl if x > 1) / len(dl), 3)

# backlog by day end (an6 definition: released = first pick task created, picked = last pick confirm)
wt = L('wt'); first = {}; lastc = {}
for x in wt:
    if not x.get('Delivery') or x['WarehouseProcessType'] not in PICK: continue
    k = (x['Delivery'].lstrip('0'), x['DeliveryItem'].lstrip('0'))
    c = dt(x['CreationDateTime'])
    if c: first[k] = min(first.get(k, c), c)
    if x['WarehouseTaskStatus'] == 'C' and dt(x.get('ConfirmationUTCDateTime')):
        lastc[k] = max(lastc.get(k, D.datetime.min), dt(x['ConfirmationUTCDateTime']))
del wt
rows = []
for i in it:
    k = (i['OutboundDeliveryOrder'].lstrip('0'), i['OutboundDeliveryOrderItem'].lstrip('0'))
    g = dt(i['ActlGoodsIssueStartUTCDateTime']) if i['GoodsIssueStatus'] == '9' else None
    rows.append((first.get(k), lastc.get(k), g))
for d in DAYS:
    E = min(D.datetime.combine(d, D.time(23, 59, 59)) - TZ, NOW)
    daily[d]['out_released_not_gi'] = sum(1 for a, b, g in rows if a and a <= E and (g is None or g > E))
    daily[d]['out_picked_not_gi'] = sum(1 for a, b, g in rows if b and b <= E and (g is None or g > E))
snap['released_not_gi_now'] = sum(1 for a, b, g in rows if a and g is None)
snap['picked_not_gi_an6_now'] = sum(1 for a, b, g in rows if b and g is None)
del it, rows

# ---------------- inbound ----------------
h = {x['InboundDelivery']: x for x in L('idh')}; ii = L('idi')
iop = [i for i in ii if i['PutawayStatus'] != '9' and i['CompletionStatus'] != '9']
snap['in_lines_total'] = len(ii)
snap['in_open_putaway'] = len(iop)
snap['in_received_not_putaway'] = sum(1 for i in iop if i['GoodsReceiptStatus'] == '9')
snap['in_not_received'] = sum(1 for i in ii if i['GoodsReceiptStatus'] != '9' and i['CompletionStatus'] != '9')
snap['in_parkbay'] = sum(1 for i in iop if i.get('StagingBay') == FP.park_bay)
snap['in_gr_complete'] = sum(1 for i in ii if i['GoodsReceiptStatus'] == '9')
snap['in_putaway_complete'] = sum(1 for i in ii if i['PutawayStatus'] == '9')
iag = C.Counter()
for i in iop:
    p = dt(h.get(i['InboundDelivery'], {}).get('PlannedDeliveryUTCDateTime')); a = (NOW - p).days if p else None
    iag['no date' if a is None else 'future' if a < 0 else bucket(a)] += 1
snap['in_open_age'] = dict(iag)
for x in h.values():
    p = dt(x.get('PlannedDeliveryUTCDateTime'))
    if p: daily[day(p)]['in_deliveries_planned'] += 1
del ii

# ---------------- physical inventory ----------------
pi = L('pi')
for x in pi:
    d = dt(x.get('PInvCountedUTCDateTime'))
    if d: daily[day(d)]['pi_counted'] += 1
snap['pi_counted_after_8nov'] = sum(1 for x in pi if dt(x.get('PInvCountedUTCDateTime')) and day(dt(x['PInvCountedUTCDateTime'])) > D.date(2026, 11, 8))
snap['pi_items_total'] = len(pi)

# ---------------- assemble daily ----------------
out['snapshot'] = snap
D_ = {}
for d in DAYS:
    c = daily[d]; l = dlists[d]
    res = C.Counter(l['res'])
    D_[d.isoformat()] = {**{k: (round(v, 1) if isinstance(v, float) else v) for k, v in c.items()},
        'resources': len(res), 'tasks_per_resource': round(sum(res.values()) / len(res), 1) if res else None,
        'pick_hours_median': med(l['pick_hours']), 'pick_hours_p90': pct(l['pick_hours'], .9),
        'gi_late_median': med(l['gi_late'])}
out['daily'] = D_
json.dump(out, open(outp, 'w'), indent=1, default=str)
print('ok', NOW, len(DAYS), 'days')
print(json.dumps(snap, default=str)[:3000])
