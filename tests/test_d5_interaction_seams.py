"""Gate 4 D5: interaction-seam coverage (cross-wave, end-to-end).

Each test crosses at least two previously separate contracts:

1. APEX-003 price-dictation ban x APEX-008 ``action`` alias parsing:
   combined action+price smuggling (top-level, casing variants, nested
   dicts, and price fields buried in ``metadata``) must fail closed with
   zero broker/ledger mutation, while a valid action-only order fills.
2. APEX-003 next-bar paper engine x Wave 2 ledger: engine fills persist,
   survive restart/reload, reconcile detects direct-SQL tampering,
   duplicate fills across restart are rejected/idempotent at the right
   layer, and terminal orders never resurrect through a fresh engine.
3. APEX-002 provenance x APEX-007 read-only API: synthetic / unknown /
   blank-source / mixed records are represented verbatim (never
   laundered), GETs and contained POSTs create/mutate nothing on disk,
   and the provenance decision on the API payload is identical to the
   registry's own decision.
4. A5 exposure caps (water-filling) x paper engine: capped weights
   become next-bar orders whose positions/gross never exceed the caps,
   the uninvestable remainder stays as explicit cash, and invalid
   weights/caps fail before any order or ledger mutation.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import sqlite3
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from apex.api import APIServer
from apex.backtest.panel import build_panel
from apex.paper import Fill, Order, PaperBroker, PaperEngine, Rejection
from apex.paper.models import PaperOrderError
from apex.registry import (
    ExperimentRegistry,
    InvalidPromotion,
    _provenance_decision,
)
from apex.risk_engine import RiskError, enforce_exposure_limits


# ---------------------------------------------------------------- helpers
def _panel(opens, closes=None, symbol="A"):
    closes = list(opens) if closes is None else closes
    return build_panel(
        pd.DataFrame(
            {
                "timestamp": pd.date_range("2024-01-01", periods=len(opens), freq="h"),
                "open": [float(v) for v in opens],
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": [float(v) for v in closes],
                "volume": [1000.0] * len(opens),
                "symbol": symbol,
                "timeframe": "1h",
            }
        )
    )


def _multi_panel(prices: dict[str, float], bars: int = 3):
    frames = []
    for symbol, price in prices.items():
        frames.append(
            pd.DataFrame(
                {
                    "timestamp": pd.date_range("2024-01-01", periods=bars, freq="h"),
                    "open": [price] * bars,
                    "high": [price + 1.0] * bars,
                    "low": [price - 1.0] * bars,
                    "close": [price] * bars,
                    "volume": [1000.0] * bars,
                    "symbol": symbol,
                    "timeframe": "1h",
                }
            )
        )
    return build_panel(pd.concat(frames, ignore_index=True))


def _dir_snapshot(root: Path) -> dict[str, tuple[str, int]]:
    return {
        p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in sorted(root.iterdir())
        if p.is_file()
    }


# ============================================================ seam 1
# APEX-003 price ban x APEX-008 action alias
_SMUGGLING_PAYLOADS = [
    # action alias + top-level price / unknown fields
    {"symbol": "A", "action": "buy", "quantity": 1.0, "price": 1.0},
    {"symbol": "A", "action": "buy", "quantity": 1.0, "reference_price": 1.0},
    {"symbol": "A", "action": "buy", "quantity": 1.0, "execution_price": 1.0},
    {"symbol": "A", "action": "buy", "quantity": 1.0, "bogus": 1},
    # casing variants of the price key are still unknown fields
    {"symbol": "A", "action": "buy", "quantity": 1.0, "Price": 1.0},
    {"symbol": "A", "action": "buy", "quantity": 1.0, "PRICE": 1.0},
    {"symbol": "A", "action": "buy", "quantity": 1.0, "Reference_Price": 1.0},
    {"symbol": "A", "action": "buy", "quantity": 1.0, " price ": 1.0},
    # casing variants of the alias key itself do not parse as action
    {"symbol": "A", "Action": "buy", "quantity": 1.0},
    {"symbol": "A", "ACTION": "buy", "quantity": 1.0},
    # agreeing side+action does not launder a smuggled price
    {"symbol": "A", "side": "BUY", "action": "buy", "quantity": 1.0, "price": 1.0},
    # conflicting side+action plus price: fails either way
    {"symbol": "A", "side": "buy", "action": "sell", "quantity": 1.0, "price": 1.0},
    # price nested in an unknown sub-dict
    {"symbol": "A", "action": "buy", "quantity": 1.0, "order": {"price": 1.0}},
    # price buried in metadata (flat, casing, nested, in a list, deep)
    {"symbol": "A", "action": "buy", "quantity": 1.0, "metadata": {"price": 1.0}},
    {"symbol": "A", "action": "buy", "quantity": 1.0, "metadata": {"Price": 1.0}},
    {
        "symbol": "A", "action": "buy", "quantity": 1.0,
        "metadata": {"reference_price": 1.0},
    },
    {
        "symbol": "A", "action": "buy", "quantity": 1.0,
        "metadata": {"nested": {"execution_price": 1.0}},
    },
    {
        "symbol": "A", "action": "buy", "quantity": 1.0,
        "metadata": {"legs": [{"symbol": "A", "fill_price": 1.0}]},
    },
    {
        "symbol": "A", "action": "buy", "quantity": 1.0,
        "metadata": {"a": {"b": {"c": {"limit_price": 1.0}}}},
    },
    # fullwidth / zero-width disguises normalize to the same key
    {"symbol": "A", "action": "buy", "quantity": 1.0,
     "metadata": {"ｐｒｉｃｅ": 1.0}},
    {"symbol": "A", "action": "buy", "quantity": 1.0,
     "metadata": {"pri\u200bce": 1.0}},
    # a limit_price on a market order is an ignored price field: refuse it
    # rather than silently filling at market under a dictated-price claim
    {"symbol": "A", "action": "buy", "quantity": 1.0, "limit_price": 1.0},
    {
        "symbol": "A", "action": "buy", "quantity": 1.0,
        "order_type": "market", "limit_price": 1.0,
    },
]


@pytest.mark.parametrize("payload", _SMUGGLING_PAYLOADS)
def test_seam1_action_plus_price_smuggling_fails_closed_no_mutation(payload):
    broker = PaperBroker(
        initial_cash=10_000.0, prices={"A": 100.0}, fee_bps=0.0, slippage_bps=0.0
    )
    seed = broker.submit_order(
        {"symbol": "A", "action": "buy", "quantity": 1.0, "order_id": "seed-1"}
    )
    assert isinstance(seed, Fill)
    before = broker.ledger.snapshot()
    with pytest.raises(PaperOrderError):
        broker.submit_order({**payload, "order_id": "smuggle-1"})
    # Zero mutation: cash, positions, fills, and orders are untouched,
    # and the smuggled order id was never persisted in any state.
    assert broker.ledger.snapshot() == before
    assert broker.get_order("smuggle-1") is None
    assert broker.ledger.reconcile()["ok"]


def test_seam1_direct_order_metadata_price_and_market_limit_fail_closed():
    with pytest.raises(PaperOrderError, match="metadata"):
        Order("A", "buy", 1.0, metadata={"price": 1.0})
    with pytest.raises(PaperOrderError, match="metadata"):
        Order("A", "buy", 1.0, metadata={"deep": [{"reference-price": 1.0}]})
    with pytest.raises(PaperOrderError, match="limit_price"):
        Order("A", "buy", 1.0, order_type="market", limit_price=1.0)
    # Non-price metadata (including the word price in a value) is fine,
    # and a genuine limit order still carries its limit_price.
    ok = Order(
        "A", "buy", 1.0, order_type="limit", limit_price=90.0,
        metadata={"source": "test", "note": "price discovery"},
    )
    assert ok.limit_price == pytest.approx(90.0)
    assert dict(ok.metadata)["note"] == "price discovery"


def test_seam1_mutated_order_price_fields_refused_at_ledger_record():
    # A frozen Order mutated via object.__setattr__ after construction
    # must not smuggle price fields past the broker into the ledger:
    # record-time revalidation reconstructs the order and refuses.
    broker = PaperBroker(
        initial_cash=10_000.0, prices={"A": 100.0}, fee_bps=0.0, slippage_bps=0.0
    )
    before = broker.ledger.snapshot()
    mutated_meta = Order("A", "buy", 1.0, order_id="mut-1")
    object.__setattr__(mutated_meta, "metadata", {"price": 1.0})
    result = broker.submit_order(mutated_meta)
    assert isinstance(result, Rejection) and result.persisted is False
    assert "metadata" in result.reason
    mutated_limit = Order("A", "buy", 1.0, order_id="mut-2")
    object.__setattr__(mutated_limit, "limit_price", 1.0)
    result = broker.submit_order(mutated_limit)
    assert isinstance(result, Rejection) and result.persisted is False
    assert "limit_price" in result.reason
    assert broker.ledger.snapshot() == before
    assert broker.ledger.reconcile()["ok"]


def test_seam1_valid_action_only_order_fills_at_market_price():
    broker = PaperBroker(
        initial_cash=10_000.0, prices={"A": 100.0}, fee_bps=0.0, slippage_bps=0.0
    )
    for payload, order_id in (
        ({"symbol": "A", "action": "buy", "quantity": 1.0}, "act-1"),
        ({"symbol": "A", "action": "BUY", "quantity": 1.0}, "act-2"),
        ({"symbol": "A", "side": "Buy", "action": "bUy", "quantity": 1.0}, "act-3"),
    ):
        fill = broker.submit_order({**payload, "order_id": order_id})
        assert isinstance(fill, Fill), payload
        assert fill.price == pytest.approx(100.0)
    assert broker.get_position("A").quantity == pytest.approx(3.0)
    assert broker.ledger.reconcile()["ok"]


def test_seam1_engine_rejects_smuggled_dicts_and_fills_only_valid_action():
    panel = _panel([100.0, 200.0, 300.0], [110.0, 210.0, 310.0])
    engine = PaperEngine(initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0)
    before = engine.broker.ledger.snapshot()
    seen: dict[str, Any] = {}

    def strategy(prices, context):
        if context.index != 0:
            return None
        # context.submit crosses the same parse boundary.
        with pytest.raises(PaperOrderError):
            context.submit(
                {"symbol": "A", "action": "buy", "quantity": 1.0,
                 "metadata": {"price": 1.0}, "order_id": "ctx-smuggle"}
            )
        seen["snapshot_after_ctx_submit"] = engine.broker.ledger.snapshot()
        return [
            {"symbol": "A", "action": "buy", "quantity": 1.0,
             "price": 1.0, "order_id": "eng-smuggle-1"},
            {"symbol": "A", "action": "buy", "quantity": 1.0,
             "Price": 1.0, "order_id": "eng-smuggle-2"},
            {"symbol": "A", "action": "buy", "quantity": 1.0,
             "metadata": {"nested": {"price": 1.0}},
             "order_id": "eng-smuggle-3"},
            {"symbol": "A", "action": "buy", "quantity": 2.0,
             "order_id": "eng-valid"},
        ]

    result = engine.run(panel, strategy=strategy)
    # The refused context.submit mutated nothing at decision time.
    assert seen["snapshot_after_ctx_submit"] == before
    # Only the valid action-only order filled, at the next bar's open.
    assert [f.order_id for f in result.fills] == ["eng-valid"]
    assert result.fills[0].price == pytest.approx(200.0)
    assert len(result.rejections) == 3
    assert all(f.price != pytest.approx(1.0) for f in result.fills)
    # Ledger holds exactly the valid order; smuggled ids never persisted.
    assert [o["order_id"] for o in engine.broker.get_orders()] == ["eng-valid"]
    assert engine.broker.get_cash() == pytest.approx(10_000.0 - 400.0)
    assert engine.broker.ledger.reconcile()["ok"]


# ============================================================ seam 2
# APEX-003 engine x Wave 2 ledger / restart / reconcile
def _engine_run_to_ledger(path: Path):
    """Buy bar0->fill bar1, sell bar1->fill bar2, oversell bar2->reject
    bar3, final-bar order expires unpersisted."""
    panel = _panel(
        [100.0, 110.0, 120.0, 130.0, 140.0],
        [105.0, 115.0, 125.0, 135.0, 145.0],
    )
    engine = PaperEngine(
        initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0,
        ledger_path=str(path),
    )

    def strategy(prices, context):
        return {
            0: Order("A", "buy", 2.0, order_id="e-buy"),
            1: Order("A", "sell", 1.0, order_id="e-sell"),
            2: Order("A", "sell", 99.0, order_id="e-reject"),
            4: Order("A", "buy", 1.0, order_id="e-expire"),
        }.get(context.index)

    result = engine.run(panel, strategy=strategy)
    return engine, panel, result


def test_seam2_engine_fills_persist_restart_reconcile_terminal_no_resurrect(tmp_path):
    path = tmp_path / "paper.db"
    engine, panel, result = _engine_run_to_ledger(path)
    # Next-bar-open fills, persisted terminal rejection, final-bar expiry.
    assert [(f.order_id, f.price) for f in result.fills] == [
        ("e-buy", pytest.approx(110.0)),
        ("e-sell", pytest.approx(120.0)),
    ]
    assert int(result.fills[0].timestamp) == int(panel.timestamps[1])
    assert int(result.fills[1].timestamp) == int(panel.timestamps[2])
    rejections = {r.order_id: r for r in result.rejections}
    assert rejections["e-reject"].persisted is True
    assert "insufficient quantity" in rejections["e-reject"].reason
    assert rejections["e-expire"].persisted is False
    assert engine.broker.get_order("e-expire") is None
    assert engine.broker.get_cash() == pytest.approx(9_900.0)
    position = engine.broker.get_position("A")
    assert position.quantity == pytest.approx(1.0)
    assert position.average_cost == pytest.approx(110.0)
    assert position.realized_pnl == pytest.approx(10.0)
    assert engine.broker.ledger.reconcile()["ok"]
    snapshot_before = engine.broker.ledger.snapshot()
    engine.broker.ledger.close()

    # Restart: different constructor cash/prices must not rewrite state.
    broker = PaperBroker(
        initial_cash=1.0, prices={"A": 999.0}, fee_bps=0.0,
        slippage_bps=0.0, ledger_path=path,
    )
    try:
        assert broker.ledger.snapshot() == snapshot_before
        assert broker.ledger.reconcile()["ok"]

        # Duplicate fill at the ledger layer is an explicit error, and
        # the broker layer returns the original fill idempotently.
        with pytest.raises(PaperOrderError):
            broker.ledger.record_fill(
                Fill("e-buy", "A", "buy", 2.0, 110.0)
            )
        with pytest.raises(PaperOrderError):
            broker.ledger.record_filled_order(
                Order("A", "buy", 2.0, order_id="e-buy"),
                Fill("e-buy", "A", "buy", 2.0, 110.0),
            )
        assert broker.ledger.snapshot() == snapshot_before
        again = broker.submit_order(Order("A", "buy", 2.0, order_id="e-buy"))
        assert isinstance(again, Fill) and again.price == pytest.approx(110.0)
        # Terminal rejection stays rejected even though it could fill now
        # against a changed payload/price; conflicting reuse also refuses.
        rejected = broker.submit_order(Order("A", "sell", 99.0, order_id="e-reject"))
        assert isinstance(rejected, Rejection) and rejected.persisted is True
        conflict = broker.submit_order(Order("A", "buy", 5.0, order_id="e-buy"))
        assert isinstance(conflict, Rejection)
        assert "different payload" in conflict.reason
        assert broker.ledger.snapshot() == snapshot_before

        # A fresh engine resubmitting terminal ids resurrects nothing:
        # it surfaces the original fill/rejection and writes no new rows.
        engine2 = PaperEngine(broker=broker)

        def resubmit(prices, context):
            if context.index == 0:
                return [
                    Order("A", "buy", 2.0, order_id="e-buy"),
                    Order("A", "sell", 99.0, order_id="e-reject"),
                ]
            return None

        result2 = engine2.run(_panel([50.0, 60.0, 70.0]), strategy=resubmit)
        assert [f.order_id for f in result2.fills] == ["e-buy"]
        assert result2.fills[0].price == pytest.approx(110.0)  # original
        assert [r.order_id for r in result2.rejections] == ["e-reject"]
        assert broker.ledger.snapshot() == snapshot_before
        assert broker.ledger.reconcile()["ok"]
    finally:
        broker.ledger.close()


@pytest.mark.parametrize(
    "tamper,needle",
    [
        ("UPDATE cash SET amount = amount + 50.0 WHERE id = 1", "cash"),
        ("UPDATE positions SET quantity = quantity + 1.0 WHERE symbol = 'A'",
         "position"),
        ("UPDATE fills SET price = 1.0 WHERE order_id = 'e-buy'", "cash"),
        ("UPDATE orders SET status = 'rejected' WHERE order_id = 'e-buy'",
         "e-buy"),
        ("DELETE FROM fills WHERE order_id = 'e-sell'", "cash"),
    ],
)
def test_seam2_reconcile_detects_direct_sql_tampering_after_restart(
    tmp_path, tamper, needle
):
    path = tmp_path / "paper.db"
    engine, _, _ = _engine_run_to_ledger(path)
    assert engine.broker.ledger.reconcile()["ok"]
    engine.broker.ledger.close()

    conn = sqlite3.connect(path)
    try:
        conn.execute(tamper)
        conn.commit()
    finally:
        conn.close()

    broker = PaperBroker(
        initial_cash=10_000.0, prices={"A": 100.0}, ledger_path=path
    )
    try:
        report = broker.ledger.reconcile()
        assert report["ok"] is False
        assert report["discrepancies"]
        assert needle in " ".join(report["discrepancies"]).lower()
    finally:
        broker.ledger.close()


def test_seam2_duplicate_fill_insert_across_restart_violates_unique(tmp_path):
    path = tmp_path / "paper.db"
    engine, _, _ = _engine_run_to_ledger(path)
    engine.broker.ledger.close()

    conn = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO fills(order_id, symbol, side, quantity, price,"
                " fees, slippage, timestamp, status) VALUES"
                " ('e-buy', 'A', 'buy', 2.0, 110.0, 0.0, 0.0, NULL, 'filled')"
            )
        conn.rollback()
    finally:
        conn.close()

    broker = PaperBroker(
        initial_cash=10_000.0, prices={"A": 100.0}, ledger_path=path
    )
    try:
        assert len(broker.get_fills()) == 2
        assert broker.ledger.reconcile()["ok"]
    finally:
        broker.ledger.close()


# ============================================================ seam 3
# APEX-002 provenance x APEX-007 read-only API
@pytest.fixture
def serve(monkeypatch):
    # Undo the global socket guard for loopback-only servers.
    monkeypatch.undo()
    servers: list[APIServer] = []

    def _serve(db: str, **kwargs: Any) -> tuple[APIServer, int]:
        server = APIServer(db, host="127.0.0.1", port=0, **kwargs).start()
        servers.append(server)
        return server, int(server._server.server_address[1])

    yield _serve
    for server in servers:
        server.stop()


def _request(port, method, path, *, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", f"127.0.0.1:{port}")
        items = headers.items() if isinstance(headers, dict) else (headers or [])
        for name, value in items:
            conn.putheader(name, value)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        response = conn.getresponse()
        raw = response.read()
    finally:
        conn.close()
    try:
        return response.status, json.loads(raw)
    except json.JSONDecodeError:
        return response.status, raw.decode("utf-8")


_PROVENANCE_CASES = {
    "synthetic": {"source": "synthetic", "fingerprint": "syn-fp",
                  "symbols": ["AAA/USD"], "timeframe": "1h", "rows": 100},
    "unknown": {"source": "unknown", "fingerprint": "unk-fp",
                "symbols": ["AAA/USD"], "timeframe": "1h", "rows": 100},
    "blank": {"source": "", "fingerprint": "blank-fp",
              "symbols": ["AAA/USD"], "timeframe": "1h", "rows": 100},
    "mixed": {"source": "mixed", "fingerprint": "mixed-fp",
              "symbols": ["AAA/USD"], "timeframe": "1h", "rows": 100},
    "eligible": {"source_type": "local_file", "source": "fixture.csv",
                 "fingerprint": "real-fp", "symbols": ["AAA/USD"],
                 "timeframe": "1h", "rows": 100},
}


def test_seam3_provenance_api_readonly_decision_identical(serve, tmp_path):
    db = tmp_path / "registry.sqlite3"
    run_ids: dict[str, str] = {}
    with ExperimentRegistry(str(db)) as registry:
        experiment = registry.create_experiment("d5-seam3")
        for label, dataset in _PROVENANCE_CASES.items():
            run_ids[label] = registry.record_run(
                experiment, config={"case": label},
                metrics={"sharpe": 1.0}, dataset=dict(dataset),
                status="COMPLETED", recorded_by="alice",
            )
    before = _dir_snapshot(tmp_path)
    _, port = serve(str(db))

    # GET surface: health, list, every detail, dashboard, missing run.
    status, health = _request(port, "GET", "/api/health")
    assert status == 200 and health["live_enabled"] is False
    assert health["registry_exists"] is True
    status, listed = _request(port, "GET", "/api/runs?limit=50")
    assert status == 200 and listed["count"] == len(run_ids)
    summaries = {r["run_id"]: r for r in listed["runs"]}
    details: dict[str, Any] = {}
    for label, run_id in run_ids.items():
        # Ineligible provenance is never represented as validated/promoted.
        assert summaries[run_id]["status"] == "COMPLETED", label
        status, detail = _request(port, "GET", f"/api/runs/{run_id}")
        assert status == 200, label
        details[label] = detail
        # Dataset round-trips verbatim: blank stays blank, synthetic
        # stays synthetic -- the API launders nothing.
        assert detail["dataset"]["source"] == _PROVENANCE_CASES[label]["source"]
        assert detail["status"] == "COMPLETED"
    status, _ = _request(port, "GET", "/")
    assert status == 200
    status, _ = _request(port, "GET", "/api/runs/does-not-exist")
    assert status == 404

    # POST containment in the same state: foreign origin, non-JSON,
    # wrong path, wrong method -- then a valid synthetic backtest that
    # computes in memory and records nothing.
    body = json.dumps({"strategy": "equal_weight", "bars": 200}).encode()
    status, _ = _request(
        port, "POST", "/api/backtest", body=body,
        headers={"Content-Type": "application/json",
                 "Origin": "https://evil.example"},
    )
    assert status == 403
    status, _ = _request(
        port, "POST", "/api/backtest", body=body,
        headers={"Content-Type": "text/plain"},
    )
    assert status == 415
    status, _ = _request(
        port, "POST", "/api/runs", body=body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 404
    status, _ = _request(port, "PUT", "/api/backtest")
    assert status == 405
    status, payload = _request(
        port, "POST", "/api/backtest", body=body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 200 and payload["synthetic"] is True

    # Nothing on disk changed: same files, bytes, and mtimes; no
    # sidecars created; the synthetic POST recorded no run.
    assert _dir_snapshot(tmp_path) == before
    status, listed = _request(port, "GET", "/api/runs?limit=50")
    assert status == 200 and listed["count"] == len(run_ids)
    assert _dir_snapshot(tmp_path) == before

    # Registry decision == decision on the API payload, for every case,
    # and promotion refuses ineligible provenance by name (eligible
    # COMPLETED refuses on status instead -- a different gate).
    with ExperimentRegistry(str(db), read_only=True) as registry:
        for label, run_id in run_ids.items():
            stored = registry.get_run(run_id)
            registry_decision = _provenance_decision(stored.dataset)
            api_decision = _provenance_decision(details[label]["dataset"])
            assert api_decision == registry_decision, label
            assert registry.is_promoted(run_id) is False
            if label == "eligible":
                assert registry_decision.eligible is True
                with pytest.raises(InvalidPromotion, match="status"):
                    registry.promote(
                        run_id, approved_by="metta", approval_ref="ref-1"
                    )
            else:
                assert registry_decision.eligible is False, label
                assert registry_decision.reason
                with pytest.raises(InvalidPromotion, match="provenance"):
                    registry.promote(
                        run_id, approved_by="metta", approval_ref="ref-1"
                    )
    assert _dir_snapshot(tmp_path) == before


def test_seam3_missing_registry_api_creates_nothing_and_post_contained(
    serve, tmp_path
):
    db = tmp_path / "nested" / "registry.sqlite3"
    _, port = serve(str(db))
    status, health = _request(port, "GET", "/api/health")
    assert status == 200 and health["registry_exists"] is False
    status, listed = _request(port, "GET", "/api/runs")
    assert status == 200 and listed == {"runs": [], "count": 0}
    body = json.dumps({"strategy": "equal_weight", "bars": 200}).encode()
    status, payload = _request(
        port, "POST", "/api/backtest", body=body,
        headers={"Content-Type": "application/json",
                 "Origin": "https://evil.example"},
    )
    assert status == 403
    status, payload = _request(
        port, "POST", "/api/backtest", body=body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 200 and payload["synthetic"] is True
    # Neither the GETs nor the synthetic POST created a registry.
    assert not (tmp_path / "nested").exists()
    assert list(tmp_path.iterdir()) == []


# ============================================================ seam 4
# A5 caps (water-filling) x paper engine
def _capped_strategy(symbols, raw_weights, **cap_kwargs):
    """Strategy: cap raw weights, then order weight*equity/price of each
    name on bar 0 (fills at bar 1's open). Zero-weight names order
    nothing. Invalid weights raise before any order is queued."""
    captured: dict[str, Any] = {}

    def strategy(prices, context):
        if context.index != 0:
            return None
        capped = enforce_exposure_limits(list(raw_weights), **cap_kwargs)
        captured["capped"] = [float(w) for w in capped]
        orders = []
        for symbol, weight in zip(symbols, capped):
            if float(weight) == 0.0:
                continue
            quantity = float(weight) * context.equity() / context.prices[symbol]
            orders.append(
                Order(symbol, "buy", quantity, order_id=f"cap-{symbol}")
            )
        captured["orders"] = orders
        return orders

    return strategy, captured


def _assert_caps_held(engine, prices, *, max_weight, max_gross=None):
    equity = engine.broker.get_equity(prices)
    gross = 0.0
    for symbol, position in engine.broker.get_positions().items():
        exposure = abs(position.market_value(prices[symbol])) / equity
        assert exposure <= max_weight + 1e-9, (symbol, exposure)
        gross += exposure
    if max_gross is not None:
        assert gross <= max_gross + 1e-9, gross
    return equity, gross


def test_seam4_capped_waterfilling_weights_become_orders_within_caps():
    prices = {"A": 100.0, "B": 50.0, "C": 25.0}
    engine = PaperEngine(initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0)
    strategy, captured = _capped_strategy(
        ["A", "B", "C"], [0.9, 0.05, 0.05], max_weight=0.4
    )
    result = engine.run(_multi_panel(prices), strategy=strategy)
    # Water-filling: A capped at 0.4, remainder redistributed to B/C.
    assert captured["capped"] == pytest.approx([0.4, 0.3, 0.3])
    assert result.rejections == []
    assert {f.order_id for f in result.fills} == {"cap-A", "cap-B", "cap-C"}
    # Fills at next-bar opens (== decision prices here by construction).
    assert {f.symbol: f.price for f in result.fills} == prices
    equity, gross = _assert_caps_held(engine, prices, max_weight=0.4, max_gross=1.0)
    assert equity == pytest.approx(10_000.0)
    assert gross == pytest.approx(1.0)
    assert engine.broker.get_cash() == pytest.approx(0.0, abs=1e-6)
    assert engine.broker.ledger.reconcile()["ok"]


def test_seam4_saturated_caps_leave_explicit_cash_remainder():
    prices = {"A": 100.0, "B": 100.0}
    engine = PaperEngine(initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0)
    strategy, captured = _capped_strategy(
        ["A", "B"], [0.9, 0.1], max_weight=0.4
    )
    result = engine.run(_multi_panel(prices), strategy=strategy)
    # Both names saturate at the cap; the cap is never broken to reach
    # full investment, so 20% remains as explicit cash.
    assert captured["capped"] == pytest.approx([0.4, 0.4])
    assert result.rejections == []
    equity, gross = _assert_caps_held(engine, prices, max_weight=0.4, max_gross=0.8)
    assert gross == pytest.approx(0.8)
    assert engine.broker.get_cash() == pytest.approx(2_000.0)
    assert engine.broker.get_cash() / equity == pytest.approx(0.2)
    assert engine.broker.ledger.reconcile()["ok"]


def test_seam4_gross_cap_and_cash_buffer_bound_engine_exposure():
    prices = {"A": 100.0, "B": 100.0, "C": 100.0}
    engine = PaperEngine(initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0)
    strategy, captured = _capped_strategy(
        ["A", "B", "C"], [1.0, 1.0, 1.0],
        max_weight=0.4, max_gross=0.5, cash_buffer=0.1,
    )
    result = engine.run(_multi_panel(prices), strategy=strategy)
    # Target gross = 0.5 * (1 - 0.1) = 0.45, split evenly.
    assert captured["capped"] == pytest.approx([0.15, 0.15, 0.15])
    assert result.rejections == []
    _, gross = _assert_caps_held(engine, prices, max_weight=0.4, max_gross=0.45)
    assert gross == pytest.approx(0.45)
    assert engine.broker.get_cash() == pytest.approx(5_500.0)
    assert engine.broker.ledger.reconcile()["ok"]


@pytest.mark.parametrize(
    "raw_weights,cap_kwargs",
    [
        ([float("nan"), 0.5], {"max_weight": 0.4}),
        ([float("inf"), 0.5], {"max_weight": 0.4}),
        ([-0.5, 0.5], {"max_weight": 0.4}),          # short without opt-in
        ([0.0, 0.0], {"max_weight": 0.4}),           # no gross exposure
        ([True, 0.5], {"max_weight": 0.4}),          # bool is not a weight
        (["0.5", 0.5], {"max_weight": 0.4}),         # string is not a weight
        ([], {"max_weight": 0.4}),                   # empty
        ([0.5, 0.5], {"max_weight": 0.0}),           # invalid cap
        ([0.5, 0.5], {"max_weight": 1.5}),           # invalid cap
        ([0.5, 0.5], {"max_weight": 0.4, "max_gross": 0.0}),
        ([0.5, 0.5], {"max_weight": 0.4, "cash_buffer": 1.0}),
        ([0.5, 0.5], {"max_weight": 0.4, "allow_short": "false"}),
    ],
)
def test_seam4_invalid_weights_fail_before_any_order_or_mutation(
    raw_weights, cap_kwargs
):
    prices = {"A": 100.0, "B": 100.0}
    engine = PaperEngine(initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0)
    before = engine.broker.ledger.snapshot()
    strategy, captured = _capped_strategy(["A", "B"], raw_weights, **cap_kwargs)
    with pytest.raises(RiskError):
        engine.run(_multi_panel(prices), strategy=strategy)
    # Failure happened at weight validation: no order was ever queued
    # and the ledger is byte-for-byte the pre-run snapshot.
    assert "orders" not in captured
    assert engine.broker.ledger.snapshot() == before
    assert engine.broker.get_orders() == []
    assert engine.broker.get_fills() == []
    assert engine.broker.ledger.reconcile()["ok"]
