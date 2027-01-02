"""SuccessFactors call budget per tenant (SAP KBA 3792944, API Rate Limits for SAP SuccessFactors FAQ): every read and
write waits for room in the tenant's budget, reads the RateLimit-Policy and RateLimit headers, and pauses every caller
on a 429's Retry-After. Fake transport and a simulated clock only: no tenant is contacted and no test waits."""

import threading

import httpx
import pytest

import sap.successfactors as sfmod
from sap.base import CloudConnectionParams, SAPConnectorError
from sap.successfactors import RateGuard, SuccessFactorsConnector, parse_rate_header, rate_kinds
from tests.conftest import SimClock

BASE = "https://api.sf.example.test"


def within_window(times: list[float], limit: int, window: float) -> bool:
    """No ``window`` seconds hold more than ``limit`` of ``times``."""
    t = sorted(times)
    return all(t[i + limit] - t[i] >= window for i in range(len(t) - limit))


@pytest.fixture
def clock(monkeypatch) -> SimClock:
    """One tenant registry on a simulated clock, full published quota (share 1.0) so the numbers read as SAP's."""
    c, guards = SimClock(), {}

    def guard(host, company_id):
        key = (host, company_id)
        if key not in guards:
            guards[key] = RateGuard(share=1.0, clock=c, sleep=c.sleep)
        return guards[key]

    monkeypatch.setattr(sfmod, "rate_guard", guard)
    monkeypatch.setattr(sfmod.time, "sleep", lambda s: None)  # the connector's own retry sleeps; the guard's are simulated
    c.guards = guards
    return c


def connector(handler, company="co") -> SuccessFactorsConnector:
    c = SuccessFactorsConnector()
    c._params = CloudConnectionParams(base_url=BASE, company_id=company, auth_type="basic", password="not-real")
    c._client = httpx.Client(base_url=BASE, transport=httpx.MockTransport(handler))
    return c


def test_quotas_are_the_published_ones():
    assert (sfmod.SF_TENANT_QUOTA, sfmod.SF_UPSERT_QUOTA, sfmod.SF_METADATA_QUOTA, sfmod.SF_BATCH_QUOTA,
            sfmod.SF_QUOTA_WINDOW_S) == (600, 25, 25, 25, 60)
    g = RateGuard()  # default share leaves room for the tenant's other integrations
    g.acquire(("tenant", "upsert"))
    assert g.usage()["upsert"]["limit"] == int(25 * sfmod._BUDGET_SHARE) < 25
    assert g.usage()["tenant"]["limit"] == int(600 * sfmod._BUDGET_SHARE) < 600


def test_header_parsing():
    assert parse_rate_header('"default";q=600;w=60;m=hard') == [{"name": "default", "q": 600, "w": 60, "m": "hard"}]
    assert parse_rate_header("q=25;w=60, \"upsert\";q=25;w=60;m=soft") == [
        {"q": 25, "w": 60}, {"name": "upsert", "q": 25, "w": 60, "m": "soft"}]
    assert parse_rate_header('"default";r=0;t=45') == [{"name": "default", "r": 0, "t": 45}]
    assert parse_rate_header(None) == [] and parse_rate_header("") == [] and parse_rate_header("junk, ;") == []


def test_each_call_draws_on_the_right_budgets():
    assert rate_kinds("/odata/v2/upsert") == ("tenant", "upsert")
    assert rate_kinds("/odata/v2/$metadata") == rate_kinds("/odata/v2/User/$metadata") == ("tenant", "metadata")
    assert rate_kinds("/odata/v2/$batch") == ("tenant", "batch")
    assert rate_kinds("/odata/v2/User?$skiptoken=x") == rate_kinds("/odata/v2/User/$count") == ("tenant",)
    assert rate_kinds("/odatav4/talent/succession/NominationService.svc/v1/upsertNomination") == ("tenant",)


def test_budget_holds_under_concurrency():
    """8 threads upserting and 8 reading at once: at most 25 upserts and 600 calls in any minute."""
    c = SimClock()
    g = RateGuard(share=1.0, clock=c, sleep=c.sleep)
    taken: dict[str, list[float]] = {"upsert": [], "tenant": []}
    lock = threading.Lock()
    for kind in taken:
        b = g._bucket(kind)

        def record(now, b=b, kind=kind, take=b.take):
            take(now)
            taken[kind].append(now)  # under the guard's lock: the time the call was counted
        b.take = record
    read_times: list[float] = []

    def upserts():
        for _ in range(25):
            g.acquire(("tenant", "upsert"))

    def reads():
        for _ in range(50):
            g.acquire(("tenant",))
            with lock:
                read_times.append(c())

    threads = [threading.Thread(target=upserts) for _ in range(8)] + [threading.Thread(target=reads) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(taken["upsert"]) == 200 and len(taken["tenant"]) == 600
    assert within_window(taken["upsert"], 25, 60) and within_window(taken["tenant"], 600, 60)
    assert max(taken["upsert"]) >= (200 // 25 - 1) * 60  # 200 upserts need 8 windows


def test_upserts_of_a_load_are_throttled(clock):
    seen: list[float] = []

    def handler(req):
        seen.append(clock())
        return httpx.Response(200, json={"d": [{"key": "k", "status": "OK", "httpCode": 200}]})

    sf = connector(handler)
    rows = sf.upsert("PerPersonal", [{"personIdExternal": str(i)} for i in range(100)], chunk_size=1)
    assert len(rows) == 100 and all(r["status"] == "ok" for r in rows)
    assert within_window(seen, 25, 60) and seen[-1] >= 180  # 100 calls at 25 a minute: four windows
    assert sf.rate_usage["calls"] == {"tenant": 100, "upsert": 100} and sf.rate_usage["waited_s"] >= 180


def test_parallel_load_threads_share_one_budget(clock):
    """The loader's worker threads (instance_move.UPSERT_WORKERS) and two connectors on one tenant draw on one budget."""
    def handler(req):
        return httpx.Response(200, json={"d": [{"key": "k", "status": "OK", "httpCode": 200}]})

    a, b = connector(handler), connector(handler)
    threads = [threading.Thread(target=sf.upsert, args=("PerPersonal", [{"personIdExternal": "1"}] * 25),
                                kwargs={"chunk_size": 1}) for sf in (a, b, a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    usage = clock.guards[("api.sf.example.test", "co")].usage()
    assert a.rate_usage["calls"]["upsert"] + b.rate_usage["calls"]["upsert"] == 100
    assert clock() >= 180 and usage["upsert"]["limit"] == 25
    other = connector(handler, company="other")  # another tenant has its own budget
    other.upsert("PerPersonal", [{"personIdExternal": "1"}], chunk_size=1)
    assert other.rate_usage["waited_s"] == 0


def test_extract_pages_follow_the_tenant_policy(clock):
    """An extract's pages count against the tenant budget; a RateLimit-Policy stricter than SAP's published quota
    (here 10 a minute) lowers it."""
    seen: list[float] = []

    def handler(req):
        seen.append(clock())
        n = len(seen)
        body = {"results": [{"userId": str(n)}]}
        if n < 30:
            body["__next"] = f"{BASE}/odata/v2/User?$skiptoken={n}"
        return httpx.Response(200, json={"d": body}, headers={"RateLimit-Policy": '"default";q=10;w=60;m=hard'})

    sf = connector(handler)
    assert len(sf.read_entity_set("User")) == 30
    assert within_window(seen, 10, 60) and seen[-1] >= 120
    assert clock.guards[("api.sf.example.test", "co")].usage()["tenant"]["mode"] == "hard"


def test_a_looser_policy_never_raises_the_published_quota(clock):
    def handler(req):
        return httpx.Response(200, text="<edmx/>", headers={"RateLimit-Policy": "q=10000;w=60"})

    sf = connector(handler)
    for _ in range(30):
        sf.metadata("User")
    assert clock.guards[("api.sf.example.test", "co")].usage()["metadata"]["limit"] == 25 and clock() >= 60


def test_remaining_zero_pauses_until_reset(clock):
    seen: list[float] = []

    def handler(req):
        seen.append(clock())
        return httpx.Response(200, text="5", headers={"RateLimit": '"default";r=0;t=45'} if len(seen) == 1 else {})

    sf = connector(handler)
    assert sf.count("User") == 5 and sf.count("User") == 5
    assert seen == [0.0, 45.0]


def test_remaining_counts_down_to_the_reset(clock):
    seen: list[float] = []

    def handler(req):
        seen.append(clock())
        return httpx.Response(200, text="5", headers={"RateLimit": "r=2;t=30"} if len(seen) == 1 else {})

    sf = connector(handler)
    for _ in range(4):
        sf.count("User")
    assert seen == [0.0, 0.0, 0.0, 30.0]  # two more calls fit before the reset, the third waits for it


def test_429_retry_after_pauses_every_caller(clock, monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(sfmod.time, "sleep", slept.append)
    seen: list[float] = []

    def handler(req):
        seen.append(clock())
        return httpx.Response(429, headers={"Retry-After": "7"}) if len(seen) == 1 else httpx.Response(200, text="5")

    a = connector(handler)
    assert a.count("User") == 5
    assert slept == [7.0] and seen == [0.0, 7.0]
    assert a.rate_usage["throttled"] == 1 and a.rate_usage["waited_s"] == 7.0

    # a second caller on the tenant, mid-pause, waits out the same Retry-After
    g = clock.guards[("api.sf.example.test", "co")]
    g.block(("tenant",), 7)
    b = connector(lambda req: httpx.Response(200, text="1"))
    start = clock()
    assert b.count("User") == 1 and clock() - start == 7.0


def test_the_old_x_ratelimit_header_is_not_read(clock):
    """SAP sends RateLimit and RateLimit-Policy (KBA 3792944), not X-RateLimit-Remaining: it no longer causes a wait."""
    sf = connector(lambda req: httpx.Response(200, text="5", headers={"X-RateLimit-Remaining": "0"}))
    sf.count("User")
    sf.count("User")
    assert clock() == 0 and sf.rate_usage["waited_s"] == 0


@pytest.mark.parametrize("link", [
    "https://evil.example.test/odata/v2/User?$skiptoken=2",
    "http://api.sf.example.test/odata/v2/User?$skiptoken=2",
    "//evil.example.test/odata/v2/User?$skiptoken=2",
    "https://api.sf.example.test:8443/odata/v2/User?$skiptoken=2",
    "https://user@api.sf.example.test/odata/v2/User?$skiptoken=2",
    "https://api.sf.example.test:x/odata/v2/User?$skiptoken=2",
])
def test_next_link_off_the_connection_host_is_refused(clock, link):
    hosts: list[str] = []

    def handler(req):
        hosts.append(str(req.url))
        return httpx.Response(200, json={"d": {"results": [{"userId": "1"}], "__next": link}})

    with pytest.raises(SAPConnectorError, match="next-page link"):
        connector(handler).read_entity_set("User")
    assert len(hosts) == 1 and hosts[0].startswith(BASE)  # the bearer token never left for the other host


def test_next_link_on_the_connection_host_is_followed(clock):
    seen: list[str] = []

    def handler(req):
        seen.append(str(req.url))
        if len(seen) == 1:
            return httpx.Response(200, json={"d": {"results": [{"userId": "1"}],
                                                   "__next": "https://API.sf.example.test:443/odata/v2/User?$skiptoken=2"}})
        return httpx.Response(200, json={"d": {"results": [{"userId": "2"}]}})

    assert list(connector(handler).read_entity_set("User")["userId"]) == ["1", "2"]
    assert seen[1] == f"{BASE}/odata/v2/User?%24skiptoken=2" or seen[1] == f"{BASE}/odata/v2/User?$skiptoken=2"


def test_a_live_move_load_is_throttled_and_reports_its_budget(clock):
    """The instance-move loader (its parallel upsert workers) goes through the same guard, and its report says what
    the run drew on the budget."""
    from api.services.migration import instance_move as im

    seen: list[float] = []

    def handler(req):
        seen.append(clock())
        if req.url.path.endswith("/upsert"):
            return httpx.Response(200, json={"d": [{"key": "k", "status": "OK", "httpCode": 200}] * 2})
        return httpx.Response(200, text="<edmx/>")  # the live run's ping ($metadata)

    recs = [(f"toyId=T{i}", {"toyId": f"T{i}"}) for i in range(120)]
    steps = [{"entity": "ToyEntity", "wave": 1, "method": "upsert", "pass": 1, "purge_type": "incremental",
              "batches": [recs[i:i + 2] for i in range(0, 120, 2)]}]
    rep = im.load(steps, connector(handler), im.MemoryStore(), dry_run=False)
    assert rep["status"] == "completed"
    assert rep["rate_budget"]["calls"]["upsert"] == 60 and rep["rate_budget"]["waited_s"] >= 120
    assert clock() >= 120  # 60 upserts at 25 a minute: three windows
