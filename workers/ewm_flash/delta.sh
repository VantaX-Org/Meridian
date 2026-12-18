#!/bin/bash
# delta.sh SRC DST SINCE : pull rows changed since SINCE, merge onto SRC copies into DST (read-only OData)
cd "$(dirname "$0")"; S=$1; D=$2; T=$3; mkdir -p $D/inc
date -u > $D/pulltime.txt
WT=$(sed -n 's/.*WarehouseTask "" "\([^"]*\)".*/\1/p' pull3.sh)
p(){ for i in 1 2 3 4 5; do OD_TOP=$1 python3 -I tools/od.py pull "sap/$2" "$3 ge datetimeoffset'$T'" "$4" $D/inc/$5.json > $D/inc/$5.log 2>&1 && return; done; echo FAIL $5; }
p 2000 API_WAREHOUSE_ORDER_TASK/WarehouseTask LastChangeDateTime "$WT" wt &
p 1000 API_WHSE_OUTB_DLV_ORDER/WhseOutboundDeliveryOrderItem LastChangeDateTime "" odoi &
p 1000 API_WHSE_INBOUND_DELIVERY/WhseInboundDeliveryHead LastChangeDateTime "" idh &
p 1000 API_WHSE_INBOUND_DELIVERY/WhseInboundDeliveryItem LastChangeDateTime "" idi &
p 1000 API_WHSE_PHYSINVENTORYITEM/WhsePhysicalInventoryItem PInvItemChgUTCDateTime "" pi &
p 1000 API_WHSE_PHYSINVENTORYITEM/WhsePhysicalInventoryCountItem PInvItemChgUTCDateTime "" pic &
wait
python3 -I - $S $D <<'PY'
import json, sys
S, D = sys.argv[1:3]
K = {'wt': ('Warehouse','WarehouseTask','WarehouseTaskItem'), 'odoi': ('OutboundDeliveryOrder','OutboundDeliveryOrderItem'),
     'idh': ('InboundDelivery',), 'idi': ('InboundDelivery','InboundDeliveryItem'),
     'pi': ('PhysicalInventoryDocumentUUID','PhysicalInventoryItemNumber'),
     'pic': ('PhysicalInventoryDocumentUUID','PhysicalInventoryItemNumber','LineIndexOfPInvItem','PInvQuantitySequence')}
for f, k in K.items():
    m = {tuple(r[x] for x in k): r for r in json.load(open(f'{S}/{f}.json'))}; n0 = len(m)
    new = json.load(open(f'{D}/inc/{f}.json'))
    for r in new: m[tuple(r[x] for x in k)] = r
    json.dump(list(m.values()), open(f'{D}/{f}.json', 'w'))
    print(f, 'old', n0, 'delta', len(new), 'merged', len(m))
PY
