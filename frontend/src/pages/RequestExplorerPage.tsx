import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronUp, ExternalLink, RefreshCw, RotateCcw } from "lucide-react";
import { api, buildTempoTraceUrl } from "../services/api";
import type { ModelsResponse, RequestRecord, RequestsPageResponse } from "../types/api";
import { SimulatedBadge } from "../components/StatusBadges";

export function RequestExplorerPage({ models }: { models: ModelsResponse | null }) {
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(15);
  const [modelFilter, setModelFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [timeRange, setTimeRange] = useState("all");
  const [data, setData] = useState<RequestsPageResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const load = useCallback(
    async (p = page) => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.getRequests({
          page: p,
          page_size: pageSize,
          model: modelFilter || undefined,
          status: statusFilter || undefined,
          time_range: timeRange,
        });
        setData(res);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load request history.");
      } finally {
        setLoading(false);
      }
    },
    [page, pageSize, modelFilter, statusFilter, timeRange]
  );

  useEffect(() => {
    void load(page);
  }, [load, page]);

  const hasFilters = Boolean(modelFilter || statusFilter || timeRange !== "all");
  const knownModels = Array.from(
    new Set(
      [
        models?.primary.effective_model_id,
        models?.backup.effective_model_id,
        ...(data?.items.map((item) => item.model) ?? []),
      ].filter((m): m is string => Boolean(m))
    )
  );

  function resetFilters() {
    setPage(1);
    setModelFilter("");
    setStatusFilter("");
    setTimeRange("all");
  }

  const selectedRecord: RequestRecord | null =
    data?.items.find((item) => item.request_id === selectedId) ?? null;

  const startIdx = data && data.total > 0 ? (data.page - 1) * data.page_size + 1 : 0;
  const endIdx = data ? Math.min(data.page * data.page_size, data.total) : 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">Request Explorer</h1>
          <p className="text-xs text-slate-400">
            Paginated request telemetry with full request metadata and Tempo distributed trace links
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load(page)}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-xs text-slate-200 border border-slate-700"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      <div className="card-surface p-4 flex flex-wrap items-center gap-3 text-xs">
        <select
          aria-label="Filter by model"
          value={modelFilter}
          onChange={(e) => {
            setPage(1);
            setModelFilter(e.target.value);
          }}
          className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-slate-100"
        >
          <option value="">All Models</option>
          {knownModels.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by status"
          value={statusFilter}
          onChange={(e) => {
            setPage(1);
            setStatusFilter(e.target.value);
          }}
          className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-slate-100"
        >
          <option value="">All Statuses</option>
          <option value="success">Success</option>
          <option value="error">Error</option>
        </select>

        <select
          aria-label="Filter by time range"
          value={timeRange}
          onChange={(e) => {
            setPage(1);
            setTimeRange(e.target.value);
          }}
          className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-slate-100"
        >
          <option value="all">All Time</option>
          <option value="15m">Last 15 minutes</option>
          <option value="1h">Last 1 hour</option>
          <option value="6h">Last 6 hours</option>
          <option value="24h">Last 24 hours</option>
        </select>

        <select
          aria-label="Rows per page"
          value={String(pageSize)}
          onChange={(e) => {
            setPage(1);
            setPageSize(Number(e.target.value));
          }}
          className="bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 text-slate-100"
        >
          <option value="10">10 / page</option>
          <option value="15">15 / page</option>
          <option value="25">25 / page</option>
          <option value="50">50 / page</option>
        </select>

        {hasFilters && (
          <button
            type="button"
            onClick={resetFilters}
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
          <span>Failed to load requests: {error}</span>
          <button
            type="button"
            onClick={() => void load(page)}
            className="px-2.5 py-1 rounded bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40"
          >
            Retry
          </button>
        </div>
      )}

      <div className="card-surface p-4 overflow-x-auto">
        {loading && !data ? (
          <div className="py-8 text-center text-xs text-slate-400">
            Loading request telemetry...
          </div>
        ) : (
          <table className="w-full text-left text-xs">
            <thead className="text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">Request ID</th>
                <th className="py-2 pr-3">Timestamp</th>
                <th className="py-2 pr-3">Model</th>
                <th className="py-2 pr-3">Duration</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">In / Out Tokens</th>
                <th className="py-2 pr-3">Estimated Cost</th>
                <th className="py-2 pr-3">Trace (Tempo)</th>
                <th className="py-2">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {data?.items.map((row) => {
                const traceHref = row.tempo_trace_url || buildTempoTraceUrl(row.trace_id);
                const isSelected = selectedId === row.request_id;
                return (
                  <tr key={row.request_id} className={isSelected ? "bg-slate-800/40" : undefined}>
                    <td className="py-2.5 pr-3 font-mono text-slate-300" title={row.request_id}>
                      {row.request_id}
                    </td>
                    <td className="py-2.5 pr-3 text-slate-400">
                      {new Date(row.timestamp).toLocaleString()}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-slate-200">{row.model}</td>
                    <td className="py-2.5 pr-3 font-mono text-slate-200">
                      {row.duration_ms.toFixed(0)} ms
                    </td>
                    <td className="py-2.5 pr-3">
                      <div className="flex items-center gap-1.5">
                        <span
                          className={`px-2 py-0.5 rounded text-[11px] font-semibold ${
                            row.status === "success"
                              ? "bg-teal-500/15 text-teal-300"
                              : "bg-red-500/15 text-red-300"
                          }`}
                        >
                          {row.status} ({row.http_status})
                        </span>
                        {row.simulated && <SimulatedBadge />}
                      </div>
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-slate-300">
                      {row.input_tokens} / {row.output_tokens}
                      {row.tokens_estimated ? " (est)" : ""}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-slate-300">{row.cost_display}</td>
                    <td className="py-2.5 pr-3">
                      {traceHref ? (
                        <a
                          href={traceHref}
                          target="_blank"
                          rel="noreferrer"
                          title={row.trace_id}
                          className="inline-flex items-center gap-1 font-mono text-teal-400 hover:text-teal-300"
                        >
                          {row.trace_id}
                          <ExternalLink className="w-3 h-3 shrink-0" />
                        </a>
                      ) : (
                        <span className="font-mono text-slate-500">N/A</span>
                      )}
                    </td>
                    <td className="py-2.5">
                      <button
                        type="button"
                        onClick={() =>
                          setSelectedId((prev) =>
                            prev === row.request_id ? null : row.request_id
                          )
                        }
                        aria-label={`Inspect request ${row.request_id}`}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700"
                      >
                        {isSelected ? (
                          <>
                            Hide <ChevronUp className="w-3 h-3" />
                          </>
                        ) : (
                          <>
                            Inspect <ChevronDown className="w-3 h-3" />
                          </>
                        )}
                      </button>
                    </td>
                  </tr>
                );
              })}
              {data && data.items.length === 0 && !loading && (
                <tr>
                  <td colSpan={9} className="py-8 text-center text-slate-500">
                    {hasFilters
                      ? "No requests match the selected filters."
                      : "No requests have been recorded yet."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        )}

        {selectedRecord && (
          <div
            data-testid="request-detail-panel"
            className="mt-4 p-4 rounded-lg bg-navy-950 border border-slate-800 text-xs space-y-2"
          >
            <div className="flex items-center justify-between">
              <span className="font-semibold text-slate-200">Request Details</span>
              <button
                type="button"
                onClick={() => setSelectedId(null)}
                className="text-slate-400 hover:text-slate-200"
              >
                Close
              </button>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 font-mono">
              <div>
                <span className="text-slate-500">Request ID: </span>
                <span className="text-slate-200 break-all">{selectedRecord.request_id}</span>
              </div>
              <div>
                <span className="text-slate-500">Trace ID: </span>
                <span className="text-slate-200 break-all">{selectedRecord.trace_id}</span>
              </div>
              <div>
                <span className="text-slate-500">Role / State: </span>
                <span className="text-slate-200">
                  {selectedRecord.role} · {selectedRecord.routing_state}
                </span>
              </div>
              <div>
                <span className="text-slate-500">HTTP / Error Type: </span>
                <span className="text-slate-200">
                  {selectedRecord.http_status}
                  {selectedRecord.error_type ? ` (${selectedRecord.error_type})` : ""}
                </span>
              </div>
              <div>
                <span className="text-slate-500">Latency / TTFT: </span>
                <span className="text-slate-200">
                  {selectedRecord.duration_ms.toFixed(1)} ms
                  {selectedRecord.ttft_ms !== null
                    ? ` / ${selectedRecord.ttft_ms.toFixed(1)} ms`
                    : ""}
                </span>
              </div>
              <div>
                <span className="text-slate-500">Total Tokens: </span>
                <span className="text-slate-200">
                  {selectedRecord.total_tokens} (in={selectedRecord.input_tokens}, out=
                  {selectedRecord.output_tokens}
                  {selectedRecord.tokens_estimated ? ", estimated" : ""})
                </span>
              </div>
            </div>
          </div>
        )}

        {data && data.total > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-4 mt-2 border-t border-slate-800 text-xs text-slate-400">
            <span>
              Showing {startIdx}–{endIdx} of {data.total} · Page {data.page} of{" "}
              {data.total_pages}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={page <= 1 || loading}
                onClick={() => setPage((p) => p - 1)}
                className="px-3 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={page >= data.total_pages || loading}
                onClick={() => setPage((p) => p + 1)}
                className="px-3 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
