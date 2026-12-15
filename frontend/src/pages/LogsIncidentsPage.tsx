import { useCallback, useEffect, useState } from "react";
import { ExternalLink, RefreshCw, RotateCcw } from "lucide-react";
import { GRAFANA_URL, api, buildTempoTraceUrl } from "../services/api";
import type { IncidentRecord } from "../types/api";
import { SimulatedBadge } from "../components/StatusBadges";

export function LogsIncidentsPage() {
  const [incidents, setIncidents] = useState<IncidentRecord[]>([]);
  const [eventFilter, setEventFilter] = useState("");
  const [severityFilter, setSeverityFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getIncidents({
        event_type: eventFilter || undefined,
        severity: severityFilter || undefined,
      });
      setIncidents(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load incidents.");
    } finally {
      setLoading(false);
    }
  }, [eventFilter, severityFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  const hasFilters = Boolean(eventFilter || severityFilter);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">Logs &amp; Incidents</h1>
          <p className="text-xs text-slate-400">
            API errors, timeouts, model switches, recovery events, config changes, and simulated
            faults
          </p>
        </div>
        <div className="flex items-center gap-2">
          <a
            href={`${GRAFANA_URL}/explore`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-teal-300 border border-slate-700"
          >
            Query Loki Logs
            <ExternalLink className="w-3.5 h-3.5" />
          </a>
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-xs text-slate-200 border border-slate-700"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      <div className="card-surface p-4 flex flex-wrap items-center gap-3 text-xs">
        <select
          aria-label="Filter by event type"
          value={eventFilter}
          onChange={(e) => setEventFilter(e.target.value)}
          className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-slate-100"
        >
          <option value="">All Event Types</option>
          <option value="model_api_error">Model API Errors</option>
          <option value="model_switch">Model Switches</option>
          <option value="recovery_event">Recovery Events</option>
          <option value="backup_unhealthy">Backup Unhealthy</option>
          <option value="settings_updated">Settings Updated</option>
          <option value="simulated_fault">Simulated Faults</option>
          <option value="simulated_fault_configured">Simulated Fault Config</option>
          <option value="simulated_fault_reset">Simulated Fault Reset</option>
        </select>

        <select
          aria-label="Filter by severity"
          value={severityFilter}
          onChange={(e) => setSeverityFilter(e.target.value)}
          className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-slate-100"
        >
          <option value="">All Severities</option>
          <option value="critical">Critical</option>
          <option value="error">Error</option>
          <option value="warning">Warning</option>
          <option value="info">Info</option>
        </select>

        {hasFilters && (
          <button
            type="button"
            onClick={() => {
              setEventFilter("");
              setSeverityFilter("");
            }}
            className="inline-flex items-center gap-1 px-2.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700"
          >
            <RotateCcw className="w-3 h-3" />
            Reset Filters
          </button>
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="card-surface p-4 border-red-500/40 bg-red-950/30 text-red-300 text-xs flex items-center justify-between gap-2"
        >
          <span>Failed to load incidents: {error}</span>
          <button
            type="button"
            onClick={() => void load()}
            className="px-2.5 py-1 rounded bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40"
          >
            Retry
          </button>
        </div>
      )}

      {loading && incidents.length === 0 ? (
        <div className="card-surface p-8 text-center text-xs text-slate-400">
          Loading incident log stream...
        </div>
      ) : (
        <div className="space-y-3">
          {incidents.map((inc) => {
            const tempoUrl = buildTempoTraceUrl(inc.trace_id);
            return (
              <div key={inc.id} className="card-surface p-4 text-xs space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span
                      className={`px-2 py-0.5 rounded font-semibold uppercase ${
                        inc.severity === "critical" || inc.severity === "error"
                          ? "bg-red-500/15 text-red-300"
                          : inc.severity === "warning"
                            ? "bg-amberpulse-500/15 text-amberpulse-300"
                            : "bg-teal-500/15 text-teal-300"
                      }`}
                    >
                      {inc.severity}
                    </span>
                    <span className="font-mono text-slate-300">{inc.event_type}</span>
                    {inc.model && <span className="font-mono text-slate-400">· {inc.model}</span>}
                    {inc.simulated && <SimulatedBadge />}
                  </div>
                  <span className="text-slate-500 font-mono">
                    {new Date(inc.timestamp).toLocaleString()}
                  </span>
                </div>
                <div className="text-slate-200 text-sm">{inc.message}</div>
                {(inc.request_id || inc.trace_id) && (
                  <div className="text-[11px] font-mono text-slate-500 flex flex-wrap items-center gap-x-4 gap-y-1">
                    {inc.request_id && <span>req={inc.request_id}</span>}
                    {inc.trace_id &&
                      (tempoUrl ? (
                        <a
                          href={tempoUrl}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-teal-400 hover:text-teal-300"
                        >
                          trace={inc.trace_id}
                          <ExternalLink className="w-3 h-3" />
                        </a>
                      ) : (
                        <span>trace={inc.trace_id}</span>
                      ))}
                  </div>
                )}
              </div>
            );
          })}
          {!loading && incidents.length === 0 && !error && (
            <div className="card-surface p-8 text-center text-xs text-slate-500">
              {hasFilters
                ? "No incidents match the selected filters."
                : "No incidents recorded yet."}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
