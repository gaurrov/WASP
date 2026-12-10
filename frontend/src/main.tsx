import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { ApiError } from "./api";
import { AuthProvider, useAuth } from "./auth";
import "./index.css";
import AlertsPage from "./pages/AlertsPage";
import ApplicationDetail from "./pages/ApplicationDetail";
import ApplicationsList from "./pages/ApplicationsList";
import Dashboard from "./pages/Dashboard";
import HandbookPage from "./pages/HandbookPage";
import DocumentViewer from "./pages/DocumentViewer";
import Login from "./pages/Login";
import NewApplication from "./pages/NewApplication";
import NotFound from "./pages/NotFound";
import NotificationsPage from "./pages/NotificationsPage";
import ReportsPage from "./pages/ReportsPage";
import ExpertsPage from "./pages/ExpertsPage";
import RulesPage from "./pages/RulesPage";
import Verify from "./pages/Verify";
import VerifyInstitution from "./pages/VerifyInstitution";

// A 4xx answer is final (missing, forbidden, invalid): retrying it only makes people wait.
const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: (count, e) => !(e instanceof ApiError && e.status < 500) && count < 2 },
  },
});

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, isLoading } = useAuth();
  if (isLoading) return null;
  return user ? children : <Navigate to="/login" replace />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/verify" element={<Verify />} />
            <Route path="/verify/:aicteId" element={<VerifyInstitution />} />
            <Route path="/" element={<RequireAuth><Dashboard /></RequireAuth>} />
            <Route path="/applications" element={<RequireAuth><ApplicationsList /></RequireAuth>} />
            <Route path="/applications/new" element={<RequireAuth><NewApplication /></RequireAuth>} />
            <Route path="/applications/:id" element={<RequireAuth><ApplicationDetail /></RequireAuth>} />
            <Route path="/documents/:id" element={<RequireAuth><DocumentViewer /></RequireAuth>} />
            <Route path="/experts" element={<RequireAuth><ExpertsPage /></RequireAuth>} />
            <Route path="/rules" element={<RequireAuth><RulesPage /></RequireAuth>} />
            <Route path="/handbook" element={<RequireAuth><HandbookPage /></RequireAuth>} />
            <Route path="/notifications" element={<RequireAuth><NotificationsPage /></RequireAuth>} />
            <Route path="/reports" element={<RequireAuth><ReportsPage /></RequireAuth>} />
            <Route path="/alerts" element={<RequireAuth><AlertsPage /></RequireAuth>} />
            <Route path="*" element={<RequireAuth><NotFound /></RequireAuth>} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  </StrictMode>,
);
