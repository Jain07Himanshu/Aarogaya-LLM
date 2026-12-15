import { useCallback, useEffect, useState, type FormEvent } from "react";
import { AlertCircle, CheckCircle2, Lock, Save } from "lucide-react";
import { useAdminAuth } from "../context/AdminAuthContext";
import { ApiError, api } from "../services/api";
import type { SettingsResponse } from "../types/api";

interface FeedbackState {
  type: "success" | "error";
  message: string;
}

export function SettingsPage({ onSaved }: { onSaved: () => void | Promise<void> }) {
  const { adminToken, setAdminToken } = useAdminAuth();
  const [settings, setSettings] = useState<SettingsResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const [latencyThreshold, setLatencyThreshold] = useState("5");
  const [errorRateThreshold, setErrorRateThreshold] = useState("0.2");
  const [cooldownSeconds, setCooldownSeconds] = useState("60");
  const [recoveryCount, setRecoveryCount] = useState("3");
  const [primaryInputPrice, setPrimaryInputPrice] = useState("");
  const [primaryOutputPrice, setPrimaryOutputPrice] = useState("");
  const [backupInputPrice, setBackupInputPrice] = useState("");
  const [backupOutputPrice, setBackupOutputPrice] = useState("");
  const [feedback, setFeedback] = useState<FeedbackState | null>(null);

  const applySettingsResponse = useCallback((s: SettingsResponse) => {
    setSettings(s);
    setLatencyThreshold(String(s.router.latency_threshold_seconds));
    setErrorRateThreshold(String(s.router.error_rate_threshold));
    setCooldownSeconds(String(s.router.cooldown_seconds));
    setRecoveryCount(String(s.router.recovery_success_count));

    const pPrice = s.pricing.models[s.primary_model.effective_model_id];
    const bPrice = s.pricing.models[s.backup_model.effective_model_id];
    setPrimaryInputPrice(
      pPrice?.input_price_per_1m_usd != null ? String(pPrice.input_price_per_1m_usd) : ""
    );
    setPrimaryOutputPrice(
      pPrice?.output_price_per_1m_usd != null ? String(pPrice.output_price_per_1m_usd) : ""
    );
    setBackupInputPrice(
      bPrice?.input_price_per_1m_usd != null ? String(bPrice.input_price_per_1m_usd) : ""
    );
    setBackupOutputPrice(
      bPrice?.output_price_per_1m_usd != null ? String(bPrice.output_price_per_1m_usd) : ""
    );
  }, []);

  const loadSettings = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const s = await api.getSettings();
      applySettingsResponse(s);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Failed to load settings.");
    } finally {
      setLoading(false);
    }
  }, [applySettingsResponse]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  function validateInputs(): string | null {
    const latency = Number(latencyThreshold);
    if (!Number.isFinite(latency) || latency <= 0) {
      return "Latency threshold must be greater than 0 seconds.";
    }
    const errRate = Number(errorRateThreshold);
    if (!Number.isFinite(errRate) || errRate <= 0 || errRate > 1) {
      return "Error-rate threshold must be greater than 0.0 and at most 1.0.";
    }
    const cooldown = Number(cooldownSeconds);
    if (!Number.isFinite(cooldown) || cooldown < 1) {
      return "Cooldown period must be at least 1 second.";
    }
    const recovery = Number(recoveryCount);
    if (!Number.isInteger(recovery) || recovery < 1) {
      return "Recovery success count must be a whole integer of at least 1.";
    }
    const priceEntries: Array<[string, string]> = [
      ["Primary input price", primaryInputPrice],
      ["Primary output price", primaryOutputPrice],
      ["Backup input price", backupInputPrice],
      ["Backup output price", backupOutputPrice],
    ];
    for (const [label, raw] of priceEntries) {
      const trimmed = raw.trim();
      if (!trimmed) continue;
      const parsed = Number(trimmed);
      if (!Number.isFinite(parsed) || parsed < 0) {
        return `${label} must be a non-negative number.`;
      }
    }
    return null;
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!settings || saving) return;

    const validationError = validateInputs();
    if (validationError) {
      setFeedback({ type: "error", message: validationError });
      return;
    }

    setSaving(true);
    setFeedback(null);
    try {
      const updated = await api.updateSettings(
        {
          router: {
            latency_threshold_seconds: Number(latencyThreshold),
            error_rate_threshold: Number(errorRateThreshold),
            cooldown_seconds: Number(cooldownSeconds),
            recovery_success_count: Number(recoveryCount),
          },
          pricing: [
            {
              model_id: settings.primary_model.effective_model_id,
              input_price_per_1m_usd: primaryInputPrice.trim() ? Number(primaryInputPrice) : null,
              output_price_per_1m_usd: primaryOutputPrice.trim() ? Number(primaryOutputPrice) : null,
            },
            {
              model_id: settings.backup_model.effective_model_id,
              input_price_per_1m_usd: backupInputPrice.trim() ? Number(backupInputPrice) : null,
              output_price_per_1m_usd: backupOutputPrice.trim() ? Number(backupOutputPrice) : null,
            },
          ],
        },
        adminToken
      );
      applySettingsResponse(updated);
      setFeedback({ type: "success", message: "Settings validated and saved on backend." });
      await onSaved();
    } catch (err) {
      const msg =
        err instanceof ApiError && err.status === 401
          ? `Unauthorized (401): ${err.message}`
          : err instanceof Error
            ? err.message
            : "Failed to save settings.";
      setFeedback({
        type: "error",
        message: msg,
      });
    } finally {
      setSaving(false);
    }
  }

  if (loading && !settings) {
    return <div className="text-sm text-slate-400">Loading settings...</div>;
  }

  if (loadError && !settings) {
    return (
      <div
        role="alert"
        className="card-surface p-4 border-red-500/40 bg-red-950/30 text-red-300 text-xs flex items-center justify-between gap-2"
      >
        <span>Failed to load settings: {loadError}</span>
        <button
          type="button"
          onClick={() => void loadSettings()}
          className="px-2.5 py-1 rounded bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40"
        >
          Retry
        </button>
      </div>
    );
  }

  if (!settings) return null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-100">Settings</h1>
        <p className="text-xs text-slate-400">
          Backend-validated thresholds and reference pricing configuration (no secrets exposed)
        </p>
      </div>

      <div className="card-surface p-4 flex items-center justify-between text-xs">
        <div className="flex items-center gap-2 text-slate-300">
          <Lock className="w-4 h-4 text-teal-400" />
          <span>
            NVIDIA API Key Status:{" "}
            <strong
              className={
                settings.nvidia_api_key_configured ? "text-teal-300" : "text-amberpulse-400"
              }
            >
              {settings.nvidia_api_key_configured ? "Configured via environment" : "Not configured"}
            </strong>
          </span>
        </div>
        <span className="font-mono text-slate-500">ENV: {settings.app_env}</span>
      </div>

      <form onSubmit={handleSubmit} noValidate className="card-surface p-5 space-y-5 text-xs">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <label className="space-y-1">
            <span className="text-slate-400">Latency Threshold (seconds)</span>
            <input
              type="number"
              step="0.1"
              value={latencyThreshold}
              onChange={(e) => setLatencyThreshold(e.target.value)}
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Error-Rate Threshold (0.0 – 1.0)</span>
            <input
              type="number"
              step="0.05"
              value={errorRateThreshold}
              onChange={(e) => setErrorRateThreshold(e.target.value)}
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Cooldown Period (seconds)</span>
            <input
              type="number"
              step="1"
              value={cooldownSeconds}
              onChange={(e) => setCooldownSeconds(e.target.value)}
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Recovery Success Count</span>
            <input
              type="number"
              step="1"
              value={recoveryCount}
              onChange={(e) => setRecoveryCount(e.target.value)}
              className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
            />
          </label>
        </div>

        <div className="pt-4 border-t border-slate-800 space-y-3">
          <div className="text-sm font-semibold text-slate-200">
            Reference Cost Configuration (USD per 1M Tokens — blank = Pricing unavailable)
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <label className="space-y-1">
              <span className="text-slate-400">
                Primary Input $/1M ({settings.primary_model.effective_model_id})
              </span>
              <input
                type="number"
                step="0.001"
                placeholder="Pricing unavailable"
                value={primaryInputPrice}
                onChange={(e) => setPrimaryInputPrice(e.target.value)}
                className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Primary Output $/1M</span>
              <input
                type="number"
                step="0.001"
                placeholder="Pricing unavailable"
                value={primaryOutputPrice}
                onChange={(e) => setPrimaryOutputPrice(e.target.value)}
                className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">
                Backup Input $/1M ({settings.backup_model.effective_model_id})
              </span>
              <input
                type="number"
                step="0.001"
                placeholder="Pricing unavailable"
                value={backupInputPrice}
                onChange={(e) => setBackupInputPrice(e.target.value)}
                className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Backup Output $/1M</span>
              <input
                type="number"
                step="0.001"
                placeholder="Pricing unavailable"
                value={backupOutputPrice}
                onChange={(e) => setBackupOutputPrice(e.target.value)}
                className="w-full bg-navy-950 border border-slate-700 rounded-lg px-3 py-2 font-mono text-slate-100"
              />
            </label>
          </div>
        </div>

        <div className="pt-4 border-t border-slate-800 space-y-2">
          <label className="block space-y-1 max-w-md">
            <span className="text-slate-400">
              Admin Token (required to save — memory only, never stored)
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
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-teal-600 hover:bg-teal-500 disabled:opacity-50 text-xs font-medium text-white"
          >
            <Save className="w-3.5 h-3.5" />
            {saving ? "Saving..." : "Save Settings"}
          </button>
          {feedback && (
            <span
              role={feedback.type === "error" ? "alert" : "status"}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs ${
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
      </form>
    </div>
  );
}
