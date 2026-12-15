import type { ReactNode } from "react";
import {
  Activity,
  BotMessageSquare,
  Cpu,
  ExternalLink,
  FileSearch,
  HeartPulse,
  LayoutDashboard,
  ScrollText,
  Settings,
} from "lucide-react";
import { GRAFANA_URL } from "../services/api";
import type { RoutingStatus } from "../types/api";
import { HealthBadge, RoutingStateBadge } from "./StatusBadges";

export type PageId =
  | "overview"
  | "chat"
  | "models"
  | "self-healing"
  | "requests"
  | "incidents"
  | "settings";

const NAV_ITEMS: Array<{ id: PageId; label: string; icon: typeof LayoutDashboard }> = [
  { id: "overview", label: "Overview Dashboard", icon: LayoutDashboard },
  { id: "chat", label: "AI Chat Playground", icon: BotMessageSquare },
  { id: "models", label: "Model Management", icon: Cpu },
  { id: "self-healing", label: "Self-Healing Center", icon: HeartPulse },
  { id: "requests", label: "Request Explorer", icon: FileSearch },
  { id: "incidents", label: "Logs & Incidents", icon: ScrollText },
  { id: "settings", label: "Settings", icon: Settings },
];

interface LayoutProps {
  activePage: PageId;
  onNavigate: (page: PageId) => void;
  routing: RoutingStatus | null;
  children: ReactNode;
}

export function Layout({ activePage, onNavigate, routing, children }: LayoutProps) {
  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-navy-950 text-slate-100">
      <aside className="w-full lg:w-64 shrink-0 bg-navy-900 border-b lg:border-b-0 lg:border-r border-slate-800 flex flex-col">
        <div className="p-4 border-b border-slate-800 flex items-center gap-3">
          <img
            src="/aarogya-logo.jpg"
            alt="Aarogya LLM logo"
            className="w-10 h-10 rounded-lg object-cover border border-slate-700"
          />
          <div>
            <div className="text-sm font-bold tracking-wide text-slate-100">
              AAROGYA <span className="text-amberpulse-500">LLM</span>
            </div>
            <div className="text-[11px] text-slate-400">Observability &amp; Self-Healing</div>
          </div>
        </div>

        <nav className="p-3 flex lg:flex-col gap-1 overflow-x-auto" aria-label="Primary navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activePage === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onNavigate(item.id)}
                className={`flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium whitespace-nowrap transition-colors ${
                  active
                    ? "bg-teal-500/15 text-teal-300 border border-teal-500/30"
                    : "text-slate-400 hover:text-slate-100 hover:bg-slate-800/60 border border-transparent"
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="mt-auto p-4 border-t border-slate-800 hidden lg:block space-y-2.5">
          <div className="text-xs uppercase tracking-wider text-slate-500 font-semibold">
            External Telemetry
          </div>
          <a
            href={GRAFANA_URL}
            target="_blank"
            rel="noreferrer"
            className="flex items-center justify-between px-3 py-2 rounded-lg bg-slate-800/70 hover:bg-slate-800 text-xs text-slate-200 border border-slate-700"
          >
            <span className="flex items-center gap-2">
              <Activity className="w-3.5 h-3.5 text-amberpulse-400" />
              Open Grafana
            </span>
            <ExternalLink className="w-3.5 h-3.5 text-slate-400" />
          </a>
          <div className="text-[11px] text-slate-500">
            Team: <span className="text-slate-300">Vada Pav Variables</span>
          </div>
        </div>
      </aside>

      <div className="flex-1 flex flex-col min-w-0">
        <header className="px-6 py-3.5 bg-navy-900/70 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className="text-xs uppercase tracking-wider text-slate-400">Routing State</span>
            <RoutingStateBadge state={routing?.state ?? "PRIMARY_ACTIVE"} />
            {routing && (
              <span className="text-xs font-mono text-slate-300 hidden sm:inline">
                Active: <strong className="text-teal-300">{routing.active_model}</strong>
              </span>
            )}
          </div>
          {routing && (
            <div className="flex items-center gap-4 text-xs">
              <div className="flex items-center gap-1.5">
                <span className="text-slate-400">Primary:</span>
                <HealthBadge healthy={routing.primary.healthy} />
              </div>
              <div className="flex items-center gap-1.5">
                <span className="text-slate-400">Backup:</span>
                <HealthBadge healthy={routing.backup.healthy} />
              </div>
            </div>
          )}
        </header>

        <main className="flex-1 p-6 overflow-y-auto">{children}</main>
      </div>
    </div>
  );
}
