import { useState, type FormEvent } from "react";
import { AlertCircle, ExternalLink, Loader2, Send, Sparkles, Trash2 } from "lucide-react";
import { ApiError, api } from "../services/api";
import type { ChatResponse, RoutingStatus } from "../types/api";
import { RoutingStateBadge, SimulatedBadge } from "../components/StatusBadges";

interface Turn {
  id: string;
  role: "user" | "assistant" | "error";
  content: string;
  meta?: ChatResponse;
  errorStatus?: number;
  errorCode?: string;
  errorSimulated?: boolean;
}

export function ChatPlaygroundPage({
  routing,
  onAfterChat,
}: {
  routing: RoutingStatus | null;
  onAfterChat: () => void | Promise<void>;
}) {
  const [input, setInput] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sending, setSending] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || sending) return;

    const userTurn: Turn = { id: `u-${Date.now()}`, role: "user", content: trimmed };
    const history = turns
      .filter((t) => t.role === "user" || t.role === "assistant")
      .map((t) => ({ role: t.role as "user" | "assistant", content: t.content }));

    setTurns((prev) => [...prev, userTurn]);
    setInput("");
    setSending(true);

    try {
      const resp = await api.sendChat({
        messages: [...history, { role: "user", content: trimmed }],
      });
      setTurns((prev) => [
        ...prev,
        { id: resp.request_id, role: "assistant", content: resp.reply, meta: resp },
      ]);
      await onAfterChat();
    } catch (err) {
      const isApiErr = err instanceof ApiError;
      const msg = isApiErr
        ? err.message
        : err instanceof Error
          ? err.message
          : "Failed to reach backend API.";
      setTurns((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: "error",
          content: msg,
          errorStatus: isApiErr ? err.status : undefined,
          errorCode: isApiErr ? err.code : undefined,
          errorSimulated: isApiErr ? err.simulated : false,
        },
      ]);
      await onAfterChat();
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="space-y-4 h-full flex flex-col">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">AI Chat Playground</h1>
          <p className="text-xs text-slate-400">
            Live prompts routed to NVIDIA NIM endpoints with per-request trace &amp; token telemetry
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-slate-400">Selected Active Model:</span>
          <span
            data-testid="active-model-pill"
            className="px-2.5 py-1 rounded-md bg-teal-500/10 border border-teal-500/30 font-mono text-xs text-teal-300"
          >
            {routing?.active_model ?? "Loading active model..."}
          </span>
          {routing && (
            <span className="text-[11px] font-mono text-slate-400 capitalize">
              ({routing.active_role})
            </span>
          )}
          {routing && <RoutingStateBadge state={routing.state} />}
          {turns.length > 0 && (
            <button
              type="button"
              onClick={() => setTurns([])}
              disabled={sending}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-xs text-slate-300 border border-slate-700"
            >
              <Trash2 className="w-3 h-3" />
              Clear
            </button>
          )}
        </div>
      </div>

      <div className="card-surface flex-1 min-h-[380px] p-4 flex flex-col justify-between gap-4">
        <div className="space-y-4 overflow-y-auto max-h-[520px] pr-1">
          {turns.length === 0 && !sending && (
            <div className="text-center py-12 text-slate-400 text-sm">
              <Sparkles className="w-6 h-6 text-teal-400 mx-auto mb-2" />
              Send a message below to run live NVIDIA inference and inspect request latency, tokens,
              cost, and Tempo trace ID.
            </div>
          )}

          {turns.map((turn) => (
            <div
              key={turn.id}
              role={turn.role === "error" ? "alert" : undefined}
              className={`rounded-xl p-3.5 text-sm border ${
                turn.role === "user"
                  ? "bg-slate-800/70 border-slate-700 ml-8"
                  : turn.role === "error"
                    ? "bg-red-950/40 border-red-500/40 text-red-200 mr-8"
                    : "bg-navy-950/90 border-slate-800 mr-8"
              }`}
            >
              <div className="flex items-center justify-between gap-2 mb-1.5">
                <span className="text-[11px] uppercase tracking-wider font-semibold text-slate-400 flex items-center gap-1.5">
                  {turn.role === "error" && <AlertCircle className="w-3.5 h-3.5 text-red-400" />}
                  {turn.role === "user"
                    ? "You"
                    : turn.role === "error"
                      ? `Inference Error${turn.errorStatus ? ` (HTTP ${turn.errorStatus})` : ""}`
                      : `${turn.meta?.model} · ${turn.meta?.role}`}
                </span>
                <div className="flex items-center gap-2">
                  {turn.meta && (
                    <span className="text-[10px] font-mono text-slate-400">
                      {turn.meta.routing_state}
                    </span>
                  )}
                  {(turn.meta?.simulated || turn.errorSimulated) && <SimulatedBadge />}
                </div>
              </div>

              <div className="whitespace-pre-wrap text-slate-100 leading-relaxed">
                {turn.content}
              </div>

              {turn.role === "error" && turn.errorCode && (
                <div className="mt-2 text-[11px] font-mono text-red-300/80">
                  Error code: {turn.errorCode}
                </div>
              )}

              {turn.meta && (
                <div className="mt-3 pt-2.5 border-t border-slate-800 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px] font-mono text-slate-400">
                  <span>Latency: {turn.meta.latency_ms.toFixed(0)} ms</span>
                  {turn.meta.ttft_ms !== null && (
                    <span>TTFT: {turn.meta.ttft_ms.toFixed(0)} ms</span>
                  )}
                  <span>
                    In: {turn.meta.usage.input_tokens} · Out: {turn.meta.usage.output_tokens}
                    {turn.meta.usage.tokens_estimated ? " (est)" : ""}
                  </span>
                  <span>Cost: {turn.meta.cost.display}</span>
                  <span title={turn.meta.request_id}>Req: {turn.meta.request_id.slice(0, 8)}…</span>
                  <a
                    href={turn.meta.tempo_trace_url}
                    target="_blank"
                    rel="noreferrer"
                    title={turn.meta.trace_id}
                    className="inline-flex items-center gap-1 text-teal-400 hover:text-teal-300"
                  >
                    Trace {turn.meta.trace_id.slice(0, 10)}…
                    <ExternalLink className="w-3 h-3" />
                  </a>
                </div>
              )}
            </div>
          ))}

          {sending && (
            <div
              role="status"
              className="flex items-center gap-2 text-xs text-teal-300 px-2 py-1"
            >
              <Loader2 className="w-4 h-4 animate-spin" />
              Waiting for NVIDIA model response ({routing?.active_model ?? "backend router"})...
            </div>
          )}
        </div>

        <form onSubmit={handleSubmit} className="flex gap-2 pt-2 border-t border-slate-800">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask Aarogya LLM a question..."
            disabled={sending}
            className="flex-1 bg-navy-950 border border-slate-700 rounded-lg px-3.5 py-2.5 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-teal-500 disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={sending || !input.trim()}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-teal-600 hover:bg-teal-500 disabled:opacity-50 text-sm font-medium text-white transition-colors"
          >
            {sending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
            {sending ? "Sending..." : "Send"}
          </button>
        </form>
      </div>
    </div>
  );
}
