import type { RoutingState } from "../types/api";

export function HealthBadge({ healthy }: { healthy: boolean }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium border ${
        healthy
          ? "bg-teal-500/10 text-teal-400 border-teal-500/30"
          : "bg-red-500/10 text-red-400 border-red-500/30"
      }`}
    >
      <span className={`w-1.5 h-1.5 rounded-full ${healthy ? "bg-teal-400" : "bg-red-400"}`} />
      {healthy ? "Healthy" : "Unhealthy"}
    </span>
  );
}

export function RoutingStateBadge({ state }: { state: RoutingState | string }) {
  const styles: Record<string, string> = {
    PRIMARY_ACTIVE: "bg-teal-500/15 text-teal-300 border-teal-500/30",
    FALLBACK_ACTIVE: "bg-amberpulse-500/15 text-amberpulse-400 border-amberpulse-500/40",
    RECOVERY_CHECK: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    PRIMARY_RESTORED: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  };
  return (
    <span
      className={`inline-flex items-center px-2.5 py-0.5 rounded-md text-xs font-mono font-semibold border ${
        styles[state] ?? "bg-slate-800 text-slate-300 border-slate-700"
      }`}
    >
      {state}
    </span>
  );
}

export function SimulatedBadge() {
  return (
    <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-semibold uppercase tracking-wide bg-amberpulse-500/15 text-amberpulse-400 border border-amberpulse-500/30">
      Simulated Fault
    </span>
  );
}
