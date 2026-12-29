"""Customer profile for the EWM flash tool, read from the JSON file named by EWM_FLASH_PROFILE_FILE.

Nothing customer-specific lives in the code: names, system label, client, warehouse number, staging bay, KPI
baselines and targets all come from that file. Keys: customer, site, site_long, system, client, warehouse,
park_bay, brand, B (baseline figures), scorecard (per KPI id: base, p1, p1_txt, stable), base_txt, p1_txt, stable_txt.
"""
import json, os, sys

_f = os.environ.get('EWM_FLASH_PROFILE_FILE')
if not _f or not os.path.isfile(_f):
    sys.exit('EWM flash: set EWM_FLASH_PROFILE_FILE to the customer profile JSON (see workers/ewm_flash/tools/flash_profile.py)')
P = json.load(open(_f, encoding='utf-8'))
_missing = [k for k in ('customer', 'site', 'site_long', 'system', 'client', 'warehouse', 'park_bay', 'brand', 'B', 'scorecard',
                        'base_txt', 'p1_txt', 'stable_txt') if k not in P]
if _missing:
    sys.exit(f'EWM flash: profile file {_f} lacks: {", ".join(_missing)}')
globals().update(P)
