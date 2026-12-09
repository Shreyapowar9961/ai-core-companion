import React, { useState } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { AuthProvider, useAuth } from './context/AuthContext';
import { Navbar } from './components/Navbar';
import { Sidebar } from './components/Sidebar';
import { CallSimulatorModal } from './components/CallSimulatorModal';
import { ExternalIntegrationRequiredModal } from './components/ExternalIntegrationRequiredModal';

import { LoginPage } from './pages/LoginPage';
import { DashboardPage } from './pages/DashboardPage';
import { PatientDetailPage } from './pages/PatientDetailPage';
import { OnboardingPage } from './pages/OnboardingPage';
import { AlertsPage } from './pages/AlertsPage';
import { CallConsolePage } from './pages/CallConsolePage';
import { RulesConfigPage } from './pages/RulesConfigPage';
import { KnowledgeBasePage } from './pages/KnowledgeBasePage';
import { AuditTrailPage } from './pages/AuditTrailPage';
import { PatientPortalPage } from './pages/PatientPortalPage';
import { PatientRecordingPage } from './pages/PatientRecordingPage';
import { SmsRecordingPage } from './pages/SmsRecordingPage';
import { HeartPulse } from 'lucide-react';

// Protected Route Guard
const ProtectedLayout: React.FC<{
  children: React.ReactNode;
  onOpenCallSimulator: () => void;
  onOpenIntegrationModal: () => void;
}> = ({
  children,
  onOpenCallSimulator,
  onOpenIntegrationModal
}) => {
  const { currentUser, isLoading } = useAuth();
  const location = useLocation();
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);

  if (isLoading) {
    return (
      <div className="min-h-screen bg-slate-900 flex flex-col items-center justify-center p-6 text-white font-sans">
        <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-indigo-600 shadow-xl text-white mb-4">
          <HeartPulse className="w-8 h-8" />
        </div>
        <div className="w-6 h-6 border-2 border-indigo-400 border-t-transparent rounded-full animate-spin mb-3" />
        <p className="text-sm font-semibold text-slate-200">Verifying Clinical Authorization...</p>
        <p className="text-xs text-slate-400 mt-1">Apex Heart & Recovery Institute · Clinical Access Control</p>
      </div>
    );
  }

  if (!currentUser) {
    const nextUrl = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?next=${nextUrl}`} state={{ from: location }} replace />;
  }

  // Phase 2: Separate Patient Portal layout and route guard (allow /recordings/:id direct playback)
  if (currentUser.role === 'PATIENT') {
    if (location.pathname.startsWith('/recordings/')) {
      return <>{children}</>;
    }
    return <PatientPortalPage />;
  }

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col font-sans">
      {/* Top Navigation */}
      <Navbar
        onOpenCallSimulator={onOpenCallSimulator}
        onOpenIntegrationModal={onOpenIntegrationModal}
        onToggleMobileMenu={() => setMobileSidebarOpen((prev) => !prev)}
      />

      <div className="flex-1 flex overflow-x-hidden">
        {/* Left Sidebar (Desktop persistent + Mobile Drawer) */}
        <Sidebar mobileOpen={mobileSidebarOpen} onCloseMobile={() => setMobileSidebarOpen(false)} />

        {/* Main Workspace Viewport */}
        <main className="flex-1 min-w-0 overflow-y-auto p-4 sm:p-6 md:p-8 custom-scrollbar">
          <div className="max-w-7xl mx-auto">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
};

// Login Route Guard: If already logged in, redirect to requested target or home/portal
const LoginRoute: React.FC = () => {
  const { currentUser, isLoading } = useAuth();
  const location = useLocation();
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);

  if (isLoading) {
    return null;
  }

  if (currentUser) {
    const searchParams = new URLSearchParams(location.search);
    const nextTarget = searchParams.get('next') || (location.state as any)?.from?.pathname;
    if (nextTarget && nextTarget.startsWith('/recordings/')) {
      return <Navigate to={nextTarget} replace />;
    }
    if (currentUser.role === 'PATIENT') {
      return <Navigate to="/portal" replace />;
    }
    return <Navigate to="/" replace />;
  }

  return <LoginPage />;
};

export const App: React.FC = () => {
  const [isSimulatorOpen, setIsSimulatorOpen] = useState(false);
  const [isIntegrationModalOpen, setIsIntegrationModalOpen] = useState(false);

  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          {/* Public Login & Verified SMS Recording Access Routes */}
          <Route path="/login" element={<LoginRoute />} />
          <Route path="/sms-recording/:recordingId" element={<SmsRecordingPage />} />

          {/* Protected Clinical Workstation Routes */}
          <Route
            path="/*"
            element={
              <ProtectedLayout
                onOpenCallSimulator={() => setIsSimulatorOpen(true)}
                onOpenIntegrationModal={() => setIsIntegrationModalOpen(true)}
              >
                <Routes>
                  <Route path="/" element={<DashboardPage onOpenCallSimulator={() => setIsSimulatorOpen(true)} />} />
                  <Route path="/patients" element={<DashboardPage onOpenCallSimulator={() => setIsSimulatorOpen(true)} />} />
                  <Route path="/patients/:id" element={<PatientDetailPage />} />
                  <Route path="/onboard" element={<OnboardingPage />} />
                  <Route path="/alerts" element={<AlertsPage />} />
                  <Route path="/call-console" element={<CallConsolePage />} />
                  <Route path="/rules" element={<RulesConfigPage />} />
                  <Route path="/knowledge" element={<KnowledgeBasePage />} />
                  <Route path="/audit" element={<AuditTrailPage />} />
                  <Route path="/portal" element={<PatientPortalPage />} />
                  <Route path="/recordings/:recordingId" element={<PatientRecordingPage />} />
                  <Route path="*" element={<Navigate to="/" replace />} />
                </Routes>
              </ProtectedLayout>
            }
          />
        </Routes>

        {/* Interactive Voice Call Simulator Modal */}
        <CallSimulatorModal
          isOpen={isSimulatorOpen}
          onClose={() => setIsSimulatorOpen(false)}
        />

        {/* External Carrier Service Integration Modal */}
        <ExternalIntegrationRequiredModal
          isOpen={isIntegrationModalOpen}
          onClose={() => setIsIntegrationModalOpen(false)}
        />
      </BrowserRouter>
    </AuthProvider>
  );
};

export default App;
