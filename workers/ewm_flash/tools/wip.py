"""EWM PDC work-in-progress view for the new flash page 1 (indication, definitions still to be
validated by the business). Usage: python3 -I wip.py <datadir> <out.json>
Reads wt.json (+ pulltime.txt). Days are SAST (UTC+2)."""
import json, sys, collections as C, datetime as D
dd, outp = sys.argv[1], sys.argv[2]
NOW = D.datetime.strptime(open(f'{dd}/pulltime.txt').read().strip(), '%a %d %b %Y %H:%M:%S UTC')
TZ = D.timedelta(hours=2)
PICK = {'HIGH', 'NORM', 'EMER'}; PUT = {'1010', '1011', '1012', '3060'}
IN_H, OUT_H = 48, 24                          # escalation thresholds from the 2026-12 review
def dt(s):
    try: return D.datetime.utcfromtimestamp(int(s[6:s.index('+')]) / 1000)
    except Exception: return None
def fin(t): return str(t or '').startswith('00')   # 00xx = final storage bins (to be validated)
def fl(x):
    try: return float(x)
    except Exception: return 0.0
def stage_in(w):
    s, d = w['SourceStorageType'], w['DestinationStorageType']
    if d == 'HOLD' or s == 'HOLD': return 'Hold area'
    if not d: return 'No destination recorded'
    if fin(d): return 'Waiting for final putaway'
    if d == '9015' and s != '9015': return 'Waiting for unpacking (DECON)'
    if s == '9015': return 'Unpacked, waiting move to pick-and-drop'
    return 'Other interim staging'
wt = json.load(open(f'{dd}/wt.json'))
inb = C.Counter(); inb_old = C.Counter(); outb = C.Counter(); outb_old = C.Counter(); lin = []; lout = []
days = C.defaultdict(C.Counter)
sp_type = C.Counter(); sp_bin = C.Counter(); sp_n = C.Counter()
for w in wt:
    p, s = w['WarehouseProcessType'], w['WarehouseTaskStatus']
    c = dt(w['CreationDateTime']); q = dt(w.get('ConfirmationUTCDateTime'))
    isp = p in PICK and w['ProductName']
    if s == '' and c:
        age = (NOW - c).total_seconds() / 3600
        it = {'task': w['WarehouseTask'], 'product': w['ProductName'], 'delivery': w['Delivery'].lstrip('0'), 'process': p,
              'from': f"{w['SourceStorageType'] or '-'} {w['SourceStorageBin']}".strip(), 'to': f"{w['DestinationStorageType'] or '-'} {w['DestinationStorageBin']}".strip(), 'age_h': round(age, 1)}
        if p in PUT:
            st = stage_in(w); inb[st] += 1; inb_old[st] += age > IN_H; it['stage'] = st; lin.append(it)
        elif p == '3070' or isp:
            st = 'Pack to dispatch (3070)' if p == '3070' else 'Pick to pack'
            outb[st] += 1; outb_old[st] += age > OUT_H; it['stage'] = st; lout.append(it)
    if s == 'C' and q:
        d = (q + TZ).date().isoformat()
        if p in PUT and fin(w['DestinationStorageType']) and not fin(w['SourceStorageType']): days[d]['put_final'] += 1
        if isp:
            days[d]['pick_all'] += 1
            if fin(w['SourceStorageType']):
                days[d]['pick_final'] += 1
                a, t = fl(w['ActualQuantityInBaseUnit']), fl(w['TargetQuantityInBaseUnit'])
                if a == 0: days[d]['zero'] += 1
                elif a < t:
                    days[d]['short'] += 1
                    sp_type[(d, w['SourceStorageType'])] += 1
                    sp_bin[(d, w['SourceStorageType'], w['SourceStorageBin'])] += 1
    if s == 'A' and isp and c:
        days[(c + TZ).date().isoformat()]['cancelled'] += 1
Y = (NOW + TZ).date().isoformat()   # pull is taken at end of the SAST day
lin.sort(key=lambda x: -x['age_h']); lout.sort(key=lambda x: -x['age_h'])
def lastn(n):
    ds = sorted(days)[-n:]; return ds
w7 = [d for d in sorted(days) if Y >= d > (D.date.fromisoformat(Y) - D.timedelta(7)).isoformat()]
out = {'pulled_utc': NOW.isoformat(), 'day': Y, 'days': {d: dict(v) for d, v in days.items() if d >= (D.date.fromisoformat(Y) - D.timedelta(30)).isoformat()},
       'in_stage': dict(inb), 'in_stage_over': dict(inb_old), 'in_total': sum(inb.values()), 'in_over': sum(inb_old.values()),
       'out_stage': dict(outb), 'out_stage_over': dict(outb_old), 'out_total': sum(outb.values()), 'out_over': sum(outb_old.values()),
       'oldest_in': lin[:15], 'oldest_out': lout[:15], 'in_h': IN_H, 'out_h': OUT_H,
       'short_by_type': {k[1]: v for k, v in sp_type.items() if k[0] == Y},
       'short_bins': [{'type': k[1], 'bin': k[2], 'short': v} for k, v in sp_bin.most_common() if k[0] == Y][:15],
       'short_bins_7d': [{'type': t, 'bin': b, 'short': v} for (t, b), v in C.Counter({(k[1], k[2]): 0}.copy() for k in []).items()]}
b7 = C.Counter()
for (d, t, b), v in sp_bin.items():
    if d in w7: b7[(t, b)] += v
out['short_bins_7d'] = [{'type': t, 'bin': b, 'short': v} for (t, b), v in b7.most_common(15) if v >= 2]
json.dump(out, open(outp, 'w'), indent=1)
print(Y, 'in', out['in_total'], 'over', out['in_over'], 'out', out['out_total'], out['out_over'], 'put', days[Y]['put_final'], 'pick', days[Y]['pick_final'])
