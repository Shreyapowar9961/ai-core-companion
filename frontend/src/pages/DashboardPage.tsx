import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { apiClient } from '../api/client';
import {
  PriorityPatientItem,
  Alert,
  DashboardMetrics,
  CompletedCallItem,
  WhatsAppAutomatedSendResponse
} from '../types';
import { StatusBadge } from '../components/StatusBadge';
import { AuthenticatedAudioPlayer } from '../components/AuthenticatedAudioPlayer';
import {
  AlertTriangle,
  PhoneCall,
  Search,
  ArrowRight,
  Clock,
  ShieldCheck,
  CheckCircle2,
  Users,
  Activity,
  MessageSquare,
  MessageCircle,
  Star,
  CheckCircle,
  AlertCircle,
  Play,
  RefreshCw,
  ExternalLink
} from 'lucide-react';

interface DashboardPageProps {
  onOpenCallSimulator: () => void;
}

export const DashboardPage: React.FC<DashboardPageProps> = ({ onOpenCallSimulator }) => {
  const { token, currentUser } = useAuth();
  const navigate = useNavigate();

  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [priorityPatients, setPriorityPatients] = useState<PriorityPatientItem[]>([]);
  const [activeAlerts, setActiveAlerts] = useState<Alert[]>([]);
  const [completedCalls, setCompletedCalls] = useState<CompletedCallItem[]>([]);
  const [isLoadingMetrics, setIsLoadingMetrics] = useState<boolean>(true);
  const [isLoadingPatients, setIsLoadingPatients] = useState<boolean>(true);
  const [isLoadingAlerts, setIsLoadingAlerts] = useState<boolean>(true);
  const [isLoadingCalls, setIsLoadingCalls] = useState<boolean>(true);
  const [isRefreshingCalls, setIsRefreshingCalls] = useState<boolean>(false);
  const [hasLoadedCalls, setHasLoadedCalls] = useState<boolean>(false);
  const [callsError, setCallsError] = useState<string | null>(null);
  const [sharingSessionId, setSharingSessionId] = useState<string | null>(null);
  const [selectedWaProvider, setSelectedWaProvider] = useState<'vonage' | 'meta' | null>(null);
  const [shareBanner, setShareBanner] = useState<{ patientName: string; data: WhatsAppAutomatedSendResponse } | null>(null);
  const [shareError, setShareError] = useState<string | null>(null);
  const activePollCountRef = React.useRef<number>(0);

  const [searchQuery, setSearchQuery] = useState('');
  const [selectedTier, setSelectedTier] = useState<string>('ALL');

  const facilityId = currentUser?.facility_id;
  const activeWaProvider: 'vonage' | 'meta' =
    selectedWaProvider ||
    ((completedCalls[0]?.whatsapp_provider as 'vonage' | 'meta') || 'vonage');
  const activeWaProviderLabel = activeWaProvider === 'vonage' ? 'Vonage Sandbox' : 'Meta Cloud API';

  const fetchCompletedCalls = (
    forceInitialSpinner: boolean = false,
    providerOverride?: 'vonage' | 'meta'
  ) => {
    if (!token) return;
    const showInitialLoader = forceInitialSpinner || (!hasLoadedCalls && completedCalls.length === 0);
    if (showInitialLoader) {
      setIsLoadingCalls(true);
    } else {
      setIsRefreshingCalls(true);
    }
    setCallsError(null);
    const effectiveProvider = providerOverride ?? selectedWaProvider ?? undefined;
    apiClient.getCompletedCalls(token, facilityId, effectiveProvider)
      .then((data) => {
        const list = data || [];
        setCompletedCalls(list);
        setHasLoadedCalls(true);
        setCallsError(null);
      })
      .catch((err) => {
        console.error('Failed to fetch completed calls:', err?.message || err);
        setCallsError(err?.message || 'Unable to load completed voice calls.');
      })
      .finally(() => {
        setIsLoadingCalls(false);
        setIsRefreshingCalls(false);
      });
  };

  useEffect(() => {
    if (!token) return;

    // 0. Fetch dashboard clinical summary metrics (Phase 6 DB-backed metrics)
    setIsLoadingMetrics(true);
    apiClient.getDashboardMetrics(token, facilityId)
      .then((data) => setMetrics(data))
      .catch((err) => console.error('Failed to fetch dashboard metrics:', err.message))
      .finally(() => setIsLoadingMetrics(false));

    // 1. Fetch live priority patients from backend API (DB-02)
    setIsLoadingPatients(true);
    apiClient.getPriorityPatients(token, facilityId)
      .then((data) => {
        setPriorityPatients(data || []);
      })
      .catch((err) => {
        console.error('Failed to fetch priority patients:', err.message);
        setPriorityPatients([]);
      })
      .finally(() => setIsLoadingPatients(false));

    // 2. Fetch live open triage alerts from backend API (ES-01 to ES-07)
    setIsLoadingAlerts(true);
    apiClient.getAlerts(token, 'OPEN')
      .then((data) => {
        setActiveAlerts(data || []);
      })
      .catch((err) => {
        console.error('Failed to fetch active alerts:', err.message);
        setActiveAlerts([]);
      })
      .finally(() => setIsLoadingAlerts(false));

    // 3. Fetch completed voice calls & saved recordings
    activePollCountRef.current = 0;
    fetchCompletedCalls(true);
  }, [token, facilityId]);

  // Poll completed calls ONLY when a recent (<10m) call is actively PROCESSING, capped at 15 ticks
  useEffect(() => {
    if (!token) return;
    const tenMinutesMs = 10 * 60 * 1000;
    const nowMs = Date.now();
    const hasRecentProcessing = completedCalls.some((c) => {
      if (c.recording_status !== 'PROCESSING' && c.recording_status !== 'RECORDING') return false;
      const callTime = new Date(c.call_date_time).getTime();
      return Number.isFinite(callTime) && (nowMs - callTime) < tenMinutesMs;
    });
    if (!hasRecentProcessing || activePollCountRef.current >= 15) return;
    const interval = setInterval(() => {
      activePollCountRef.current += 1;
      if (activePollCountRef.current >= 15) {
        clearInterval(interval);
      }
      apiClient.getCompletedCalls(token, facilityId, selectedWaProvider ?? undefined)
        .then((data) => {
          setCompletedCalls(data || []);
          setCallsError(null);
        })
        .catch(() => {});
    }, 4000);
    return () => clearInterval(interval);
  }, [completedCalls, token, facilityId, selectedWaProvider]);

  const handleProviderChange = (nextProvider: 'vonage' | 'meta') => {
    setSelectedWaProvider(nextProvider);
    setShareBanner(null);
    setShareError(null);
    fetchCompletedCalls(false, nextProvider);
  };

  const handleSendWhatsAppRecording = async (call: CompletedCallItem) => {
    if (!token) return;
    setSharingSessionId(call.session_id);
    setShareError(null);
    setShareBanner(null);
    try {
      const res = await apiClient.sendRecordingViaWhatsApp(token, call.session_id, activeWaProvider);
      setShareBanner({ patientName: call.patient_name, data: res });
      fetchCompletedCalls(false, activeWaProvider);
    } catch (err: any) {
      setShareError(err?.message || 'Unable to send WhatsApp recording.');
      fetchCompletedCalls(false, activeWaProvider);
    } finally {
      setSharingSessionId(null);
    }
  };

  const renderDeliveryChip = (itemLabel: string, status: string) => {
    const badgeStyles =
      status === 'DELIVERED' || status === 'READ'
        ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
        : status === 'SENT'
        ? 'bg-sky-50 text-sky-700 border-sky-200'
        : status === 'FAILED'
        ? 'bg-rose-50 text-rose-700 border-rose-200'
        : 'bg-slate-100 text-slate-500 border-slate-200';
    const labelText =
      status === 'DELIVERED'
        ? 'Delivered'
        : status === 'READ'
        ? 'Read'
        : status === 'SENT'
        ? 'Sent (awaiting delivery)'
        : status === 'FAILED'
        ? 'Failed'
        : status === 'SKIPPED'
        ? 'Skipped'
        : 'Pending';
    return (
      <span className={`text-[10px] font-semibold px-2 py-0.5 rounded-full border ${badgeStyles}`}>
        {itemLabel}: {labelText}
      </span>
    );
  };

  const filteredPatients = priorityPatients.filter((p) => {
    const fullName = `${p.first_name || ''} ${p.last_name || ''}`.trim() || (p as any).name || '';
    const matchesSearch =
      fullName.toLowerCase().includes(searchQuery.toLowerCase()) ||
      (p.diagnosis || '').toLowerCase().includes(searchQuery.toLowerCase()) ||
      (p.inclusion_reasons && p.inclusion_reasons.some(r => r.toLowerCase().includes(searchQuery.toLowerCase())));

    const matchesTier = selectedTier === 'ALL' || p.priority_tier === selectedTier;
    return matchesSearch && matchesTier;
  });

  const formatSlaRemaining = (dueAtStr: string) => {
    const diff = new Date(dueAtStr).getTime() - Date.now();
    if (diff <= 0) return 'SLA Expired';
    const mins = Math.floor(diff / 60000);
    const secs = Math.floor((diff % 60000) / 1000);
    return `${mins}m ${secs}s`;
  };

  return (
    <div className="space-y-6">
      
      {/* Action Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-slate-200 pb-5">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Clinical Recovery Workstation</h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Real-time patient triaging, active SLA alerts, automated background monitoring, and patient feedback.
          </p>
        </div>
        <div className="flex items-center space-x-3">
          <button
            onClick={onOpenCallSimulator}
            className="inline-flex items-center space-x-2 bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-4 py-2 rounded-xl transition-colors shadow-xs"
          >
            <PhoneCall className="w-4 h-4" />
            <span>Simulate Voice Call</span>
          </button>
          <button
            onClick={() => navigate('/onboard')}
            className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-4 py-2 rounded-xl transition-colors shadow-xs"
          >
            + Onboard Patient
          </button>
        </div>
      </div>

      {/* Phase 6 Key Clinical Indicators (KPI Cards calculated strictly from stored DB data) */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* KPI 1: Assigned Patients */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Assigned Patients</span>
            <div className="p-2 bg-indigo-50 text-indigo-600 rounded-xl">
              <Users className="w-4 h-4" />
            </div>
          </div>
          <p className="text-2xl font-bold text-slate-900 mt-2">
            {isLoadingMetrics ? '...' : (metrics?.assigned_patient_count ?? metrics?.active_patients ?? 0)}
          </p>
          <p className="text-[11px] text-slate-400 mt-1">In active recovery programme</p>
        </div>

        {/* KPI 2: Requiring Clinician Review */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Requiring Review</span>
            <div className="p-2 bg-rose-50 text-rose-600 rounded-xl">
              <AlertTriangle className="w-4 h-4" />
            </div>
          </div>
          <p className="text-2xl font-bold text-rose-600 mt-2">
            {isLoadingMetrics ? '...' : (metrics?.requiring_clinician_review_count ?? activeAlerts.length)}
          </p>
          <p className="text-[11px] text-slate-400 mt-1">Open alerts & escalated check-ins</p>
        </div>

        {/* KPI 3: Today's Check-ins */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Check-in Status</span>
            <div className="p-2 bg-amber-50 text-amber-600 rounded-xl">
              <Clock className="w-4 h-4" />
            </div>
          </div>
          <div className="flex items-baseline space-x-2 mt-2">
            <span className="text-2xl font-bold text-slate-900">
              {isLoadingMetrics ? '...' : (metrics?.upcoming_checkins_count ?? 0)}
            </span>
            <span className="text-xs text-slate-500 font-medium">upcoming</span>
            {(metrics?.overdue_checkins_count ?? 0) > 0 && (
              <span className="text-xs text-rose-600 font-bold ml-1">
                ({metrics?.overdue_checkins_count} overdue)
              </span>
            )}
          </div>
          <p className="text-[11px] text-slate-400 mt-1">Automated scheduled cycles</p>
        </div>

        {/* KPI 4: Medication Adherence */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Med Adherence (7d)</span>
            <div className="p-2 bg-emerald-50 text-emerald-600 rounded-xl">
              <CheckCircle2 className="w-4 h-4" />
            </div>
          </div>
          <p className={`text-2xl font-bold mt-2 ${
            (metrics?.assigned_patient_count === 0 || metrics?.overall_adherence_rate === null || metrics?.overall_adherence_rate === undefined)
              ? 'text-slate-500'
              : (metrics.overall_adherence_rate < 75)
              ? 'text-rose-600'
              : 'text-emerald-700'
          }`}>
            {isLoadingMetrics
              ? '...'
              : (metrics?.assigned_patient_count === 0 || metrics?.overall_adherence_rate === null || metrics?.overall_adherence_rate === undefined)
              ? 'N/A'
              : `${metrics.overall_adherence_rate}%`}
          </p>
          <p className="text-[11px] text-slate-400 mt-1">Confirmed taken vs scheduled doses</p>
        </div>
      </div>

      {/* Active Clinical Triage Alerts (ES-01 to ES-07) */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <AlertTriangle className="w-4 h-4 text-rose-600" />
            <h2 className="text-sm font-bold text-slate-900">Active Triage Alerts</h2>
            <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${
              activeAlerts.length > 0 ? 'bg-rose-100 text-rose-800' : 'bg-slate-100 text-slate-600'
            }`}>
              {activeAlerts.length} Active
            </span>
          </div>
          <button
            onClick={() => navigate('/alerts')}
            className="text-xs text-indigo-600 hover:text-indigo-800 font-semibold flex items-center gap-1"
          >
            <span>View Full Triage Drawer</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>

        {isLoadingAlerts ? (
          <div className="p-8 text-center text-slate-400 text-xs flex items-center justify-center gap-2">
            <div className="w-4 h-4 border-2 border-indigo-600 border-t-transparent rounded-full animate-spin" />
            <span>Loading active clinical alerts...</span>
          </div>
        ) : activeAlerts.length === 0 ? (
          <div className="p-6 text-center text-slate-500 text-xs flex items-center justify-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-500" />
            <span>All clinical triage alerts are resolved for this facility.</span>
          </div>
        ) : (
          <div className="divide-y divide-slate-100">
            {activeAlerts.slice(0, 3).map((alert) => (
              <div key={alert.id} className="p-4 hover:bg-slate-50/70 transition-colors flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <StatusBadge status={alert.severity} size="sm" />
                    <span className="font-semibold text-xs text-slate-900">{alert.title}</span>
                    <span className="text-[11px] text-slate-400 font-mono">({alert.patient_id})</span>
                  </div>
                  <p className="text-xs text-slate-600">{alert.description}</p>
                </div>
                <div className="flex items-center gap-4 shrink-0">
                  <div className="flex items-center gap-1 text-xs font-mono font-semibold text-rose-600 bg-rose-50 px-2.5 py-1 rounded-md border border-rose-200">
                    <Clock className="w-3.5 h-3.5" />
                    <span>{formatSlaRemaining(alert.sla_due_at)}</span>
                  </div>
                  <button
                    onClick={() => navigate('/alerts')}
                    className="text-xs font-semibold px-3 py-1.5 rounded-lg bg-indigo-50 hover:bg-indigo-100 text-indigo-700 transition-colors border border-indigo-200"
                  >
                    Resolve
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Explainable Priority Patient Queue (DB-02) */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
        
        {/* Table Controls */}
        <div className="p-5 border-b border-slate-200 flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <div className="flex items-center space-x-2">
              <Users className="w-4 h-4 text-slate-700" />
              <h2 className="text-sm font-bold text-slate-900">Priority Patient Attention Queue</h2>
              <span className="bg-slate-100 text-slate-700 text-xs font-semibold px-2 py-0.5 rounded-full">
                {filteredPatients.length} Patients
              </span>
            </div>
            <p className="text-xs text-slate-500 mt-0.5">
              Ranked strictly by deterministic clinical escalation rules with transparent inclusion reasons.
            </p>
          </div>

          {/* Search & Filters */}
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2.5 sm:gap-3">
            <div className="relative">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
              <input
                type="text"
                placeholder="Search patient or diagnosis..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="pl-9 pr-4 py-1.5 border border-slate-300 rounded-xl text-xs w-full sm:w-56 focus:outline-hidden focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <select
              value={selectedTier}
              onChange={(e) => setSelectedTier(e.target.value)}
              className="border border-slate-300 rounded-xl px-3 py-1.5 text-xs text-slate-700 font-medium bg-white"
            >
              <option value="ALL">All Tiers</option>
              <option value="CRITICAL">Critical</option>
              <option value="HIGH">High</option>
              <option value="MEDIUM">Medium</option>
              <option value="LOW">Low</option>
            </select>
          </div>
        </div>

        {/* Real-Time Patient Rows */}
        {isLoadingPatients ? (
          <div className="p-12 text-center text-slate-400 text-xs flex items-center justify-center gap-2">
            <div className="w-4 h-4 border-2 border-indigo-600 border-t-transparent rounded-full animate-spin" />
            <span>Fetching real-time patient queue from database...</span>
          </div>
        ) : filteredPatients.length === 0 ? (
          <div className="p-12 text-center text-slate-500 text-xs">
            <p className="font-semibold text-slate-700 text-sm">No Patients in Priority Queue</p>
            <p className="mt-1 text-slate-400">All assigned patients are currently stable with no pending escalation alerts.</p>
          </div>
        ) : (
          <div className="divide-y divide-slate-100">
            {filteredPatients.map((patient) => (
              <div
                key={patient.patient_id}
                className="p-5 hover:bg-slate-50/70 transition-colors flex flex-col lg:flex-row lg:items-center justify-between gap-4"
              >
                {/* Patient Basic & Priority Info */}
                <div className="space-y-2 max-w-2xl">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-bold text-sm text-slate-900">
                      {`${patient.first_name || ''} ${patient.last_name || ''}`.trim() || (patient as any).name || 'Patient'}
                    </span>
                    <span className="text-xs text-slate-400 font-mono">({patient.patient_id})</span>
                    <StatusBadge status={patient.priority_tier} size="sm" />
                    <span className="text-xs text-slate-500">· {patient.diagnosis}</span>
                  </div>

                  {/* Explicit Inclusion Reasons (DB-02 Requirement) */}
                  {patient.inclusion_reasons && patient.inclusion_reasons.length > 0 && (
                    <div className="space-y-1">
                      <div className="flex flex-wrap gap-1.5">
                        {patient.inclusion_reasons.map((reason, idx) => (
                          <span
                            key={idx}
                            className={`text-xs px-2.5 py-1 rounded-md font-medium border ${
                              patient.priority_tier === 'CRITICAL'
                                ? 'bg-rose-50 text-rose-800 border-rose-200'
                                : 'bg-amber-50 text-amber-800 border-amber-200'
                            }`}
                          >
                            • {reason}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>

                {/* Metrics & Actions */}
                <div className="flex flex-wrap items-center justify-between sm:justify-end gap-4 sm:gap-6 shrink-0 pt-2 lg:pt-0">
                  <div className="text-right">
                    <p className="text-[11px] text-slate-400 font-medium">Med Adherence</p>
                    <p className={`text-sm font-bold ${
                      patient.medication_adherence_7d < 70 ? 'text-rose-600' : 'text-slate-800'
                    }`}>
                      {patient.medication_adherence_7d}%
                    </p>
                  </div>

                  <div className="text-right">
                    <p className="text-[11px] text-slate-400 font-medium">Open Alerts</p>
                    <p className="text-sm font-bold text-rose-600">{patient.open_alerts_count}</p>
                  </div>

                  <div className="text-right hidden sm:block">
                    <p className="text-[11px] text-slate-400 font-medium">Last Call</p>
                    <p className="text-xs font-medium text-slate-700">{patient.last_call_time || 'Pending'}</p>
                  </div>

                  <button
                    onClick={() => navigate(`/patients/${patient.patient_id}`)}
                    className="bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-semibold px-3 py-2 rounded-xl text-xs flex items-center space-x-1.5 transition-colors border border-indigo-200"
                  >
                    <span>Patient 360</span>
                    <ArrowRight className="w-3.5 h-3.5" />
                  </button>
                </div>

              </div>
            ))}
          </div>
        )}

      </div>

      {/* Completed Voice Calls, Saved Recordings & Automated WhatsApp Delivery */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="px-4 sm:px-5 py-4 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <PhoneCall className="w-4 h-4 text-emerald-600 shrink-0" />
            <h2 className="text-sm font-bold text-slate-900">Completed Voice Calls & Recordings</h2>
            <span className="bg-slate-100 text-slate-700 text-xs font-semibold px-2 py-0.5 rounded-full shrink-0">
              {completedCalls.length} {completedCalls.length === 1 ? 'Call' : 'Calls'}
            </span>
          </div>
          <div className="flex flex-wrap items-center justify-between sm:justify-end gap-2.5">
            <span className="text-[11px] text-slate-400">Preview saved call audio or send recording & details via WhatsApp</span>
            <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-700 bg-slate-50 border border-slate-200 rounded-lg px-2 py-1 shrink-0">
              <span className="text-[11px] text-slate-500">Provider:</span>
              <select
                aria-label="WhatsApp Provider"
                value={activeWaProvider}
                onChange={(e) => handleProviderChange(e.target.value === 'meta' ? 'meta' : 'vonage')}
                disabled={Boolean(sharingSessionId)}
                className="bg-transparent text-xs font-semibold text-slate-800 focus:outline-none cursor-pointer"
              >
                <option value="vonage">Vonage Sandbox</option>
                <option value="meta">Meta Cloud API</option>
              </select>
            </label>
            <button
              type="button"
              disabled={isLoadingCalls || isRefreshingCalls}
              onClick={() => fetchCompletedCalls(false, activeWaProvider)}
              className="inline-flex items-center gap-1 text-xs font-semibold text-indigo-600 hover:text-indigo-800 px-2.5 py-1 rounded-lg bg-indigo-50 hover:bg-indigo-100 disabled:opacity-60 transition-colors shrink-0"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isRefreshingCalls ? 'animate-spin' : ''}`} />
              <span>{isRefreshingCalls ? 'Refreshing...' : 'Refresh'}</span>
            </button>
          </div>
        </div>

        {/* Non-destructive refresh error when records are already loaded */}
        {callsError && completedCalls.length > 0 && (
          <div
            role="alert"
            className="mx-4 sm:mx-5 mt-4 p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-900 text-xs flex flex-col sm:flex-row sm:items-center justify-between gap-3"
          >
            <div className="flex items-start gap-2 min-w-0">
              <AlertCircle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
              <div className="min-w-0">
                <p className="font-bold">Refresh failed — showing previously loaded calls</p>
                <p className="text-[11px] text-rose-700 mt-0.5 break-words">{callsError}</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => fetchCompletedCalls(false, activeWaProvider)}
              disabled={isRefreshingCalls}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 text-white font-semibold text-xs shrink-0 transition-colors"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isRefreshingCalls ? 'animate-spin' : ''}`} />
              <span>Retry</span>
            </button>
          </div>
        )}

        {(() => {
          const unconfiguredCall = completedCalls.find((c) => !c.whatsapp_configured);
          if (!unconfiguredCall) return null;
          return (
            <div className="mx-4 sm:mx-5 mt-4 p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 text-xs flex items-start gap-2.5">
              <AlertCircle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
              <div className="min-w-0">
                <p className="font-bold">{activeWaProviderLabel} delivery not ready</p>
                <p className="text-[11px] text-amber-800 mt-0.5 break-words">
                  {unconfiguredCall.whatsapp_setup_message ||
                    `Automated WhatsApp delivery via ${activeWaProviderLabel} is currently unavailable.`}
                </p>
              </div>
            </div>
          );
        })()}

        {shareBanner && (
          <div className={`mx-4 sm:mx-5 mt-4 p-3.5 rounded-xl border text-xs space-y-1.5 ${
            shareBanner.data.overall_status === 'PARTIAL_FAILURE'
              ? 'bg-amber-50 border-amber-200 text-amber-900'
              : 'bg-sky-50 border-sky-200 text-sky-900'
          }`}>
            <p className="font-bold">
              {shareBanner.data.already_sent
                ? `WhatsApp messages were already sent for ${shareBanner.patientName} via ${
                    shareBanner.data.provider === 'vonage' ? 'Vonage Sandbox' : 'Meta Cloud API'
                  } (no duplicate messages sent).`
                : shareBanner.data.overall_status === 'PARTIAL_FAILURE'
                ? `Partial WhatsApp dispatch (${
                    shareBanner.data.provider === 'vonage' ? 'Vonage Sandbox' : 'Meta Cloud API'
                  }) for ${shareBanner.patientName} — successful sends were preserved; click retry to send only missing items.`
                : shareBanner.data.overall_status === 'DELIVERED'
                ? `WhatsApp recording and summary confirmed delivered for ${shareBanner.patientName}.`
                : `WhatsApp recording & summary accepted by ${
                    shareBanner.data.provider === 'vonage' ? 'Vonage Sandbox' : 'Meta Cloud API'
                  } for ${shareBanner.patientName} (awaiting delivery confirmation).`}
            </p>
            <div className="flex flex-wrap gap-2">
              {shareBanner.data.recipients.map((r) => (
                <span key={r.role} className="text-[11px] bg-white/80 px-2.5 py-1 rounded-lg border border-slate-200">
                  <strong>{r.relationship}:</strong> {r.name} ({r.masked_number || 'No number'}) — Audio: {r.audio_status}, Text: {r.text_status}
                </span>
              ))}
            </div>
          </div>
        )}

        {shareError && (
          <div className="mx-4 sm:mx-5 mt-4 p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-xs flex items-center gap-2">
            <AlertCircle className="w-4 h-4 text-rose-600 shrink-0" />
            <span className="break-words">{shareError}</span>
          </div>
        )}

        {isLoadingCalls && completedCalls.length === 0 ? (
          <div className="p-8 text-center text-slate-500 text-xs flex flex-col items-center justify-center gap-2" role="status">
            <div className="w-5 h-5 border-2 border-indigo-600 border-t-transparent rounded-full animate-spin" />
            <span className="font-medium">Loading completed voice calls...</span>
          </div>
        ) : callsError && completedCalls.length === 0 ? (
          <div className="p-6 sm:p-8 text-center space-y-3" role="alert">
            <div className="inline-flex items-center justify-center w-10 h-10 rounded-full bg-rose-50 text-rose-600 border border-rose-200">
              <AlertCircle className="w-5 h-5" />
            </div>
            <div className="space-y-1 max-w-md mx-auto">
              <p className="text-sm font-bold text-slate-900">Unable to load completed voice calls</p>
              <p className="text-xs text-rose-600 break-words">{callsError}</p>
            </div>
            <button
              type="button"
              onClick={() => fetchCompletedCalls(true)}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold transition-colors shadow-xs"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Retry</span>
            </button>
          </div>
        ) : completedCalls.length === 0 ? (
          <div className="p-8 text-center space-y-2 text-slate-500 text-xs">
            <div className="inline-flex items-center justify-center w-10 h-10 rounded-full bg-slate-100 text-slate-400">
              <PhoneCall className="w-5 h-5" />
            </div>
            <p className="font-semibold text-slate-700 text-sm">No completed voice calls yet</p>
            <p className="text-slate-400 max-w-md mx-auto">
              Completed check-in calls and their saved recordings will appear here once a patient call finishes.
            </p>
          </div>
        ) : (
          <div className="divide-y divide-slate-100">
            {completedCalls.map((call) => {
              const isProcessing = call.recording_status === 'PROCESSING' || call.recording_status === 'RECORDING';
              const isFailed = call.recording_status === 'FAILED';
              const isConsentDeclined = call.recording_status === 'CONSENT_DECLINED';

              return (
                <div
                  key={call.session_id}
                  className="p-4 sm:p-5 hover:bg-slate-50/70 transition-colors flex flex-col xl:flex-row xl:items-center justify-between gap-4"
                >
                  {/* Call Metadata & Recording Status */}
                  <div className="space-y-1.5 min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => navigate(`/patients/${call.patient_id}`)}
                        className="font-bold text-sm text-slate-900 hover:text-indigo-700 transition-colors text-left break-words"
                      >
                        {call.patient_name}
                      </button>
                      <span className="text-[11px] text-slate-500 font-medium">
                        {new Date(call.call_date_time).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}
                      </span>
                      <span className="text-[10px] font-semibold uppercase px-2 py-0.5 rounded bg-slate-100 text-slate-600">
                        {call.call_type.replace('_', ' ')} · {call.duration_seconds}s
                      </span>
                      {call.recording_ready ? (
                        call.captures_both_sides ? (
                          <span className="text-[10px] font-bold px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
                            Recording Ready · Both Sides
                          </span>
                        ) : (
                          <span
                            title="Only simulator audio was captured without a detected patient microphone signal."
                            className="text-[10px] font-bold px-2.5 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200"
                          >
                            Recording Ready · Simulator Audio Only
                          </span>
                        )
                      ) : isProcessing ? (
                        <span className="text-[10px] font-bold px-2.5 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200 animate-pulse">
                          Processing recording
                        </span>
                      ) : isFailed ? (
                        <span className="text-[10px] font-bold px-2.5 py-0.5 rounded-full bg-rose-50 text-rose-700 border border-rose-200">
                          Recording failed
                        </span>
                      ) : isConsentDeclined ? (
                        <span className="text-[10px] font-bold px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-600 border border-slate-200">
                          Consent declined
                        </span>
                      ) : (
                        <span className="text-[10px] font-semibold px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-500 border border-slate-200">
                          No recording
                        </span>
                      )}
                    </div>

                    {isFailed && call.recording_error && (
                      <p className="text-[11px] text-rose-600 break-words">{call.recording_error}</p>
                    )}

                    {/* Intended Recipients (Patient & Caretaker) with Masked Numbers + Per-Item Statuses */}
                    <div className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      {(call.whatsapp_recipients || []).map((recp) => (
                        <div
                          key={recp.role}
                          className={`rounded-xl border px-3 py-2 text-xs space-y-1 min-w-0 ${
                            recp.eligible ? 'bg-slate-50 border-slate-200' : 'bg-amber-50/60 border-amber-200'
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-1.5">
                            <span className="font-bold text-slate-800 break-words">
                              {recp.relationship}: {recp.name}
                            </span>
                            <span className="text-[10px] font-mono text-slate-600 shrink-0">
                              {recp.masked_number || 'No number'}
                            </span>
                          </div>
                          {!recp.eligible && recp.issue_reason ? (
                            <p className="text-[10px] text-amber-800 flex items-start gap-1 break-words">
                              <AlertCircle className="w-3 h-3 shrink-0 mt-0.5" />
                              <span>{recp.issue_reason}</span>
                            </p>
                          ) : (
                            <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                              {renderDeliveryChip('Audio', recp.audio_status)}
                              {renderDeliveryChip('Text', recp.text_status)}
                            </div>
                          )}
                          {(recp.audio_error || recp.text_error) && (
                            <p className="text-[10px] text-rose-600 break-words">
                              {[recp.audio_error ? `Audio: ${recp.audio_error}` : null, recp.text_error ? `Text: ${recp.text_error}` : null]
                                .filter(Boolean)
                                .join(' | ')}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>

                    {/* Timestamped Call Transcript Beside Playback (Preserving Voice vs Typed Origin) */}
                    {call.transcript_turns && call.transcript_turns.length > 0 && (
                      <div className="pt-2 border-t border-slate-100 space-y-1.5">
                        <p className="text-[11px] font-bold text-slate-700 flex items-center gap-1.5">
                          <span>Timestamped Call Transcript</span>
                          {call.transcript_turns.some((t) => t.input_method === 'typed') && (
                            <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200">
                              Contains Typed Replies
                            </span>
                          )}
                        </p>
                        <div className="max-h-40 overflow-y-auto space-y-1.5 pr-1">
                          {call.transcript_turns.map((turn, idx) => {
                            const mins = Math.floor((turn.offset_seconds || 0) / 60).toString().padStart(2, '0');
                            const secs = Math.floor((turn.offset_seconds || 0) % 60).toString().padStart(2, '0');
                            const isTyped = turn.input_method === 'typed';
                            return (
                              <div key={`${call.session_id}-turn-${idx}`} className="text-[11px] bg-slate-50 border border-slate-200/80 rounded-lg px-2.5 py-1.5 space-y-1">
                                <div className="flex items-start justify-between gap-2 text-slate-700">
                                  <span>
                                    <strong className="font-mono text-[10px] text-indigo-700 mr-1.5">[{mins}:{secs}]</strong>
                                    <strong className="text-slate-800">AI:</strong> {turn.agent_prompt}
                                  </span>
                                </div>
                                {turn.patient_reply && (
                                  <div className="flex flex-wrap items-center gap-1.5 pl-1 border-l-2 border-indigo-200">
                                    <span className="text-slate-900 font-medium">
                                      <strong>Patient:</strong> {turn.patient_reply}
                                    </span>
                                    <span
                                      className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border ${
                                        isTyped
                                          ? 'bg-amber-50 text-amber-800 border-amber-200'
                                          : 'bg-emerald-50 text-emerald-700 border-emerald-200'
                                      }`}
                                    >
                                      {isTyped ? 'Typed by patient' : 'Recorded voice (mic)'}
                                    </span>
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Actions: Play Recording + Automated Send to Patient and Caretaker */}
                  <div className="flex flex-col sm:flex-row sm:flex-wrap items-stretch sm:items-center gap-2.5 shrink-0">
                    {call.recording_ready ? (
                      <AuthenticatedAudioPlayer
                        compact
                        token={token}
                        recordingId={call.recording_id}
                        sessionId={call.session_id}
                        buttonLabel="Play recording"
                      />
                    ) : (
                      <button
                        type="button"
                        disabled
                        className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-100 text-slate-400 border border-slate-200 text-xs font-semibold cursor-not-allowed w-full sm:w-auto"
                      >
                        <Play className="w-3.5 h-3.5" />
                        <span>{isProcessing ? 'Processing recording...' : 'Play recording'}</span>
                      </button>
                    )}

                    {(() => {
                      const hasAnyFailure = (call.whatsapp_recipients || []).some(
                        (r) => r.eligible && (r.audio_status === 'FAILED' || r.text_status === 'FAILED')
                      );
                      const isAlreadySentNotFailed =
                        (call.whatsapp_recipients || []).some((r) => r.eligible) &&
                        !call.has_pending_or_failed;

                      const buttonText =
                        sharingSessionId === call.session_id
                          ? 'Sending...'
                          : call.all_delivered
                          ? 'Delivered via WhatsApp'
                          : isAlreadySentNotFailed
                          ? 'Sent (Awaiting Delivery)'
                          : hasAnyFailure
                          ? 'Retry missing items · Send recording to patient and caretaker'
                          : 'Send recording to patient and caretaker';

                      const disabledReason = !call.recording_ready
                        ? 'Recording must be ready before sending.'
                        : !call.whatsapp_configured
                        ? (call.whatsapp_setup_message || `${activeWaProviderLabel} delivery is not ready.`)
                        : isAlreadySentNotFailed
                        ? 'All eligible WhatsApp messages already sent.'
                        : !call.can_send_whatsapp
                        ? 'No eligible WhatsApp recipients with valid international numbers and consent.'
                        : `Automatically send recording audio & details via ${activeWaProviderLabel} for ${call.patient_name}`;

                      return (
                        <button
                          type="button"
                          disabled={!call.can_send_whatsapp || sharingSessionId === call.session_id}
                          onClick={() => handleSendWhatsAppRecording(call)}
                          title={disabledReason}
                          className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:bg-slate-200 disabled:text-slate-500 text-white text-xs font-semibold transition-colors cursor-pointer disabled:cursor-not-allowed w-full sm:w-auto text-center"
                        >
                          <MessageCircle className="w-3.5 h-3.5 shrink-0" />
                          <span>{buttonText}</span>
                        </button>
                      );
                    })()}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Phase 6: Recent Patient Feedback Section */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <MessageSquare className="w-4 h-4 text-indigo-600" />
            <h2 className="text-sm font-bold text-slate-900">Recent Patient Experience & Recovery Feedback</h2>
          </div>
          <span className="text-xs text-slate-400 font-medium">Submitted via Patient Portal</span>
        </div>

        {metrics?.recent_feedback && metrics.recent_feedback.length > 0 ? (
          <div className="divide-y divide-slate-100">
            {metrics.recent_feedback.map((fb) => (
              <div key={fb.id} className="p-4 hover:bg-slate-50/70 transition-colors flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <div className="flex items-center text-amber-500">
                      {[...Array(5)].map((_, i) => (
                        <Star
                          key={i}
                          className={`w-3.5 h-3.5 ${
                            i < fb.rating ? 'fill-amber-400 text-amber-400' : 'text-slate-200'
                          }`}
                        />
                      ))}
                    </div>
                    <span className="text-xs font-bold text-slate-700 bg-slate-100 px-2 py-0.5 rounded">
                      {fb.category}
                    </span>
                    <span className="text-[11px] text-slate-400 font-mono">Patient: {fb.patient_id}</span>
                  </div>
                  <p className="text-xs text-slate-700 italic">"{fb.comments || 'No written comment provided.'}"</p>
                </div>
                <div className="text-right shrink-0">
                  <span className="text-[11px] text-slate-400 font-mono">
                    {new Date(fb.created_at).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' })}
                  </span>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="p-6 text-center text-slate-400 text-xs">
            No patient feedback submissions recorded yet. Submissions from the Patient Portal will appear here.
          </div>
        )}
      </div>

    </div>
  );
};
