import sys, json, ssl, base64, urllib.request, urllib.parse, os
env = {k: os.environ[k] for k in ('SAP_USER', 'SAP_PASSWD') if k in os.environ}
_f = os.path.expanduser('~/Code/ewm-prod/.env')
if len(env) < 2 and os.path.exists(_f):  # local fallback; the server passes creds in the environment
    for l in open(_f):
        if '=' in l and not l.startswith('#'):
            k, v = l.strip().split('=', 1); env.setdefault(k, v.strip('"\''))
AUTH = 'Basic ' + base64.b64encode(f"{env['SAP_USER']}:{env['SAP_PASSWD']}".encode()).decode()
CTX = ssl._create_unverified_context()
B = os.environ.get('EWM_SAP_BASE', 'https://10.106.218.28:44300') + '/sap/opu/odata/'
def get(svc, q, timeout=300):
    u = B + svc + ('&' if '?' in svc else '?') + q + '&sap-client=100&$format=json'
    r = urllib.request.Request(u, headers={'Authorization': AUTH, 'Accept': 'application/json', 'Accept-Encoding': 'gzip'})
    import time, gzip
    for i in range(12):  # ponytail: fixed retry; gzip keeps bodies small so proxy cuts are rare
        try:
            x = urllib.request.urlopen(r, context=CTX, timeout=timeout)
            b = x.read()
            return (gzip.decompress(b) if x.headers.get('Content-Encoding') == 'gzip' else b).decode()
        except urllib.error.HTTPError as e:
            if e.code < 500: raise
            if i == 11: raise
            time.sleep(5 * (i + 1))
        except Exception as e:
            if i == 11: raise
            time.sleep(5 * (i + 1))
def count(svc, flt=''):
    return int(get(svc + '/$count' , ('$filter=' + urllib.parse.quote(flt)) if flt else '').strip() or 0) if True else 0
def pull(svc, flt='', sel='', top=2000, maxrows=500000, part=None, start=0):
    # resumable: each page appended to part file (one JSON list per line)
    done = [json.loads(l) for l in open(part)] if part and os.path.exists(part) else []
    out = [r for pg in done for r in pg]; skip = start + top * len(done)
    if done and len(done[-1]) < top: return out
    while True:
        q = f'$top={top}&$skip={skip}'
        if flt: q += '&$filter=' + urllib.parse.quote(flt)
        if sel: q += '&$select=' + sel
        d = json.loads(get(svc, q))['d']
        rs = d['results'] if isinstance(d, dict) else d
        for r in rs: r.pop('__metadata', None)
        if part:
            with open(part, 'a') as fh: fh.write(json.dumps(rs) + '\n')
        out += rs; skip += top
        print('page', skip, len(out), flush=True)
        if len(rs) < top or len(out) >= maxrows: return out
if __name__ == '__main__':
    mode = sys.argv[1]
    if mode == 'raw': print(get(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ''))
    elif mode == 'count':
        u = sys.argv[2] + '/$count'
        q = ('$filter=' + urllib.parse.quote(sys.argv[3])) if len(sys.argv) > 3 else ''
        r = urllib.request.Request(B + u + '?' + q + '&sap-client=100', headers={'Authorization': AUTH})
        print(urllib.request.urlopen(r, context=CTX, timeout=300).read().decode())
    elif mode == 'pull':
        rows = pull(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else '', top=int(os.environ.get('OD_TOP', 2000)), part=sys.argv[5] + '.part', start=int(os.environ.get('OD_SKIP', 0)), maxrows=int(os.environ.get('OD_MAX', 500000)))
        for r in rows: r.pop('__metadata', None)
        json.dump(rows, open(sys.argv[5], 'w')); print(len(rows), 'rows ->', sys.argv[5])
