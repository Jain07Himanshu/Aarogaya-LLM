"""Lightweight SQLite persistence for request telemetry, incidents, routing events, and settings.

Privacy guarantee: User prompts and model completions are NEVER persisted here.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.health.health_monitor import nearest_rank_percentile


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class TelemetryStorage:
    """Thread-safe SQLite repository for observability metadata and routing history."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)
        if str(self._db_path) != ":memory:":
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    model TEXT NOT NULL,
                    role TEXT NOT NULL,
                    duration_ms REAL NOT NULL,
                    ttft_ms REAL,
                    status TEXT NOT NULL,
                    http_status INTEGER NOT NULL,
                    error_type TEXT,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    tokens_estimated INTEGER NOT NULL DEFAULT 0,
                    estimated_cost_usd REAL,
                    cost_display TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    routing_state TEXT NOT NULL,
                    simulated INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_requests_ts ON requests(timestamp DESC);
                CREATE INDEX IF NOT EXISTS idx_requests_model ON requests(model);
                CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status);

                CREATE TABLE IF NOT EXISTS routing_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    from_state TEXT NOT NULL,
                    to_state TEXT NOT NULL,
                    from_model TEXT NOT NULL,
                    to_model TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    simulated INTEGER NOT NULL DEFAULT 0,
                    details_json TEXT
                );

                CREATE TABLE IF NOT EXISTS incidents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    model TEXT,
                    request_id TEXT,
                    trace_id TEXT,
                    message TEXT NOT NULL,
                    simulated INTEGER NOT NULL DEFAULT 0,
                    metadata_json TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_incidents_ts ON incidents(timestamp DESC);

                CREATE TABLE IF NOT EXISTS runtime_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def record_request(self, record: dict[str, Any]) -> None:
        """Persist request metadata (never prompt or completion content)."""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO requests (
                    request_id, timestamp, model, role, duration_ms, ttft_ms,
                    status, http_status, error_type, input_tokens, output_tokens,
                    total_tokens, tokens_estimated, estimated_cost_usd, cost_display,
                    trace_id, routing_state, simulated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["request_id"],
                    record["timestamp"],
                    record["model"],
                    record["role"],
                    float(record["duration_ms"]),
                    record.get("ttft_ms"),
                    record["status"],
                    int(record["http_status"]),
                    record.get("error_type"),
                    int(record.get("input_tokens", 0)),
                    int(record.get("output_tokens", 0)),
                    int(record.get("total_tokens", 0)),
                    1 if record.get("tokens_estimated") else 0,
                    record.get("estimated_cost_usd"),
                    record.get("cost_display", "Pricing unavailable"),
                    record["trace_id"],
                    record["routing_state"],
                    1 if record.get("simulated") else 0,
                ),
            )
            self._conn.commit()

    def list_requests(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        model: str | None = None,
        status: str | None = None,
        since_iso: str | None = None,
    ) -> dict[str, Any]:
        """Return paginated and filtered request records."""
        clauses: list[str] = []
        params: list[Any] = []
        if model:
            clauses.append("model = ?")
            params.append(model)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if since_iso:
            clauses.append("timestamp >= ?")
            params.append(since_iso)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        offset = (page - 1) * page_size

        with self._lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) FROM requests {where_sql}", params
            ).fetchone()[0]
            rows = self._conn.execute(
                f"""
                SELECT * FROM requests {where_sql}
                ORDER BY timestamp DESC
                LIMIT ? OFFSET ?
                """,
                [*params, page_size, offset],
            ).fetchall()

        items = [self._row_to_request(r) for r in rows]
        return {
            "items": items,
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        }

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM requests WHERE request_id = ?", (request_id,)
            ).fetchone()
        return self._row_to_request(row) if row else None

    @staticmethod
    def _row_to_request(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["tokens_estimated"] = bool(d["tokens_estimated"])
        d["simulated"] = bool(d["simulated"])
        return d

    def record_routing_event(
        self,
        *,
        from_state: str,
        to_state: str,
        from_model: str,
        to_model: str,
        reason: str,
        simulated: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO routing_history (
                    timestamp, from_state, to_state, from_model, to_model,
                    reason, simulated, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_now_iso(),
                    from_state,
                    to_state,
                    from_model,
                    to_model,
                    reason,
                    1 if simulated else 0,
                    json.dumps(details or {}),
                ),
            )
            self._conn.commit()

    def list_routing_history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM routing_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["simulated"] = bool(d["simulated"])
            d["details"] = json.loads(d.pop("details_json") or "{}")
            results.append(d)
        return results

    def record_incident(
        self,
        *,
        severity: str,
        event_type: str,
        message: str,
        model: str | None = None,
        request_id: str | None = None,
        trace_id: str | None = None,
        simulated: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO incidents (
                    timestamp, severity, event_type, model, request_id,
                    trace_id, message, simulated, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_now_iso(),
                    severity,
                    event_type,
                    model,
                    request_id,
                    trace_id,
                    message,
                    1 if simulated else 0,
                    json.dumps(metadata or {}),
                ),
            )
            self._conn.commit()

    def list_incidents(
        self,
        *,
        limit: int = 100,
        event_type: str | None = None,
        severity: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM incidents {where_sql} ORDER BY id DESC LIMIT ?",
                [*params, limit],
            ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["simulated"] = bool(d["simulated"])
            d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
            results.append(d)
        return results

    def get_summary_metrics(self) -> dict[str, Any]:
        """Compute aggregate measured metrics from persisted request records."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT model, role, duration_ms, status, input_tokens, output_tokens,
                       total_tokens, estimated_cost_usd, simulated
                FROM requests
                ORDER BY timestamp ASC
                """
            ).fetchall()

        total_requests = len(rows)
        successful_requests = sum(1 for r in rows if r["status"] == "success")
        failed_requests = total_requests - successful_requests
        durations = sorted(float(r["duration_ms"]) for r in rows)
        avg_latency_ms = (sum(durations) / total_requests) if total_requests else 0.0
        p95_latency_ms = nearest_rank_percentile(durations, 95.0)

        total_input_tokens = sum(int(r["input_tokens"]) for r in rows)
        total_output_tokens = sum(int(r["output_tokens"]) for r in rows)
        cost_values = [float(r["estimated_cost_usd"]) for r in rows if r["estimated_cost_usd"] is not None]
        total_estimated_cost_usd = round(sum(cost_values), 6) if cost_values else None

        by_model: dict[str, dict[str, Any]] = {}
        for r in rows:
            m = r["model"]
            bucket = by_model.setdefault(
                m,
                {
                    "model": m,
                    "role": r["role"],
                    "requests": 0,
                    "successes": 0,
                    "failures": 0,
                    "durations": [],
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "estimated_cost_usd": 0.0,
                    "has_cost": False,
                },
            )
            bucket["requests"] += 1
            if r["status"] == "success":
                bucket["successes"] += 1
            else:
                bucket["failures"] += 1
            bucket["durations"].append(float(r["duration_ms"]))
            bucket["input_tokens"] += int(r["input_tokens"])
            bucket["output_tokens"] += int(r["output_tokens"])
            if r["estimated_cost_usd"] is not None:
                bucket["estimated_cost_usd"] += float(r["estimated_cost_usd"])
                bucket["has_cost"] = True

        model_stats: dict[str, Any] = {}
        for m, b in by_model.items():
            durs = sorted(b["durations"])
            avg_d = sum(durs) / len(durs) if durs else 0.0
            p95_d = nearest_rank_percentile(durs, 95.0)
            err_rate = (b["failures"] / b["requests"]) if b["requests"] else 0.0
            model_stats[m] = {
                "model": m,
                "role": b["role"],
                "requests": b["requests"],
                "successes": b["successes"],
                "failures": b["failures"],
                "error_rate": round(err_rate, 4),
                "avg_latency_ms": round(avg_d, 2),
                "p95_latency_ms": round(p95_d, 2),
                "input_tokens": b["input_tokens"],
                "output_tokens": b["output_tokens"],
                "estimated_cost_usd": round(b["estimated_cost_usd"], 6) if b["has_cost"] else None,
            }

        return {
            "total_requests": total_requests,
            "successful_requests": successful_requests,
            "failed_requests": failed_requests,
            "error_rate": round((failed_requests / total_requests) if total_requests else 0.0, 4),
            "avg_latency_ms": round(avg_latency_ms, 2),
            "p95_latency_ms": round(p95_latency_ms, 2),
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "total_tokens": total_input_tokens + total_output_tokens,
            "estimated_total_cost_usd": total_estimated_cost_usd,
            "models": model_stats,
        }

    def get_timeseries(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return recent request points ordered chronologically for dashboard charts."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT timestamp, model, role, duration_ms, status, input_tokens,
                       output_tokens, total_tokens, estimated_cost_usd, simulated
                FROM requests
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        points = [
            {
                "timestamp": r["timestamp"],
                "model": r["model"],
                "role": r["role"],
                "duration_ms": float(r["duration_ms"]),
                "status": r["status"],
                "is_error": 1 if r["status"] != "success" else 0,
                "input_tokens": int(r["input_tokens"]),
                "output_tokens": int(r["output_tokens"]),
                "total_tokens": int(r["total_tokens"]),
                "estimated_cost_usd": r["estimated_cost_usd"],
                "simulated": bool(r["simulated"]),
            }
            for r in reversed(rows)
        ]
        return points

    def load_runtime_entry(self, key: str) -> str | None:
        """Return raw JSON text for a runtime_settings key, or None if absent."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value_json FROM runtime_settings WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value_json"]) if row is not None else None

    def save_runtime_entries(self, entries: dict[str, dict[str, Any]]) -> None:
        """Atomically persist one or more runtime_settings entries inside one SQLite transaction."""
        if not entries:
            return
        now = utc_now_iso()
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                for key, payload in entries.items():
                    encoded = json.dumps(payload, allow_nan=False)
                    self._conn.execute(
                        """
                        INSERT INTO runtime_settings (key, value_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET
                            value_json = excluded.value_json,
                            updated_at = excluded.updated_at
                        """,
                        (key, encoded, now),
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def delete_runtime_entries(self, keys: tuple[str, ...] | list[str]) -> None:
        """Non-destructively remove only the specified keys from runtime_settings."""
        if not keys:
            return
        placeholders = ",".join("?" for _ in keys)
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    f"DELETE FROM runtime_settings WHERE key IN ({placeholders})",
                    list(keys),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
