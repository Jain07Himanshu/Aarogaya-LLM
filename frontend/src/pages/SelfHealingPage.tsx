import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Flame,
  Lock,
  RotateCcw,
  ShieldAlert,
} from "lucide-react";
import { useState } from "react";
import { useAdminAuth } from "../context/AdminAuthContext";
import { api } from "../services/api";
import type { FaultInjectionStatus, RoutingHistoryEvent, RoutingStatus } from "../types/api";
import { HealthBadge, RoutingStateBadge, SimulatedBadge } from "../components/StatusBadges";

const STATES = ["PRIMARY_ACTIVE", "FALLBACK_ACTIVE", "RECOVERY_CHECK", "PRIMARY_RESTORED"] as const;

interface ActionFeedback {
  type: "success" | "error";
  message: string;
}

export function SelfHealingPage({
  routing,
  history,
  faultStatus,
  onRefresh,
}: {
  routing: RoutingStatus | null;
  history: RoutingHistoryEvent[];
  faultStatus: FaultInjectionStatus | null;
  onRefresh: () => void | Promise<void>;
}) {
  const { adminToken, setAdminToken } = useAdminAuth();
  const [feedback, setFeedback] = useState<ActionFeedback | null>(null);
  const [busy, setBusy] = useState(false);

  const faultEnabled = Boolean(faultStatus?.enabled);

  async function runFaultAction(fn: () => Promise<unknown>, successText: string) {
    if (!faultEnabled || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      await fn();
      await onRefresh();
      setFeedback({ type: "success", message: successText });
    } catch (err) {
      setFeedback({
        type: "error",
        message: err instanceof Error ? err.message : "Fault-injection action failed.",
      });
    } finally {
      setBusy(false);
    }
  }

  if (!routing) return <div className="text-sm text-slate-400">Loading self-healing state...</div>;

  const isFallbackOrRecovery =
    routing.state === "FALLBACK_ACTIVE" || routing.state === "RECOVERY_CHECK";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">Self-Healing Center</h1>
          <p className="text-xs text-slate-400">
            Autonomous backend circuit breaker, cooldown timer, and recovery probe monitoring
          </p>
        </div>
        <RoutingStateBadge state={routing.state} />
      </div>

      {isFallbackOrRecovery && (
        <div className="card-surface p-4 border-amberpulse-500/40 bg-amberpulse-500/10 flex items-start gap-3">
          <AlertTriangle className="w-5 h-5 text-amberpulse-400 shrink-0 mt-0.5" />
          <div className="text-xs space-y-1">
            <div className="font-semibold text-amberpulse-300">
              Automatic Fallback Active — Traffic Routed to {routing.active_model}
            </div>
            <div className="text-slate-300">{routing.reason}</div>
          </div>
        </div>
      )}

      {routing.state === "PRIMARY_RESTORED" && (
        <div className="card-surface p-4 border-emerald-500/40 bg-emerald-500/10 flex items-start gap-3">
          <CheckCircle2 className="w-5 h-5 text-emerald-400 shrink-0 mt-0.5" />
          <div className="text-xs space-y-1">
            <div className="font-semibold text-emerald-300">
              Primary Model Restored — Traffic Returned to {routing.primary.model}
            </div>
            <div className="text-slate-300">{routing.reason}</div>
          </div>
        </div>
      )}

      <div className="card-surface p-5">
        <div className="text-xs uppercase tracking-wider text-slate-400 font-semibold mb-3">
          Router State Machine
        </div>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {STATES.map((s) => {
            const active = routing.state === s;
            return (
              <div
                key={s}
                className={`p-3 rounded-lg border text-center font-mono text-xs ${
                  active
                    ? "bg-teal-500/15 border-teal-500/50 text-teal-300 font-semibold"
                    : "bg-navy-950/70 border-slate-800 text-slate-500"
                }`}
              >
                {s}
              </div>
            );
          })}
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 text-xs">
        <InfoTile label="Current Routing Reason" value={routing.reason} />
        <InfoTile
          label="Last Model Switch"
          value={routing.last_switch_at ? new Date(routing.last_switch_at).toLocaleString() : "None"}
        />
        <InfoTile
          label="Cooldown Remaining"
          value={`${routing.cooldown_remaining_seconds.toFixed(1)} s`}
        />
        <InfoTile
          label="Recovery Probe Progress"
          value={`${routing.recovery_successes} / ${routing.recovery_target} successes`}
        />
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="card-surface p-4 flex items-center justify-between">
          <div>
            <div className="text-xs text-slate-400">Primary Model Health</div>
            <div className="text-sm font-mono text-slate-100 mt-1">{routing.primary.model}</div>
            <div className="text-xs text-slate-500 mt-0.5">
              p95: {routing.primary.p95_latency_ms.toFixed(0)} ms · err:{" "}
              {(routing.primary.error_rate * 100).toFixed(1)}% ({routing.primary.sample_count}{" "}
              samples)
            </div>
          </div>
          <HealthBadge healthy={routing.primary.healthy} />
        </div>
        <div className="card-surface p-4 flex items-center justify-between">
          <div>
            <div className="text-xs text-slate-400">Backup Model Health</div>
            <div className="text-sm font-mono text-slate-100 mt-1">{routing.backup.model}</div>
            <div className="text-xs text-slate-500 mt-0.5">
              p95: {routing.backup.p95_latency_ms.toFixed(0)} ms · err:{" "}
              {(routing.backup.error_rate * 100).toFixed(1)}% ({routing.backup.sample_count} samples)
            </div>
          </div>
          <HealthBadge healthy={routing.backup.healthy} />
        </div>
      </div>

      <div className="card-surface p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amberpulse-400" />
            <h2 className="text-sm font-semibold text-slate-200">
              Controlled Fault Injection (Development Only)
            </h2>
            {(faultStatus?.slowdown_active || faultStatus?.error_injection_active) && (
              <SimulatedBadge />
            )}
          </div>
          {feedback && (
            <span
              role={feedback.type === "error" ? "alert" : "status"}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border text-xs ${
                feedback.type === "error"
                  ? "border-red-500/40 bg-red-950/40 text-red-300"
                  : "border-teal-500/40 bg-teal-500/10 text-teal-300"
              }`}
            >
              {feedback.type === "error" ? (
                <AlertCircle className="w-3.5 h-3.5 shrink-0" />
              ) : (
                <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
              )}
              {feedback.message}
            </span>
          )}
        </div>

        {!faultEnabled ? (
          <div
            data-testid="fault-injection-disabled"
            className="p-3 rounded-lg bg-navy-950 border border-slate-800 text-xs text-slate-400 flex items-center gap-2"
          >
            <Lock className="w-4 h-4 text-slate-500 shrink-0" />
            <span>
              Controlled fault injection is unavailable because the backend has disabled fault
              injection in this environment.
            </span>
          </div>
        ) : (
          <>
            {(faultStatus?.slowdown_active || faultStatus?.error_injection_active) && (
              <div className="text-xs font-mono text-amberpulse-300 bg-amberpulse-500/10 border border-amberpulse-500/30 rounded-lg px-3 py-2">
                {faultStatus.slowdown_active && (
                  <span>
                    Active slowdown: +{faultStatus.slowdown_delay_seconds}s on{" "}
                    {faultStatus.slowdown_target}
                    {faultStatus.error_injection_active ? " · " : ""}
                  </span>
                )}
                {faultStatus.error_injection_active && (
                  <span>
                    Active error injection: {(faultStatus.error_rate * 100).toFixed(0)}% HTTP{" "}
                    {faultStatus.error_http_status} on {faultStatus.error_target}
                  </span>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <input
                type="password"
                value={adminToken}
                onChange={(e) => setAdminToken(e.target.value)}
                placeholder="X-Admin-Token (memory only)"
                disabled={busy}
                className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-1.5 text-slate-100 font-mono w-60 disabled:opacity-50"
              />
              <button
                type="button"
                disabled={busy || !adminToken}
                onClick={() =>
                  runFaultAction(
                    () => api.simulateSlowdown(adminToken, 6.0, "primary"),
                    "Injected +6.0s primary slowdown."
                  )
                }
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amberpulse-600 hover:bg-amberpulse-500 disabled:opacity-40 text-white font-medium"
              >
                <Flame className="w-3.5 h-3.5" />
                Simulate Primary Slowdown (+6s)
              </button>
              <button
                type="button"
                disabled={busy || !adminToken}
                onClick={() =>
                  runFaultAction(
                    () => api.simulateErrors(adminToken, 1.0, 503, "primary"),
                    "Injected 100% HTTP 503 primary errors."
                  )
                }
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-red-600 hover:bg-red-500 disabled:opacity-40 text-white font-medium"
              >
                Simulate Primary Errors (503)
              </button>
              <button
                type="button"
                disabled={busy || !adminToken}
                onClick={() =>
                  runFaultAction(
                    () => api.resetFaults(adminToken, false),
                    "Cleared fault injection (cooldown & recovery probes can now restore primary)."
                  )
                }
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 disabled:opacity-40 text-white font-medium"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                Clear Faults
              </button>
            </div>
          </>
        )}
      </div>

      <div className="card-surface p-5 space-y-3">
        <h2 className="text-sm font-semibold text-slate-200">Model-Switching History</h2>
        {history.length === 0 ? (
          <div className="text-xs text-slate-500">No routing transitions recorded yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="py-2 pr-3">Timestamp</th>
                  <th className="py-2 pr-3">Transition</th>
                  <th className="py-2 pr-3">Models</th>
                  <th className="py-2 pr-3">Reason</th>
                  <th className="py-2">Origin</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {history.map((ev) => (
                  <tr key={ev.id}>
                    <td className="py-2 pr-3 font-mono text-slate-400">
                      {new Date(ev.timestamp).toLocaleString()}
                    </td>
                    <td className="py-2 pr-3 font-mono text-teal-300">
                      {ev.from_state} → {ev.to_state}
                    </td>
                    <td className="py-2 pr-3 font-mono text-slate-300">
                      {ev.from_model} → {ev.to_model}
                    </td>
                    <td className="py-2 pr-3 text-slate-300">{ev.reason}</td>
                    <td className="py-2">
                      {ev.simulated ? (
                        <SimulatedBadge />
                      ) : (
                        <span className="text-slate-400">Live</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function InfoTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="card-surface p-3.5">
      <div className="text-[11px] text-slate-400">{label}</div>
      <div className="text-xs font-mono text-slate-100 mt-1 break-words">{value}</div>
    </div>
  );
}
