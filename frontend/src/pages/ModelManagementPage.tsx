import { useEffect, useState, type FormEvent } from "react";
import { AlertCircle, CheckCircle2, Cpu, Save } from "lucide-react";
import { useAdminAuth } from "../context/AdminAuthContext";
import { ApiError, api } from "../services/api";
import type { ModelInventoryEntry, ModelsResponse } from "../types/api";
import { HealthBadge, RoutingStateBadge } from "../components/StatusBadges";

interface FeedbackState {
  type: "success" | "error";
  text: string;
}

export function ModelManagementPage({
  models,
  onRefresh,
}: {
  models: ModelsResponse | null;
  onRefresh: () => void | Promise<void>;
}) {
  const { adminToken, setAdminToken } = useAdminAuth();
  const [primaryId, setPrimaryId] = useState("");
  const [primaryPrefix, setPrimaryPrefix] = useState("");
  const [backupId, setBackupId] = useState("");
  const [backupPrefix, setBackupPrefix] = useState("");
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<FeedbackState | null>(null);

  const backendPrimaryBase = models?.primary.base_model_id ?? "";
  const backendPrimaryPrefix = models?.primary.prefix ?? "";
  const backendBackupBase = models?.backup.base_model_id ?? "";
  const backendBackupPrefix = models?.backup.prefix ?? "";

  useEffect(() => {
    if (!models || dirty) return;
    setPrimaryId(backendPrimaryBase);
    setPrimaryPrefix(backendPrimaryPrefix);
    setBackupId(backendBackupBase);
    setBackupPrefix(backendBackupPrefix);
  }, [
    models,
    dirty,
    backendPrimaryBase,
    backendPrimaryPrefix,
    backendBackupBase,
    backendBackupPrefix,
  ]);

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    const trimmedPrimary = primaryId.trim();
    const trimmedBackup = backupId.trim();
    if (!trimmedPrimary || !trimmedBackup) {
      setFeedback({
        type: "error",
        text: "Both Primary and Backup Base Model IDs are required.",
      });
      return;
    }

    setSaving(true);
    setFeedback(null);
    try {
      await api.updateSettings(
        {
          primary_model: { base_model_id: trimmedPrimary, prefix: primaryPrefix.trim() },
          backup_model: { base_model_id: trimmedBackup, prefix: backupPrefix.trim() },
        },
        adminToken
      );
      setDirty(false);
      await onRefresh();
      setFeedback({
        type: "success",
        text: "Model configuration updated and synced with router.",
      });
    } catch (err) {
      const msg =
        err instanceof ApiError && err.status === 401
          ? `Unauthorized (401): ${err.message}`
          : err instanceof Error
            ? err.message
            : "Failed to update models.";
      setFeedback({
        type: "error",
        text: msg,
      });
    } finally {
      setSaving(false);
    }
  }

  if (!models) return <div className="text-sm text-slate-400">Loading model inventory...</div>;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">Model Management</h1>
          <p className="text-xs text-slate-400">
            Live performance and safe non-secret configuration for Primary &amp; Backup NVIDIA models
          </p>
        </div>
        <RoutingStateBadge state={models.routing_state} />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        <ModelCard title="Primary Model" entry={models.primary} />
        <ModelCard title="Backup Model" entry={models.backup} />
      </div>

      <form onSubmit={handleSave} className="card-surface p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-200">
            Model Selection Controls (Secrets Never Exposed)
          </h2>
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
              {feedback.text}
            </span>
          )}
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
          <label className="space-y-1">
            <span className="text-slate-400">Primary Base Model ID</span>
            <input
              value={primaryId}
              onChange={(e) => {
                setDirty(true);
                setPrimaryId(e.target.value);
              }}
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Primary Prefix (optional)</span>
            <input
              value={primaryPrefix}
              onChange={(e) => {
                setDirty(true);
                setPrimaryPrefix(e.target.value);
              }}
              placeholder="(none)"
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Backup Base Model ID</span>
            <input
              value={backupId}
              onChange={(e) => {
                setDirty(true);
                setBackupId(e.target.value);
              }}
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Backup Prefix (optional)</span>
            <input
              value={backupPrefix}
              onChange={(e) => {
                setDirty(true);
                setBackupPrefix(e.target.value);
              }}
              placeholder="(none)"
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
        </div>
        <div className="flex flex-wrap items-end gap-3 text-xs">
          <label className="space-y-1 flex-1 min-w-[240px] max-w-sm">
            <span className="text-slate-400">
              Admin Token (required to apply — memory only)
            </span>
            <input
              type="password"
              aria-label="Admin token"
              value={adminToken}
              onChange={(e) => setAdminToken(e.target.value)}
              placeholder="X-Admin-Token (memory only)"
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-teal-600 hover:bg-teal-500 disabled:opacity-50 text-xs font-medium text-white"
          >
            <Save className="w-3.5 h-3.5" />
            {saving ? "Saving..." : "Apply Model Selection"}
          </button>
        </div>
      </form>
    </div>
  );
}

function ModelCard({ title, entry }: { title: string; entry: ModelInventoryEntry }) {
  const m = entry.metrics;
  const totalTokens = m.input_tokens + m.output_tokens;
  const costText =
    m.estimated_cost_usd !== null ? `$${m.estimated_cost_usd.toFixed(6)}` : "Pricing unavailable";

  return (
    <div className="card-surface p-5 space-y-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <Cpu className="w-4 h-4 text-teal-400" />
            <span className="text-xs uppercase tracking-wider text-slate-400 font-semibold">
              {title}
            </span>
            {entry.is_active && (
              <span className="px-2 py-0.5 rounded bg-teal-500/20 text-teal-300 text-[10px] font-semibold">
                ACTIVE
              </span>
            )}
          </div>
          <div className="text-sm font-mono font-semibold text-slate-100 mt-1">
            {entry.effective_model_id}
          </div>
          <div className="text-[11px] text-slate-500 font-mono">
            Base: {entry.base_model_id} · Endpoint: {entry.base_url}
          </div>
          <div className="text-[11px] text-slate-400 mt-1">
            Router health: {entry.health.reason} ({entry.health.sample_count} samples)
          </div>
        </div>
        <HealthBadge healthy={entry.health.healthy} />
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 text-xs">
        <MetricBox label="Avg Latency" value={`${m.avg_latency_ms.toFixed(0)} ms`} />
        <MetricBox label="p95 Latency" value={`${m.p95_latency_ms.toFixed(0)} ms`} />
        <MetricBox label="Error Rate" value={`${(m.error_rate * 100).toFixed(1)}%`} />
        <MetricBox label="Requests" value={String(m.requests)} />
        <MetricBox label="Total Tokens" value={totalTokens.toLocaleString()} />
        <MetricBox label="Estimated Cost" value={costText} />
      </div>
    </div>
  );
}

function MetricBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-navy-950/80 border border-slate-800 rounded-lg p-2.5">
      <div className="text-[11px] text-slate-500">{label}</div>
      <div className="text-sm font-mono text-slate-200 mt-0.5">{value}</div>
    </div>
  );
}
