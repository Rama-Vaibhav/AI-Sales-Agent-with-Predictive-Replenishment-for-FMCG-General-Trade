import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Empty, Loading, PageHeader } from "./components/ui";

// Pages load on first visit; the chart library only ships with the pages that draw charts.
const OverviewPage = lazy(() => import("./pages/Overview").then((m) => ({ default: m.OverviewPage })));
const AnalyticsPage = lazy(() => import("./pages/Analytics").then((m) => ({ default: m.AnalyticsPage })));
const CallQueuePage = lazy(() => import("./pages/CallQueue").then((m) => ({ default: m.CallQueuePage })));
const ExceptionsPage = lazy(() => import("./pages/Exceptions").then((m) => ({ default: m.ExceptionsPage })));
const CallListPage = lazy(() => import("./pages/LiveCall").then((m) => ({ default: m.CallListPage })));
const LiveCallPage = lazy(() => import("./pages/LiveCall").then((m) => ({ default: m.LiveCallPage })));
const OrdersPage = lazy(() => import("./pages/Orders").then((m) => ({ default: m.OrdersPage })));
const ReplenishmentPage = lazy(() => import("./pages/Replenishment").then((m) => ({ default: m.ReplenishmentPage })));
const RetailerListPage = lazy(() => import("./pages/Retailers").then((m) => ({ default: m.RetailerListPage })));
const RetailerPage = lazy(() => import("./pages/Retailers").then((m) => ({ default: m.RetailerPage })));
const SettingsPage = lazy(() => import("./pages/Settings").then((m) => ({ default: m.SettingsPage })));
const AgentDashboardPage = lazy(() => import("./pages/agent/AgentDashboard").then((m) => ({ default: m.AgentDashboardPage })));

export function App() {
  return (
    <Suspense fallback={<Loading />}>
      <Routes>
        {/* the live agent dashboard is the home screen; the analysis console sits behind it */}
        <Route index element={<AgentDashboardPage />} />
        <Route element={<Layout />}>
          <Route path="overview" element={<OverviewPage />} />
          <Route path="replenishment" element={<ReplenishmentPage />} />
          <Route path="queue" element={<CallQueuePage />} />
          <Route path="retailers" element={<RetailerListPage />} />
          <Route path="retailers/:id" element={<RetailerPage />} />
          <Route path="calls" element={<CallListPage />} />
          <Route path="calls/:id" element={<LiveCallPage />} />
          <Route path="orders" element={<OrdersPage />} />
          <Route path="exceptions" element={<ExceptionsPage />} />
          <Route path="analytics" element={<AnalyticsPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<><PageHeader title="Not found" /><Empty>There is no page here.</Empty></>} />
        </Route>
      </Routes>
    </Suspense>
  );
}
