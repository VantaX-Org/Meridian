"""Slices L10c (Time) and L10d (payroll-related and payment): the ExternalTimeData module route, opening balances as
manual adjustments only, the balance reconciliation, payment country families, and the bank format rules.

Entity and property names are SAP's (SAP SuccessFactors API Reference Guide, OData V2, 2H 2026: ExternalTimeData
6.7.4.16.2.1, TimeRecording 6.7.4.16.2.6, TimeAccountDetail 6.7.4.16.1.21, EmpTimeAccountBalance 6.7.4.6.13,
PaymentInformationDetailV3 6.7.4.11, Bank 6.7.4.11.1). Every value, user, code and country is synthetic."""
import pandas as pd

from api.services.migration import instance_move as im
from api.services.migration import mapping_packs as mp
from api.services.migration.move_order import module_send, route_of
from api.services.migration.sf_templates import build
from sap.sf_target_rules import dry_run, generate
from sap.successfactors import catalogue

_UPS = 'sap:creatable="true" sap:updatable="true" sap:upsertable="true"'
_RO = 'sap:creatable="false" sap:updatable="false" sap:upsertable="false"'


def _type(name: str, keys: list[str], props: dict[str, str]) -> str:
    ks = "".join(f'<PropertyRef Name="{k}"/>' for k in keys)
    ps = "".join(f'<Property Name="{p}" Type="{t}" {_UPS}/>' for p, t in props.items())
    return f'<EntityType Name="{name}"><Key>{ks}</Key>{ps}</EntityType>'


def _meta(external_time: bool = True) -> str:
    pay = {"PaymentInformationV3_worker": "Edm.String", "PaymentInformationV3_effectiveStartDate": "Edm.DateTime",
           "externalCode": "Edm.Int64", "iban": "Edm.String", "businessIdentifierCode": "Edm.String"}
    local = {"PaymentInformationV3_worker": "Edm.String", "PaymentInformationV3_effectiveStartDate": "Edm.DateTime",
             "PaymentInformationDetailV3_externalCode": "Edm.Int64", "externalCode": "Edm.Int64"}
    types = [
        _type("TimeAccountDetail", ["TimeAccount_externalCode", "externalCode"],
              {"TimeAccount_externalCode": "Edm.String", "externalCode": "Edm.String", "bookingType": "Edm.String",
               "bookingAmount": "Edm.Decimal", "bookingUnit": "Edm.String", "bookingDate": "Edm.DateTime"}),
        _type("Bank", ["externalCode"], {"externalCode": "Edm.String", "bankName": "Edm.String",
                                         "businessIdentifierCode": "Edm.String"}),
        _type("PaymentInformationDetailV3", ["PaymentInformationV3_worker", "externalCode"], pay),
        _type("PaymentInformationDetailV3AAA", ["externalCode"], {**local, "accountType": "Edm.String"}),
        _type("PaymentInformationDetailV3BBB", ["externalCode"], {**local, "accountHolderRelationship": "Edm.String"}),
        '<EntityType Name="EmployeeTimeSheetEntry"><Key><PropertyRef Name="externalCode"/></Key>'
        f'<Property Name="externalCode" Type="Edm.String" {_RO}/></EntityType>',
    ]
    sets = [("TimeAccountDetail", _UPS), ("Bank", _UPS), ("PaymentInformationDetailV3", _UPS),
            ("PaymentInformationDetailV3AAA", _UPS), ("PaymentInformationDetailV3BBB", _UPS),
            ("EmployeeTimeSheetEntry", _RO)]
    if external_time:
        types.append(_type("ExternalTimeData", ["externalCode"], {
            "externalCode": "Edm.String", "userId": "Edm.String", "startDate": "Edm.DateTime",
            "hours": "Edm.String", "timeType": "Edm.String", "startTime": "Edm.Time", "endTime": "Edm.Time"}))
        sets.append(("ExternalTimeData", _UPS))
    container = "".join(f'<EntitySet Name="{n}" EntityType="SFOData.{n}" {a}/>' for n, a in sets)
    return f"""<?xml version="1.0"?>
<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx" xmlns:sap="http://www.successfactors.com/edm/sap">
 <edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
 {''.join(types)}<EntityContainer Name="EntityContainer">{container}</EntityContainer>
 </Schema></edmx:DataServices></edmx:Edmx>"""


class _Frames:
    def __init__(self, frames: dict[str, pd.DataFrame]):
        self.frames = frames

    def plain(self, name: str):
        df = self.frames.get(name)
        return None if df is None else df.rename(columns=lambda c: c.split(".", 1)[1] if "." in c else c)


# ── ExternalTimeData: the module route for time sheets ───────────────────────


def test_time_sheet_sets_go_to_external_time_data_when_the_destination_has_it():
    with_route, without = catalogue(_meta()), catalogue(_meta(external_time=False))
    assert route_of("EmployeeTimeSheetEntry", with_route).startswith("module API: ExternalTimeData")
    assert module_send("EmployeeTimeSheetEntry", with_route) == "ExternalTimeData"
    assert module_send("EmployeeTimeSheetEntry", without) is None  # no ExternalTimeData: archive, as before
    assert module_send("TimeAccountDetail", with_route) is None


def test_module_records_duration_and_clock_time():
    raw = pd.DataFrame({
        "SFRAW_TimeRecording.userId": ["u1", "u1", "u2", None],
        "SFRAW_TimeRecording.date": ["2026-03-02", "2026-03-03", "2026-03-02", "2026-03-02"],
        "SFRAW_TimeRecording.timeType": ["WORK", "WORK", "WORK", "WORK"],
        "SFRAW_TimeRecording.durationInMinutes": [510, None, 480, 60],
        "SFRAW_TimeRecording.startTime": [None, "08:00", None, None],
        "SFRAW_TimeRecording.endTime": [None, "16:30", None, None],
        "__raw_key__": ["externalCode=a", "externalCode=b", "externalCode=c", "externalCode=d"]})
    step = {"table": "SFRAW_TimeRecording", "raw": True, "source_entity": "TimeRecording",
            "entity": "ExternalTimeData", "method": "upsert"}
    recs, held = im.module_records(step, _Frames({"SFRAW_TimeRecording": raw}))
    assert held == 1  # no user: never sent
    by = {r["startDate"]: r for k, r in recs if r["userId"] == "u1"}
    duration, clock = by[im._odata_date("2026-03-02")], by[im._odata_date("2026-03-03")]
    assert duration["hours"] == "8.5" and "startTime" not in duration
    assert clock["startTime"] == "PT8H0M" and clock["endTime"] == "PT16H30M" and "hours" not in clock
    again, _ = im.module_records(step, _Frames({"SFRAW_TimeRecording": raw}))
    assert [r["externalCode"] for _, r in recs] == [r["externalCode"] for _, r in again]  # a rerun updates
    assert len({r["externalCode"] for _, r in recs}) == 3
    # one person never split: every record of u1 lands in one batch
    batches = im.person_batches(step, recs)
    assert [{r["userId"] for _, r in b} for b in batches] == [{"u1", "u2"}]


def test_module_records_from_the_timesheet_table():
    df = pd.DataFrame({"TIMESHEET.USERID": ["u1"], "TIMESHEET.DATE": ["2026-03-02"], "TIMESHEET.HOURS": [7.5],
                       "TIMESHEET.ENTRY_TIME_TYPE": ["WORK"], "__key__": ["USERID=u1|DATE=2026-03-02"]})
    step = {"table": "TIMESHEET", "source_entity": "EmployeeTimeSheetEntry", "entity": "ExternalTimeData",
            "method": "upsert"}
    recs, held = im.module_records(step, _Frames({"TIMESHEET": df}))
    assert held == 0 and recs[0][1]["hours"] == 7.5 and recs[0][1]["timeType"] == "WORK"


# ── TimeAccountDetail: opening balances only ─────────────────────────────────


def test_time_account_detail_sends_manual_adjustments_only():
    recs = [("a", {"bookingType": "MANUAL_ADJUSTMENT", "bookingAmount": 3}),
            ("b", {"bookingType": "ACCRUAL", "bookingAmount": 1}),
            ("c", {"bookingType": "EMPLOYEE_TIME", "bookingAmount": -1})]
    kept, held = im.route_filter({"entity": "TimeAccountDetail"}, recs)
    assert [k for k, _ in kept] == ["a"] and held == 2
    assert im.route_filter({"entity": "TimeAccount"}, recs) == (recs, 0)


def test_target_rule_and_template_keep_booking_type_to_manual_adjustment():
    cat = catalogue(_meta())
    rules = {r["id"]: r for r in generate(cat, curated={})["rules"]}
    rule = rules["SFT-ROUTE-TimeAccountDetail-bookingType"]
    assert rule["allowed_values"] == ["MANUAL_ADJUSTMENT"]
    out = dry_run(cat, [rule], {"TimeAccountDetail": [("k1", {"bookingType": "ACCRUAL"}),
                                                      ("k2", {"bookingType": "MANUAL_ADJUSTMENT"})]})
    assert out["rules"][rule["id"]]["failed"] == 1 and list(out["records"]["TimeAccountDetail"]) == ["k1"]
    import io

    from openpyxl import load_workbook
    data, _ = build(cat, None, ["TimeAccountDetail"], today="2026-06-01")
    wb = load_workbook(io.BytesIO(data))
    help_rows = [[c.value for c in r] for r in wb["Help"].iter_rows()]
    note = next(r for r in help_rows if "bookingType" in r)
    assert any("MANUAL_ADJUSTMENT only" in str(v) for v in note)


# ── EmpTimeAccountBalance: reconciliation, GET only ──────────────────────────


def test_balance_reconcile_counts():
    src = [{"userId": "u1", "timeAccountType": "LEAVE", "balance": "10"},
           {"userId": "u2", "timeAccountType": "LEAVE", "balance": "4"},
           {"userId": "u3", "timeAccountType": "LEAVE", "balance": "1"}]
    tgt = [{"userId": "u1", "timeAccountType": "LEAVE", "balance": 10.0},
           {"userId": "u2", "timeAccountType": "LEAVE", "balance": 5.5},
           {"userId": "u4", "timeAccountType": "LEAVE", "balance": 2}]
    assert im.balance_reconcile(src, tgt) == {"source_accounts": 3, "target_accounts": 3, "matched": 2,
                                              "equal": 1, "different": 1, "missing_in_target": 1,
                                              "extra_in_target": 1}


def test_read_balances_filters_by_user_and_type_and_only_reads():
    class Conn:
        def __init__(self):
            self.calls = []

        def read_entity_set(self, name, filter_expr=None, **_):
            self.calls.append((name, filter_expr))
            return pd.DataFrame([{"userId": "u1", "timeAccountType": "LEAVE", "balance": 10}])

        def upsert(self, *a, **k):  # pragma: no cover - must never be called
            raise AssertionError("a reconciliation never writes")
    frames = _Frames({"SFRAW_EmpTimeAccountBalance": pd.DataFrame({
        "SFRAW_EmpTimeAccountBalance.userId": ["u1", "u9"],
        "SFRAW_EmpTimeAccountBalance.timeAccountType": ["LEAVE", "LEAVE"],
        "SFRAW_EmpTimeAccountBalance.balance": [10, 3]})})
    conn = Conn()
    out = im.read_balances(conn, [{"userId": "u1", "accountType": "LEAVE"}], frames)
    assert conn.calls == [("EmpTimeAccountBalance", "userId in 'u1' and timeAccountType in 'LEAVE'")]
    assert out["equal"] == 1 and out["source_accounts"] == 1  # u9 was not sent: not compared
    assert "reason" in im.read_balances(conn, [{"userId": "u1", "accountType": "LEAVE"}], _Frames({}))


# ── payment: country families and bank formats ──────────────────────────────


def test_payment_rows_go_to_the_member_of_their_own_country():
    cat = catalogue(_meta())
    pack = {"pack": "t", "target": "successfactors", "maps": [], "targets": {
        name: None for name in mp.target_map({"target": "successfactors"})["entities"]
        if name != "PaymentInformationDetailV3*"}}
    c = mp.Canonical()
    c.data["payment_info"] = pd.DataFrame({"user_id": ["u1", "u2", "u3"], "valid_from": ["2026-01-01"] * 3,
                                           "line": ["1", "1", "1"], "job_country": ["AAA", "BBB", "CCC"],
                                           "account_type": ["SAV", "", ""],
                                           "account_holder_relationship": ["", "SELF", ""]})
    c.prov["payment_info"] = pd.DataFrame("", index=c.data["payment_info"].index,
                                          columns=c.data["payment_info"].columns)
    rows, rep = mp.to_target(pack, c, cat)
    assert set(rows) == {"PaymentInformationDetailV3AAA", "PaymentInformationDetailV3BBB"}  # CCC: no member
    assert rows["PaymentInformationDetailV3AAA"][0][1]["accountType"] == "SAV"
    assert "accountType" not in rows["PaymentInformationDetailV3BBB"][0][1]
    assert rep["fields"]["rejected"] == 0  # a property only another country has is not a rejection
    v = mp.validate(pack, None, cat)
    assert [e for e in v["errors"] if e["where"] != "maps"] == []  # only "the pack maps nothing"
    assert {"PaymentInformationDetailV3AAA", "PaymentInformationDetailV3BBB"} <= set(v["entities"])


def test_bank_format_rules_reuse_the_iban_check_and_iso_9362():
    cat = catalogue(_meta())
    rules = {r["id"]: r for r in generate(cat, curated={})["rules"] if r["family"] == "format"}
    assert set(rules) == {"SFT-FMT-PaymentInformationDetailV3-iban",
                          "SFT-FMT-PaymentInformationDetailV3-businessIdentifierCode",
                          "SFT-FMT-Bank-businessIdentifierCode"}
    good, bad = "GB82WEST12345698765432", "GB00WEST12345698765432"  # the ISO 13616 example and a broken copy
    out = dry_run(cat, list(rules.values()), {
        "PaymentInformationDetailV3": [("p1", {"iban": good, "businessIdentifierCode": "TESTAAB1"}),
                                       ("p2", {"iban": bad, "businessIdentifierCode": "TEST-1"})],
        "Bank": [("b1", {"businessIdentifierCode": "TESTAAB1XXX"}), ("b2", {"businessIdentifierCode": "te"})]})
    assert sorted(out["records"]["PaymentInformationDetailV3"]) == ["p2"]
    assert len(out["records"]["PaymentInformationDetailV3"]["p2"]) == 2
    assert sorted(out["records"]["Bank"]) == ["b2"]


def test_the_plan_sends_time_records_through_external_time_data():
    from sap.ddic import get_dictionary
    from checks.frames import TableFrames

    raw = TableFrames({"SFRAW_TimeRecording": pd.DataFrame({"SFRAW_TimeRecording.userId": ["u1"]})})
    d = get_dictionary("ecc6")
    cat = catalogue(_meta().replace('<EntitySet Name="EmployeeTimeSheetEntry"',
                                    f'<EntitySet Name="TimeRecording" EntityType="SFOData.EmployeeTimeSheetEntry" {_RO}/>'
                                    '<EntitySet Name="EmployeeTimeSheetEntry"'))
    steps = {s.get("source_entity") or s["entity"]: s for w in im.build_move_plan(["time_attendance"], d, raw, cat=cat)
             ["waves"] for s in w["steps"]}
    tr = steps["TimeRecording"]
    assert tr["entity"] == "ExternalTimeData" and tr["method"] == "upsert" and tr["route"].startswith("module API")
    no_route = {s["entity"]: s for w in im.build_move_plan(["time_attendance"], d, raw, cat=catalogue(
        _meta(external_time=False).replace('<EntitySet Name="EmployeeTimeSheetEntry"',
                                           f'<EntitySet Name="TimeRecording" EntityType="SFOData.EmployeeTimeSheetEntry" {_RO}/>'
                                           '<EntitySet Name="EmployeeTimeSheetEntry"')))["waves"] for s in w["steps"]}
    assert no_route["TimeRecording"]["method"] == "archive_only"
