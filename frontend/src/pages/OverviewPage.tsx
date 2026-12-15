import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Activity, AlertTriangle, CheckCircle2, Clock, Coins, Cpu, Zap } from "lucide-react";
import type { MetricsResponse, TimeseriesPoint } from "../types/api";
import { HealthBadge, RoutingStateBadge } from "../components/StatusBadges";

interface OverviewPageProps {
  metrics: MetricsResponse | null;
  loading: boolean;
  error: string | null;
}

interface BucketedMetricPoint {
  bucketStartMs: number;
  time: string;
  requests: number;
  errors: number;
  error_rate_pct: number;
  avg_latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number | null;
}

const COLORS = ["#14b8a6", "#f97316", "#38bdf8", "#a855f7"];

function chooseBucketSizeMs(points: TimeseriesPoint[]): number {
  if (points.length <= 1) return 10_000;
  const timestamps = points
    .map((pt) => Date.parse(pt.timestamp))
    .filter((ms) => !Number.isNaN(ms));
  if (timestamps.length <= 1) return 10_000;
  const spanMs = Math.max(...timestamps) - Math.min(...timestamps);
  if (spanMs <= 2 * 60_000) return 10_000;
  if (spanMs <= 60 * 60_000) return 60_000;
  if (spanMs <= 6 * 60 * 60_000) return 15 * 60_000;
  return 60 * 60_000;
}

export function buildTimeBuckets(timeseries: TimeseriesPoint[]): BucketedMetricPoint[] {
  if (timeseries.length === 0) return [];
  const bucketMs = chooseBucketSizeMs(timeseries);
  const buckets = new Map<
    number,
    {
      requests: number;
      errors: number;
      latencySum: number;
      inputTokens: number;
      outputTokens: number;
      costSum: number;
      hasCost: boolean;
    }
  >();

  for (const pt of timeseries) {
    const parsed = Date.parse(pt.timestamp);
    if (Number.isNaN(parsed)) continue;
    const start = Math.floor(parsed / bucketMs) * bucketMs;
    const existing = buckets.get(start) ?? {
      requests: 0,
      errors: 0,
      latencySum: 0,
      inputTokens: 0,
      outputTokens: 0,
      costSum: 0,
      hasCost: false,
    };
    existing.requests += 1;
    existing.errors += pt.is_error ? 1 : 0;
    existing.latencySum += pt.duration_ms;
    existing.inputTokens += pt.input_tokens;
    existing.outputTokens += pt.output_tokens;
    if (pt.estimated_cost_usd !== null && pt.estimated_cost_usd !== undefined) {
      existing.costSum += pt.estimated_cost_usd;
      existing.hasCost = true;
    }
    buckets.set(start, existing);
  }

  return Array.from(buckets.entries())
    .sort(([a], [b]) => a - b)
    .map(([start, agg]) => ({
      bucketStartMs: start,
      time: new Date(start).toLocaleTimeString([], {
        hour12: false,
        hour: "2-digit",
        minute: "2-digit",
        ...(bucketMs < 60_000 ? { second: "2-digit" } : {}),
      }),
      requests: agg.requests,
      errors: agg.errors,
      error_rate_pct: Number(((agg.errors / agg.requests) * 100).toFixed(1)),
      avg_latency_ms: Number((agg.latencySum / agg.requests).toFixed(1)),
      input_tokens: agg.inputTokens,
      output_tokens: agg.outputTokens,
      cost_usd: agg.hasCost ? Number(agg.costSum.toFixed(6)) : null,
    }));
}

export function OverviewPage({ metrics, loading, error }: OverviewPageProps) {
  if (loading && !metrics) {
    return <div className="text-slate-400 text-sm">Loading live telemetry...</div>;
  }
  if (error && !metrics) {
    return (
      <div className="card-surface p-4 border-red-500/40 text-red-300 text-sm" role="alert">
        Failed to load metrics: {error}
      </div>
    );
  }
  if (!metrics) return null;

  const { summary, routing, timeseries } = metrics;
  const sortedPoints = [...timeseries].sort(
    (a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp)
  );
  const requestSeries = sortedPoints.map((pt, idx) => ({
    index: idx + 1,
    time: new Date(pt.timestamp).toLocaleTimeString([], { hour12: false }),
    latency_ms: Number(pt.duration_ms.toFixed(1)),
  }));

  const bucketedSeries = buildTimeBuckets(sortedPoints);
  const costPoints = bucketedSeries.filter((pt) => pt.cost_usd !== null);
  const hasCostData = costPoints.length > 0 && summary.estimated_total_cost_usd !== null;

  const modelDistribution = Object.values(summary.models).map((m) => ({
    name: m.model,
    requests: m.requests,
    error_rate_pct: Number((m.error_rate * 100).toFixed(1)),
    estimated_cost_usd: m.estimated_cost_usd,
  }));

  const costDisplay =
    summary.estimated_total_cost_usd !== null
      ? `$${summary.estimated_total_cost_usd.toFixed(6)}`
      : "Pricing unavailable";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">Overview Dashboard</h1>
          <p className="text-xs text-slate-400">
            Real-time measured telemetry from Flask Doctor API &amp; ModelRouter
          </p>
        </div>
        <RoutingStateBadge state={routing.state} />
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <KpiCard
          title="Total LLM Requests"
          value={String(summary.total_requests)}
          sub={`Success: ${summary.successful_requests} · Failed: ${summary.failed_requests}`}
          icon={<Activity className="w-4 h-4 text-teal-400" />}
        />
        <KpiCard
          title="Avg / p95 Latency"
          value={`${summary.avg_latency_ms.toFixed(0)} ms`}
          sub={`p95: ${summary.p95_latency_ms.toFixed(0)} ms`}
          icon={<Clock className="w-4 h-4 text-amberpulse-400" />}
        />
        <KpiCard
          title="Token Consumption"
          value={summary.total_tokens.toLocaleString()}
          sub={`In: ${summary.total_input_tokens.toLocaleString()} · Out: ${summary.total_output_tokens.toLocaleString()}`}
          icon={<Zap className="w-4 h-4 text-sky-400" />}
        />
        <KpiCard
          title="Estimated Total Cost"
          value={costDisplay}
          sub={
            summary.estimated_total_cost_usd !== null
              ? "Estimated from configured rates (USD)"
              : "Configure rates in Settings to estimate"
          }
          icon={<Coins className="w-4 h-4 text-amberpulse-400" />}
        />
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="card-surface p-4 flex items-center justify-between">
          <div>
            <div className="text-xs text-slate-400">Current Active Model</div>
            <div className="text-sm font-mono font-semibold text-teal-300 mt-1">
              {routing.active_model}
            </div>
            <div className="text-xs text-slate-500 mt-0.5 capitalize">{routing.active_role} slot</div>
          </div>
          <Cpu className="w-6 h-6 text-teal-400" />
        </div>
        <div className="card-surface p-4 flex items-center justify-between">
          <div>
            <div className="text-xs text-slate-400">Primary Model Health</div>
            <div className="text-xs font-mono text-slate-200 mt-1">{routing.primary.model}</div>
          </div>
          <HealthBadge healthy={routing.primary.healthy} />
        </div>
        <div className="card-surface p-4 flex items-center justify-between">
          <div>
            <div className="text-xs text-slate-400">Backup Model Health</div>
            <div className="text-xs font-mono text-slate-200 mt-1">{routing.backup.model}</div>
          </div>
          <HealthBadge healthy={routing.backup.healthy} />
        </div>
      </div>

      {sortedPoints.length === 0 ? (
        <div className="card-surface p-8 text-center text-slate-400 text-sm">
          <CheckCircle2 className="w-6 h-6 text-teal-400 mx-auto mb-2" />
          No requests recorded yet. Send a prompt in <strong>AI Chat Playground</strong> to observe
          live telemetry charts.
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
          <ChartCard title="Latency Over Time (ms)">
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={requestSeries}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="time" stroke="#64748b" fontSize={11} />
                <YAxis stroke="#64748b" fontSize={11} />
                <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }} />
                <Line
                  type="monotone"
                  dataKey="latency_ms"
                  name="Duration (ms)"
                  stroke="#f97316"
                  strokeWidth={2}
                  dot={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Token Consumption Over Time">
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={bucketedSeries}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="time" stroke="#64748b" fontSize={11} />
                <YAxis stroke="#64748b" fontSize={11} />
                <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }} />
                <Legend />
                <Bar dataKey="input_tokens" name="Input Tokens" stackId="a" fill="#14b8a6" />
                <Bar dataKey="output_tokens" name="Output Tokens" stackId="a" fill="#38bdf8" />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Request Volume & Error Rate (Time-Bucketed)">
            <ResponsiveContainer width="100%" height={240}>
              <ComposedChart data={bucketedSeries}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="time" stroke="#64748b" fontSize={11} />
                <YAxis yAxisId="left" stroke="#64748b" fontSize={11} allowDecimals={false} />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  stroke="#ef4444"
                  fontSize={11}
                  domain={[0, 100]}
                  unit="%"
                />
                <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }} />
                <Legend />
                <Bar yAxisId="left" dataKey="requests" name="Requests" fill="#14b8a6" />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="error_rate_pct"
                  name="Error Rate (%)"
                  stroke="#ef4444"
                  strokeWidth={2}
                  dot={{ r: 2 }}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Cost Over Time (USD)">
            {!hasCostData ? (
              <div className="h-[240px] flex flex-col items-center justify-center text-center px-4">
                <Coins className="w-6 h-6 text-amberpulse-400 mb-2" />
                <div className="text-sm font-medium text-slate-200">Pricing unavailable</div>
                <p className="text-xs text-slate-400 mt-1 max-w-sm">
                  Per-1M-token reference rates are not configured for the active model(s). Configure
                  pricing in <strong>Settings</strong> to plot estimated inference cost.
                </p>
              </div>
            ) : (
              <ResponsiveContainer width="100%" height={240}>
                <AreaChart data={costPoints}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="time" stroke="#64748b" fontSize={11} />
                  <YAxis
                    stroke="#64748b"
                    fontSize={11}
                    tickFormatter={(v) => `$${Number(v).toFixed(4)}`}
                  />
                  <Tooltip
                    contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                    formatter={(val: number) => [`$${val.toFixed(6)}`, "Estimated Cost"]}
                  />
                  <Area
                    type="monotone"
                    dataKey="cost_usd"
                    name="Estimated Cost (USD)"
                    stroke="#f97316"
                    fill="#f97316"
                    fillOpacity={0.2}
                    strokeWidth={2}
                  />
                </AreaChart>
              </ResponsiveContainer>
            )}
          </ChartCard>

          <ChartCard title="Model Distribution & Error Summary" className="xl:col-span-2">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 items-center min-h-[240px]">
              <ResponsiveContainer width="100%" height={240}>
                <PieChart>
                  <Pie
                    data={modelDistribution}
                    dataKey="requests"
                    nameKey="name"
                    cx="50%"
                    cy="50%"
                    outerRadius={75}
                    label
                  >
                    {modelDistribution.map((_, idx) => (
                      <Cell key={idx} fill={COLORS[idx % COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }} />
                </PieChart>
              </ResponsiveContainer>
              <div className="space-y-2 text-xs">
                <div className="text-slate-400 font-semibold uppercase tracking-wide">
                  Per-Model Breakdown
                </div>
                {modelDistribution.map((entry, idx) => (
                  <div key={entry.name} className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2 font-mono text-slate-200 truncate">
                      <span
                        className="w-2.5 h-2.5 rounded-full shrink-0"
                        style={{ backgroundColor: COLORS[idx % COLORS.length] }}
                      />
                      {entry.name}
                    </span>
                    <span className="text-slate-400 font-mono">
                      {entry.requests} reqs · {entry.error_rate_pct}% err ·{" "}
                      {entry.estimated_cost_usd !== null
                        ? `$${entry.estimated_cost_usd.toFixed(6)}`
                        : "Pricing unavailable"}
                    </span>
                  </div>
                ))}
                <div className="pt-2 border-t border-slate-800 text-slate-400 flex items-center gap-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 text-amberpulse-400 shrink-0" />
                  <span>Overall Error Rate: {(summary.error_rate * 100).toFixed(1)}%</span>
                </div>
              </div>
            </div>
          </ChartCard>
        </div>
      )}
    </div>
  );
}

function KpiCard({
  title,
  value,
  sub,
  icon,
}: {
  title: string;
  value: string;
  sub: string;
  icon: React.ReactNode;
}) {
  return (
    <div className="card-surface p-4">
      <div className="flex items-center justify-between text-xs text-slate-400">
        <span>{title}</span>
        {icon}
      </div>
      <div className="text-2xl font-bold text-slate-100 mt-2 font-mono">{value}</div>
      <div className="text-xs text-slate-500 mt-1">{sub}</div>
    </div>
  );
}

function ChartCard({
  title,
  children,
  className = "",
}: {
  title: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={`card-surface p-4 ${className}`}>
      <div className="text-sm font-medium text-slate-200 mb-3">{title}</div>
      {children}
    </div>
  );
}
