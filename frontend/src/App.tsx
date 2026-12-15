import { useCallback, useEffect, useState } from "react";
import { Layout, type PageId } from "./components/Layout";
import { AdminAuthProvider } from "./context/AdminAuthContext";
import { ChatPlaygroundPage } from "./pages/ChatPlaygroundPage";
import { LogsIncidentsPage } from "./pages/LogsIncidentsPage";
import { ModelManagementPage } from "./pages/ModelManagementPage";
import { OverviewPage } from "./pages/OverviewPage";
import { RequestExplorerPage } from "./pages/RequestExplorerPage";
import { SelfHealingPage } from "./pages/SelfHealingPage";
import { SettingsPage } from "./pages/SettingsPage";
import { api } from "./services/api";
import type {
  FaultInjectionStatus,
  MetricsResponse,
  ModelsResponse,
  RoutingHistoryEvent,
  RoutingStatus,
} from "./types/api";

export function App() {
  const [page, setPage] = useState<PageId>("overview");
  const [metrics, setMetrics] = useState<MetricsResponse | null>(null);
  const [models, setModels] = useState<ModelsResponse | null>(null);
  const [routing, setRouting] = useState<RoutingStatus | null>(null);
  const [history, setHistory] = useState<RoutingHistoryEvent[]>([]);
  const [faultStatus, setFaultStatus] = useState<FaultInjectionStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [m, mod, hist, obs] = await Promise.all([
        api.getMetrics(),
        api.getModels(),
        api.getRoutingHistory(50),
        api.getObservability(),
      ]);
      setMetrics(m);
      setModels(mod);
      setRouting(m.routing);
      setHistory(hist.items);
      setFaultStatus(obs.fault_injection);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch backend telemetry");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAll();
    const timer = window.setInterval(() => {
      void refreshAll();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refreshAll]);

  return (
    <AdminAuthProvider>
      <Layout activePage={page} onNavigate={setPage} routing={routing}>
        {page === "overview" && <OverviewPage metrics={metrics} loading={loading} error={error} />}
        {page === "chat" && <ChatPlaygroundPage routing={routing} onAfterChat={refreshAll} />}
        {page === "models" && <ModelManagementPage models={models} onRefresh={refreshAll} />}
        {page === "self-healing" && (
          <SelfHealingPage
            routing={routing}
            history={history}
            faultStatus={faultStatus}
            onRefresh={refreshAll}
          />
        )}
        {page === "requests" && <RequestExplorerPage models={models} />}
        {page === "incidents" && <LogsIncidentsPage />}
        {page === "settings" && <SettingsPage onSaved={refreshAll} />}
      </Layout>
    </AdminAuthProvider>
  );
}

export default App;
