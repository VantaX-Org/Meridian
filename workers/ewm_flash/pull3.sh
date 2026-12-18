#!/bin/bash
cd "$(dirname "$0")"
s(){ for i in 1 2 3 4 5; do OD_TOP=2000 OD_SKIP=$1 OD_MAX=$2 python3 -I tools/od.py pull sap/API_WAREHOUSE_ORDER_TASK/WarehouseTask "" "Warehouse,WarehouseTask,WarehouseTaskItem,WarehouseOrder,CreationDateTime,ConfirmationUTCDateTime,LastChangeDateTime,WarehouseTaskStatus,WarehouseProcessType,ProductName,ProductDescription,TargetQuantityInBaseUnit,ActualQuantityInBaseUnit,DifferenceQuantityInBaseUnit,NetWeight,WhseTaskNetVolume,WhseTaskNetVolumeUnitOfMeasure,SourceStorageType,SourceStorageBin,DestinationStorageType,DestinationStorageBin,Delivery,DeliveryItem,PurchasingDocument,PurchasingDocumentItem,WarehouseTaskExceptionCode,ExecutingResource,StockDocumentCategory" data/wt_$1.json > data/wt_$1.log 2>&1 && return; done; }
r(){ for i in 1 2 3 4 5; do OD_TOP=1000 python3 -I tools/od.py pull "$1" "" "" data/$2.json > data/$2.log 2>&1 && return; done; }
s 180000 70000 & s 250000 70000 & s 320000 70000 & s 390000 40000 &
r sap/API_WHSE_INBOUND_DELIVERY/WhseInboundDeliveryItem idi & r sap/API_WHSE_PHYSINVENTORYITEM/WhsePhysicalInventoryItem pi &
wait; ls -l data/*.json
