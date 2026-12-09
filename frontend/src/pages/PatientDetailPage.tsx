import React, { useState, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { apiClient } from '../api/client';
import { Patient, SymptomCheckin, VitalReading, CallSession, Alert, DailyProgressScore, WhatsAppAutomatedSendResponse } from '../types';
import { StatusBadge } from '../components/StatusBadge';
import { PrescriptionVerificationModal } from '../components/PrescriptionVerificationModal';
import { MonitoringPlanModal } from '../components/MonitoringPlanModal';
import { AuthenticatedAudioPlayer } from '../components/AuthenticatedAudioPlayer';
import {
  ArrowLeft,
  User,
  Heart,
  Pill,
  Activity,
  PhoneCall,
  AlertTriangle,
  Clock,
  ShieldCheck,
  PauseCircle,
  PlayCircle,
  RotateCcw,
  CheckCircle2,
  Calendar,
  Volume2,
  FileText,
  Sparkles,
  MessageSquare,
  MessageCircle,
  Edit2,
  Star,
  Upload
} from 'lucide-react';

export const PatientDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const patientId = id || '';
  const { token, currentUser } = useAuth();
  const navigate = useNavigate();

  const [activeTab, setActiveTab] = useState<'overview' | 'vitals' | 'symptoms' | 'meds' | 'calls' | 'alerts' | 'prescriptions' | 'monitoring' | 'comms' | 'feedback'>('overview');
  const [patient, setPatient] = useState<Patient | null>(null);
  const [vitals, setVitals] = useState<VitalReading[]>([]);
  const [symptoms, setSymptoms] = useState<SymptomCheckin[]>([]);
  const [calls, setCalls] = useState<CallSession[]>([]);
  const [expandedCallId, setExpandedCallId] = useState<string | null>(null);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [todayScore, setTodayScore] = useState<DailyProgressScore | null>(null);
  const [prescriptions, setPrescriptions] = useState<any[]>([]);
  const [monitoringTasks, setMonitoringTasks] = useState<any[]>([]);
  const [comms, setComms] = useState<any[]>([]);
  const [feedbacks, setFeedbacks] = useState<any[]>([]);
  const [evidenceSummary, setEvidenceSummary] = useState<any | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  // Modals
  const [showVitalModal, setShowVitalModal] = useState(false);
  const [showRxModal, setShowRxModal] = useState(false);
  const [showMonitoringModal, setShowMonitoringModal] = useState(false);
  const [newVitalType, setNewVitalType] = useState('SPO2');
  const [newVitalVal, setNewVitalVal] = useState<number>(97);
  const [newVitalDia, setNewVitalDia] = useState<number>(80);

  // Consent & Lifecycle actions
  const [pauseReason, setPauseReason] = useState('');
  const [showPauseModal, setShowPauseModal] = useState(false);

  // Contact edit & WhatsApp sharing
  const [editingContact, setEditingContact] = useState(false);
  const [editPhone, setEditPhone] = useState('');
  const [editWhatsapp, setEditWhatsapp] = useState('');
  const [savingContact, setSavingContact] = useState(false);
  const [contactError, setContactError] = useState<string | null>(null);
  const [editingCaregiverId, setEditingCaregiverId] = useState<string | null>(null);
  const [editCgWhatsapp, setEditCgWhatsapp] = useState('');
  const [editCgWhatsappOptIn, setEditCgWhatsappOptIn] = useState(false);
  const [savingCaregiver, setSavingCaregiver] = useState(false);
  const [caregiverError, setCaregiverError] = useState<string | null>(null);
  const [waShareBanner, setWaShareBanner] = useState<WhatsAppAutomatedSendResponse | null>(null);
  const [waShareError, setWaShareError] = useState<string | null>(null);

  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    if (!patientId) {
      setIsLoading(false);
      setErrorMessage("No patient ID specified. Please select a patient from the Clinician Dashboard.");
      return;
    }
    setIsLoading(true);
    setErrorMessage(null);

    // 1. Fetch Patient Master Record
    apiClient.getPatient(token, patientId)
      .then((data) => {
        setPatient(data);
        setErrorMessage(null);
      })
      .catch((err) => {
        console.error('Failed to fetch patient:', err.message);
        setPatient(null);
        setErrorMessage(err.message || 'Patient record not found or access restricted by facility multi-tenancy.');
      })
      .finally(() => setIsLoading(false));

    // 2. Fetch Vitals History
    apiClient.getPatientVitals(token, patientId)
      .then((data) => setVitals(data || []))
      .catch(() => setVitals([]));

    // 3. Fetch Symptoms History
    apiClient.getPatientSymptoms(token, patientId)
      .then((data) => setSymptoms(data || []))
      .catch(() => setSymptoms([]));

    // 4. Fetch Calls History
    apiClient.getPatientCalls(token, patientId)
      .then((data) => setCalls(data || []))
      .catch(() => setCalls([]));

    // 5. Fetch Today's Progress Score
    apiClient.getTodayProgressScore(token, patientId)
      .then((score) => setTodayScore(score))
      .catch(() => setTodayScore(null));

    // 6. Fetch Prescriptions & OCR
    apiClient.getPrescriptionsForPatient(token, patientId)
      .then((data) => setPrescriptions(data || []))
      .catch(() => setPrescriptions([]));

    // 7. Fetch Monitoring Tasks
    apiClient.getMonitoringTasks(token, patientId)
      .then((data) => setMonitoringTasks(data || []))
      .catch(() => setMonitoringTasks([]));

    // 8. Fetch Communications
    apiClient.getPatientCommunications(token, patientId)
      .then((data) => setComms(data || []))
      .catch(() => setComms([]));

    // 9. Fetch Feedback
    apiClient.getPatientFeedback(token, patientId)
      .then((data) => setFeedbacks(data || []))
      .catch(() => setFeedbacks([]));

    // 10. Fetch Evidence-Based Factual Summary (Phase 6)
    apiClient.getPatientEvidenceSummary(token, patientId)
      .then((data) => setEvidenceSummary(data))
      .catch(() => setEvidenceSummary(null));

  }, [token, patientId]);

  const handleRecordVital = async () => {
    try {
      const res = await apiClient.recordManualVitals(
        token,
        patientId,
        newVitalType,
        newVitalVal,
        newVitalType === 'BP' ? newVitalDia : undefined,
        newVitalType === 'BP' ? 'mmHg' : '%'
      );
      setVitals((prev) => [res, ...prev]);
      setShowVitalModal(false);
    } catch (err: any) {
      alert(`Error saving vital reading: ${err.message}`);
    }
  };

  const handlePausePatient = async () => {
    try {
      await apiClient.pausePatient(token, patientId, pauseReason || 'Clinical review');
      if (patient) setPatient({ ...patient, status: 'PAUSED' });
      setShowPauseModal(false);
    } catch (err: any) {
      alert(`Error pausing patient: ${err.message}`);
    }
  };

  const handleResumePatient = async () => {
    try {
      await apiClient.resumePatient(token, patientId, 'Recovery continued');
      if (patient) setPatient({ ...patient, status: 'ACTIVE' });
    } catch (err: any) {
      alert(`Error resuming patient: ${err.message}`);
    }
  };

  const handleWithdrawConsent = async () => {
    if (!confirm('Are you sure the patient wishes to withdraw consent? All automated calls will immediately cease (PL-03).')) return;
    try {
      await apiClient.withdrawConsent(token, patientId, 'FULL', 'Patient voice withdrawal request');
      if (patient) setPatient({ ...patient, status: 'CONSENT_WITHDRAWN' });
    } catch (err: any) {
      alert(`Error withdrawing consent: ${err.message}`);
    }
  };

  if (isLoading) {
    return (
      <div className="p-12 text-center text-slate-500 font-medium flex items-center justify-center gap-2">
        <div className="w-5 h-5 border-2 border-indigo-600 border-t-transparent rounded-full animate-spin" />
        <span>Loading Patient 360 Record from Database...</span>
      </div>
    );
  }

  if (!patient) {
    return (
      <div className="p-12 text-center bg-white rounded-2xl border border-slate-200 shadow-xs max-w-md mx-auto my-12 space-y-3">
        <p className="font-bold text-slate-800 text-base">Patient Record Not Found</p>
        <p className="text-xs text-slate-500">{errorMessage || 'The requested patient does not exist or access is restricted by facility multi-tenancy.'}</p>
        <button
          onClick={() => navigate('/')}
          className="px-4 py-2 bg-indigo-600 text-white font-semibold text-xs rounded-xl shadow-xs hover:bg-indigo-700 transition-colors"
        >
          Return to Dashboard
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      
      {/* Back button & Patient Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div className="flex items-center space-x-4">
          <button
            onClick={() => navigate('/patients')}
            className="p-2 hover:bg-slate-200/80 bg-white rounded-xl border border-slate-200 transition-colors shadow-xs"
          >
            <ArrowLeft className="w-5 h-5 text-slate-600" />
          </button>
          <div>
            <div className="flex items-center space-x-3">
              <h1 className="text-2xl font-bold text-slate-900 tracking-tight">
                {patient.first_name} {patient.last_name}
              </h1>
              <StatusBadge status={patient.status} />
              <span className="text-xs bg-slate-100 text-slate-700 font-mono px-2 py-0.5 rounded-md">
                {patient.id}
              </span>
            </div>
            <p className="text-xs text-slate-500 mt-1">
              Diagnosis: <strong className="text-slate-800">{patient.diagnosis}</strong> · Discharge: {patient.discharge_date} · Doctor: {patient.treating_doctor_name || 'Attending Physician'}
            </p>
          </div>
        </div>

        {/* Action Buttons */}
        <div className="flex items-center space-x-2">
          {patient.status === 'ACTIVE' ? (
            <button
              onClick={() => setShowPauseModal(true)}
              className="bg-amber-50 hover:bg-amber-100 text-amber-800 border border-amber-200 text-xs font-semibold px-3 py-2 rounded-xl flex items-center space-x-1.5 transition-colors"
            >
              <PauseCircle className="w-4 h-4" />
              <span>Pause Programme</span>
            </button>
          ) : patient.status === 'PAUSED' ? (
            <button
              onClick={handleResumePatient}
              className="bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-3 py-2 rounded-xl flex items-center space-x-1.5 transition-colors"
            >
              <PlayCircle className="w-4 h-4" />
              <span>Resume Programme</span>
            </button>
          ) : null}

          {patient.status !== 'CONSENT_WITHDRAWN' && (
            <button
              onClick={handleWithdrawConsent}
              className="bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 text-xs font-semibold px-3 py-2 rounded-xl transition-colors"
            >
              Withdraw Consent
            </button>
          )}

          <button
            onClick={() => setShowRxModal(true)}
            className="bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-3 py-2 rounded-xl flex items-center space-x-1.5 transition-colors shadow-xs"
            title="Upload and verify discharge prescriptions"
          >
            <FileText className="w-4 h-4" />
            <span>Prescription Management</span>
          </button>

          <button
            onClick={() => setShowMonitoringModal(true)}
            className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3 py-2 rounded-xl flex items-center space-x-1.5 transition-colors shadow-xs"
          >
            <Calendar className="w-4 h-4" />
            <span>Monitoring Plan</span>
          </button>

          <button
            onClick={() => setShowVitalModal(true)}
            className="bg-slate-800 hover:bg-slate-900 text-white text-xs font-semibold px-3 py-2 rounded-xl transition-colors shadow-xs"
          >
            + Record Vital
          </button>
        </div>
      </div>

      {/* Daily Progress Score Gauge */}
      {todayScore && (
        <div className="bg-gradient-to-r from-slate-900 to-indigo-950 text-white p-6 rounded-2xl shadow-sm border border-slate-800 flex flex-col md:flex-row items-center justify-between gap-6">
          <div className="space-y-2">
            <div className="flex items-center space-x-2">
              <span className="text-xs uppercase tracking-wider font-semibold text-indigo-400">
                Care Progress Score
              </span>
              <span className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
                todayScore.trend === 'DECLINING' ? 'bg-rose-500/20 text-rose-300 border border-rose-500/30' : 'bg-emerald-500/20 text-emerald-300'
              }`}>
                {todayScore.trend} TREND
              </span>
            </div>
            <p className="text-sm text-slate-300 max-w-xl leading-relaxed">
              "{todayScore.voice_summary_script}"
            </p>
            <p className="text-[11px] text-slate-400">
              Caregiver Summary: <span className="text-indigo-200">{todayScore.caregiver_summary}</span>
            </p>
          </div>

          <div className="flex items-center space-x-6 shrink-0">
            <div className="text-center">
              <div className="text-4xl font-extrabold text-white tracking-tight">
                {Math.round(todayScore.overall_score)}<span className="text-lg text-indigo-400 font-medium">/100</span>
              </div>
              <p className="text-[10px] text-slate-400 uppercase tracking-wider font-semibold mt-0.5">Overall Index</p>
            </div>

            <div className="grid grid-cols-2 gap-2 text-xs border-l border-slate-700/80 pl-6">
              <div>
                <p className="text-slate-400 text-[10px]">Symptoms (30%)</p>
                <p className="font-bold text-slate-200">{todayScore.symptom_score}%</p>
              </div>
              <div>
                <p className="text-slate-400 text-[10px]">Meds (30%)</p>
                <p className="font-bold text-slate-200">{todayScore.medication_score}%</p>
              </div>
              <div>
                <p className="text-slate-400 text-[10px]">Vitals (25%)</p>
                <p className="font-bold text-slate-200">{todayScore.vitals_score}%</p>
              </div>
              <div>
                <p className="text-slate-400 text-[10px]">Lifestyle (15%)</p>
                <p className="font-bold text-slate-200">{todayScore.lifestyle_score}%</p>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Navigation Tabs (DB-03 Patient 360 View) */}
      <div className="border-b border-slate-200">
        <nav className="flex space-x-6 text-xs font-semibold overflow-x-auto scrollbar-none">
          {[
            { id: 'overview', label: 'Patient 360 Overview' },
            { id: 'vitals', label: `Vitals (${vitals.length})` },
            { id: 'symptoms', label: `Symptoms (${symptoms.length})` },
            { id: 'meds', label: 'Care Plan & Meds' },
            { id: 'prescriptions', label: `Prescription Management (${prescriptions.length})` },
            { id: 'monitoring', label: `Monitoring & Tasks (${monitoringTasks.length})` },
            { id: 'calls', label: `Call History (${calls.length})` },
            { id: 'comms', label: `Communications (${comms.length})` },
            { id: 'feedback', label: `Feedback (${feedbacks.length})` },
          ].map((tab) => (
            <button
              key={tab.id}
              onClick={() => setActiveTab(tab.id as any)}
              className={`pb-3 border-b-2 whitespace-nowrap transition-all ${
                activeTab === tab.id
                  ? 'border-indigo-600 text-indigo-600 font-bold'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </nav>
      </div>

      {/* Tab 1: Overview */}
      {activeTab === 'overview' && (
        <div className="space-y-6">
          {/* Phase 6: Evidence-Based Factual Recovery Summary Card */}
          {evidenceSummary && (
            <div className="bg-gradient-to-r from-slate-900 via-indigo-950 to-slate-900 text-white rounded-2xl p-6 shadow-md border border-slate-800">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-3">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-5 h-5 text-indigo-400 shrink-0" />
                  <span className="font-bold text-sm tracking-tight text-white">
                    Clinical Recovery Summary
                  </span>
                </div>
                <span className="text-[11px] font-mono text-indigo-300 bg-white/10 px-2.5 py-1 rounded-md border border-white/10">
                  {evidenceSummary.period_covered}
                </span>
              </div>
              <p className="text-xs text-slate-200 leading-relaxed font-medium">
                {evidenceSummary.factual_summary}
              </p>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-4 pt-4 border-t border-white/10 text-xs">
                <div>
                  <span className="text-[10px] text-slate-400 uppercase font-semibold">Patient Adherence</span>
                  <p className="font-extrabold text-emerald-400 text-base">{evidenceSummary.metrics.adherence_percentage}%</p>
                </div>
                <div>
                  <span className="text-[10px] text-slate-400 uppercase font-semibold">Doses Taken / Missed</span>
                  <p className="font-bold text-slate-200">{evidenceSummary.metrics.taken_doses} taken / {evidenceSummary.metrics.missed_doses} missed</p>
                </div>
                <div>
                  <span className="text-[10px] text-slate-400 uppercase font-semibold">Check-ins Completed</span>
                  <p className="font-bold text-slate-200">{evidenceSummary.metrics.checkins_total} recorded</p>
                </div>
                <div>
                  <span className="text-[10px] text-slate-400 uppercase font-semibold">Safety Alerts</span>
                  <p className="font-bold text-slate-200">{evidenceSummary.metrics.resolved_alerts} resolved ({evidenceSummary.metrics.unresolved_alerts} open)</p>
                </div>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          
          {/* Demographics & Caregiver Card */}
          <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-sm text-slate-900 flex items-center space-x-2">
                <User className="w-4 h-4 text-indigo-600" />
                <span>Demographics & Contact</span>
              </h3>
              <button
                type="button"
                onClick={() => {
                  setEditPhone(patient.phone || '');
                  setEditWhatsapp(patient.whatsapp_number || '');
                  setContactError(null);
                  setEditingContact(!editingContact);
                }}
                className="text-[11px] font-semibold text-indigo-600 hover:text-indigo-800 inline-flex items-center gap-1"
              >
                <Edit2 className="w-3 h-3" />
                <span>{editingContact ? 'Cancel' : 'Edit Contact'}</span>
              </button>
            </div>
            {editingContact && (
              <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-2 text-xs">
                <div>
                  <label className="font-semibold text-slate-700 block mb-0.5">Primary Phone (International e.g. +91...)</label>
                  <input
                    type="tel"
                    value={editPhone}
                    onChange={(e) => setEditPhone(e.target.value)}
                    placeholder="Enter number with country code"
                    className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-700 block mb-0.5">Patient WhatsApp Number (Optional override, with country code)</label>
                  <input
                    type="tel"
                    value={editWhatsapp}
                    onChange={(e) => setEditWhatsapp(e.target.value)}
                    placeholder="Enter number with country code"
                    className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white"
                  />
                </div>
                {contactError && <p className="text-[11px] text-rose-600">{contactError}</p>}
                <button
                  type="button"
                  disabled={savingContact || !editPhone.trim()}
                  onClick={async () => {
                    if (!token) return;
                    setSavingContact(true);
                    setContactError(null);
                    try {
                      const updated = await apiClient.updatePatientProfile(token, patient.id, {
                        phone: editPhone.trim(),
                        whatsapp_number: editWhatsapp.trim() || undefined,
                      });
                      setPatient(updated);
                      setEditingContact(false);
                    } catch (err: any) {
                      setContactError(err?.message || 'Failed to update contact numbers.');
                    } finally {
                      setSavingContact(false);
                    }
                  }}
                  className="bg-indigo-600 hover:bg-indigo-700 disabled:bg-slate-300 text-white font-semibold px-3 py-1.5 rounded-lg text-xs"
                >
                  {savingContact ? 'Saving...' : 'Save Contact Numbers'}
                </button>
              </div>
            )}
            <div className="space-y-2 text-xs">
              <div className="flex justify-between py-1 border-b border-slate-100">
                <span className="text-slate-500">Full Name</span>
                <span className="font-semibold text-slate-800">{patient.first_name} {patient.last_name}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-100">
                <span className="text-slate-500">Gender / DOB</span>
                <span className="font-semibold text-slate-800">{patient.gender} · {patient.dob}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-100">
                <span className="text-slate-500">Primary Phone</span>
                <span className="font-semibold text-slate-800">{patient.phone}</span>
              </div>
              {patient.whatsapp_number && (
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <span className="text-slate-500">WhatsApp Number</span>
                  <span className="font-semibold text-emerald-700">{patient.whatsapp_number}</span>
                </div>
              )}
              <div className="flex justify-between py-1 border-b border-slate-100">
                <span className="text-slate-500">Preferred Language</span>
                <span className="font-bold text-indigo-700 uppercase">{patient.preferred_language}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-100">
                <span className="text-slate-500">Call Window</span>
                <span className="font-semibold text-slate-800">{patient.call_window_start} - {patient.call_window_end}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-100">
                <span className="text-slate-500">DND Quiet Hours</span>
                <span className="font-semibold text-slate-800">{patient.dnd_start} - {patient.dnd_end}</span>
              </div>
            </div>

            {/* Caregivers */}
            <div className="pt-3 border-t border-slate-100 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="font-semibold text-xs text-slate-800">Designated Caregivers</h4>
                <span
                  className={`text-[10px] px-2 py-0.5 rounded-full font-semibold border ${
                    patient.consent?.caregiver_disclosure
                      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                      : 'bg-amber-50 text-amber-800 border-amber-200'
                  }`}
                  title="Controlled by the patient's own disclosure consent"
                >
                  Patient Share Permission: {patient.consent?.caregiver_disclosure ? 'Granted' : 'Not granted'}
                </span>
              </div>

              {patient.caregivers && patient.caregivers.length > 0 ? (
                <div className="space-y-2.5">
                  {patient.caregivers.map((cg) => {
                    const hasWaOptIn = (cg.consented_channels || []).some(
                      (ch) => String(ch).toUpperCase() === 'WHATSAPP'
                    );
                    const isEditingCg = editingCaregiverId === cg.id;

                    return (
                      <div key={cg.id} className="p-3 bg-slate-50 rounded-xl border border-slate-200 text-xs space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <span className="font-bold text-slate-800 block">
                              {cg.name} ({cg.relationship})
                            </span>
                            <p className="text-slate-500 text-[11px] mt-0.5">
                              Phone: {cg.phone}{cg.email ? ` · ${cg.email}` : ''}
                            </p>
                            <p className="text-slate-600 text-[11px] mt-0.5">
                              WhatsApp:{' '}
                              <span className="font-semibold text-slate-800">
                                {cg.whatsapp_number || 'Not set'}
                              </span>
                            </p>
                          </div>

                          <div className="flex flex-col items-end gap-1 shrink-0">
                            <span className={`text-[10px] px-1.5 py-0.5 rounded-sm font-semibold ${cg.is_authorized ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-200 text-slate-700'}`}>
                              {cg.is_authorized ? 'Authorized' : 'Unauthorized'}
                            </span>
                            <span className={`text-[10px] px-1.5 py-0.5 rounded-sm font-semibold ${hasWaOptIn ? 'bg-sky-100 text-sky-800' : 'bg-amber-100 text-amber-800'}`}>
                              {hasWaOptIn ? 'WhatsApp Opted In' : 'WhatsApp Not Opted In'}
                            </span>
                          </div>
                        </div>

                        <div className="flex items-center justify-between pt-1 border-t border-slate-200/70">
                          <span className="text-[10px] text-slate-400">
                            Separate from patient share permission
                          </span>
                          <button
                            type="button"
                            onClick={() => {
                              if (isEditingCg) {
                                setEditingCaregiverId(null);
                                setCaregiverError(null);
                              } else {
                                setEditingCaregiverId(cg.id);
                                setEditCgWhatsapp(cg.whatsapp_number || '');
                                setEditCgWhatsappOptIn(hasWaOptIn);
                                setCaregiverError(null);
                              }
                            }}
                            className="text-[11px] font-semibold text-indigo-600 hover:text-indigo-800 inline-flex items-center gap-1"
                          >
                            <Edit2 className="w-3 h-3" />
                            <span>{isEditingCg ? 'Cancel' : 'Edit WhatsApp & Opt-In'}</span>
                          </button>
                        </div>

                        {isEditingCg && (
                          <div className="p-2.5 rounded-lg bg-white border border-slate-200 space-y-2.5">
                            <div>
                              <label className="font-semibold text-slate-700 block mb-0.5">
                                Caretaker WhatsApp Number (with country code)
                              </label>
                              <input
                                type="tel"
                                value={editCgWhatsapp}
                                onChange={(e) => setEditCgWhatsapp(e.target.value)}
                                placeholder="Enter number with country code"
                                className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white text-xs"
                              />
                            </div>

                            <label className="flex items-start gap-2 cursor-pointer select-none">
                              <input
                                type="checkbox"
                                checked={editCgWhatsappOptIn}
                                onChange={(e) => setEditCgWhatsappOptIn(e.target.checked)}
                                className="mt-0.5 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                              />
                              <span className="text-[11px] text-slate-700 leading-snug">
                                <strong>Caretaker explicitly opted in to WhatsApp notifications</strong>
                                <span className="block text-[10px] text-slate-500">
                                  Default unchecked. Separate from patient permission to share with caretaker.
                                </span>
                              </span>
                            </label>

                            {caregiverError && <p className="text-[11px] text-rose-600">{caregiverError}</p>}

                            <button
                              type="button"
                              disabled={savingCaregiver}
                              onClick={async () => {
                                if (!token) return;
                                setSavingCaregiver(true);
                                setCaregiverError(null);
                                try {
                                  const updatedCg = await apiClient.updateCaregiver(token, patient.id, cg.id, {
                                    whatsapp_number: editCgWhatsapp.trim(),
                                    whatsapp_opt_in: editCgWhatsappOptIn,
                                  });
                                  setPatient((prev) =>
                                    prev
                                      ? {
                                          ...prev,
                                          caregivers: (prev.caregivers || []).map((item) =>
                                            item.id === updatedCg.id ? updatedCg : item
                                          ),
                                        }
                                      : prev
                                  );
                                  setEditingCaregiverId(null);
                                } catch (err: any) {
                                  setCaregiverError(err?.message || 'Failed to update caretaker settings.');
                                } finally {
                                  setSavingCaregiver(false);
                                }
                              }}
                              className="bg-indigo-600 hover:bg-indigo-700 disabled:bg-slate-300 text-white font-semibold px-3 py-1.5 rounded-lg text-xs"
                            >
                              {savingCaregiver ? 'Saving...' : 'Save Caretaker Settings'}
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="text-xs text-slate-400">No designated caregivers recorded.</p>
              )}
            </div>
          </div>

          {/* Vitals Summary & Thresholds Card */}
          <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-sm text-slate-900 flex items-center space-x-2">
                <Heart className="w-4 h-4 text-rose-500" />
                <span>Latest Vitals & Bounds</span>
              </h3>
              <button
                onClick={() => setActiveTab('vitals')}
                className="text-indigo-600 text-xs font-semibold hover:underline"
              >
                View History →
              </button>
            </div>

            <div className="space-y-3">
              {vitals.slice(0, 3).map((v) => (
                <div key={v.id} className="p-3 rounded-xl border border-slate-200 flex items-center justify-between">
                  <div>
                    <p className="font-bold text-xs text-slate-800">
                      {v.vital_type.replace('_SYSTOLIC', '')}: {v.value} {v.secondary_value ? `/${v.secondary_value}` : ''} {v.unit}
                    </p>
                    <p className="text-[10px] text-slate-400">
                      {new Date(v.recorded_at).toLocaleDateString()} {new Date(v.recorded_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                    </p>
                  </div>
                  <StatusBadge status={v.status} size="sm" />
                </div>
              ))}
            </div>

            <div className="p-3 bg-indigo-50/60 rounded-xl border border-indigo-100 text-xs space-y-1 text-indigo-900">
              <p className="font-bold">Clinician Rules Active:</p>
              <p className="text-[11px] leading-relaxed">
                • SpO2 Critical Breach: &lt; 88% (15-min SLA)<br />
                • Systolic Warning: &gt; 140 mmHg, Critical: &gt; 180 mmHg
              </p>
            </div>
          </div>

          {/* Active Medications & Adherence Card */}
          <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs space-y-4">
            <h3 className="font-bold text-sm text-slate-900 flex items-center space-x-2">
              <Pill className="w-4 h-4 text-emerald-600" />
              <span>Active Care Plan Medications</span>
            </h3>

            <div className="space-y-2 text-xs">
              {patient.care_plan?.medications && patient.care_plan.medications.length > 0 ? (
                patient.care_plan.medications.map((m) => (
                  <div key={m.id || m.medicine_name} className="p-3 bg-slate-50 rounded-xl border border-slate-200 space-y-1">
                    <div className="flex justify-between items-center">
                      <span className="font-bold text-slate-900">{m.medicine_name} {m.dosage}</span>
                      <span className="text-[10px] bg-slate-200 text-slate-700 px-1.5 py-0.5 rounded-sm font-medium">
                        {(m.frequency || '').replace('_', ' ')}
                      </span>
                    </div>
                    <p className="text-slate-500 text-[11px]">{m.instructions}</p>
                  </div>
                ))
              ) : (
                <div className="p-4 text-center text-slate-400 text-xs bg-slate-50 rounded-xl border border-dashed border-slate-200">
                  No active medication schedule configured for this recovery period.
                </div>
              )}
            </div>

            {/* Guardrail Note */}
            <div className="p-3 bg-slate-100 rounded-xl text-[11px] text-slate-600">
              <p className="font-semibold text-slate-800">Prescription Safety Guardrail:</p>
              <p className="mt-0.5">The conversational AI cannot alter doses or determine medications. Any patient inquiries are routed to treating physician.</p>
            </div>
          </div>

        </div>
        </div>
      )}

      {/* Tab 2: Vitals History */}
      {activeTab === 'vitals' && (
        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs overflow-hidden">
          <div className="p-4 border-b border-slate-200 flex justify-between items-center">
            <h3 className="font-bold text-sm text-slate-900">Recorded Vitals History</h3>
            <button
              onClick={() => setShowVitalModal(true)}
              className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3 py-1.5 rounded-lg transition-colors"
            >
              + Record Reading
            </button>
          </div>
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 uppercase tracking-wider font-semibold">
              <tr>
                <th className="px-4 py-3">Timestamp</th>
                <th className="px-4 py-3">Vital Type</th>
                <th className="px-4 py-3">Value</th>
                <th className="px-4 py-3">Plausibility & SLA Status</th>
                <th className="px-4 py-3">Voice Confirmed</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {vitals.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-8 text-center text-slate-400">
                    No vital readings recorded yet for this patient.
                  </td>
                </tr>
              ) : (
                vitals.map((v) => (
                  <tr key={v.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3 font-medium text-slate-700">
                      {new Date(v.recorded_at).toLocaleString()}
                    </td>
                    <td className="px-4 py-3 font-bold text-slate-900">{v.vital_type}</td>
                    <td className="px-4 py-3 font-bold text-slate-800">
                      {v.value} {v.secondary_value ? `/${v.secondary_value}` : ''} {v.unit}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={v.status} size="sm" />
                    </td>
                    <td className="px-4 py-3">
                      {v.voice_confirmed ? (
                        <span className="text-emerald-600 font-semibold flex items-center">
                          <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
                          Confirmed via Voice
                        </span>
                      ) : (
                        <span className="text-slate-400">Manual Entry</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Tab 3: Symptoms */}
      {activeTab === 'symptoms' && (
        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs overflow-hidden">
          <div className="p-4 border-b border-slate-200">
            <h3 className="font-bold text-sm text-slate-900">Standardized Symptom Check-ins</h3>
            <p className="text-xs text-slate-500">Morning & evening symptom trajectory tracking, pain score 0-10, breathlessness deterioration.</p>
          </div>
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 uppercase tracking-wider font-semibold">
              <tr>
                <th className="px-4 py-3">Recorded Time</th>
                <th className="px-4 py-3">Check-in Type</th>
                <th className="px-4 py-3">Pain (0-10)</th>
                <th className="px-4 py-3">Breathlessness</th>
                <th className="px-4 py-3">Fever / Wound</th>
                <th className="px-4 py-3">Trajectory vs Yesterday</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {symptoms.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-slate-400">
                    No symptom check-ins recorded yet for this patient.
                  </td>
                </tr>
              ) : (
                symptoms.map((s) => (
                  <tr key={s.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3 font-medium text-slate-700">
                      {new Date(s.recorded_at).toLocaleString()}
                    </td>
                    <td className="px-4 py-3 font-bold text-slate-800">{s.checkin_type}</td>
                    <td className="px-4 py-3">
                      <span className={`font-bold ${s.pain_level >= 8 ? 'text-rose-600' : 'text-slate-800'}`}>
                        {s.pain_level}/10
                      </span>
                    </td>
                    <td className="px-4 py-3 capitalize font-medium text-slate-700">{s.breathlessness}</td>
                    <td className="px-4 py-3 text-slate-600">{s.fever} / {s.wound_status}</td>
                    <td className="px-4 py-3">
                      {s.comparison_with_yesterday && s.comparison_with_yesterday.pain === 'worsened' ? (
                        <span className="text-rose-600 font-semibold">Worsened Pain</span>
                      ) : (
                        <span className="text-emerald-600 font-medium">Stable</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Tab 4: Care Plan & Medications */}
      {activeTab === 'meds' && (
        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs p-6 space-y-6">
          <div>
            <h3 className="font-bold text-base text-slate-900">Prescription Schedule & Targets</h3>
            <p className="text-xs text-slate-500 mt-1">Configured discharge care plan enforced by deterministic verification.</p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {patient.care_plan?.medications && patient.care_plan.medications.length > 0 ? (
              patient.care_plan.medications.map((m) => (
                <div key={m.id || m.medicine_name} className="p-4 rounded-xl border border-slate-200 space-y-2 bg-slate-50/50">
                  <div className="flex justify-between items-center">
                    <h4 className="font-bold text-sm text-slate-900">{m.medicine_name}</h4>
                    <span className="bg-indigo-50 text-indigo-700 font-bold px-2 py-0.5 rounded-sm text-xs">
                      {m.dosage}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600">{m.instructions}</p>
                  <div className="flex items-center space-x-4 text-[11px] text-slate-500 pt-1">
                    <span>Frequency: {m.frequency}</span>
                    <span>Times: {Array.isArray(m.dose_times) ? m.dose_times.join(', ') : m.dose_times}</span>
                  </div>
                </div>
              ))
            ) : (
              <div className="col-span-2 p-6 text-center text-slate-400 text-xs bg-slate-50 rounded-xl border border-dashed border-slate-200">
                No active prescription schedule configured in this care plan.
              </div>
            )}
          </div>

          <div className="p-4 bg-slate-100 rounded-xl space-y-2">
            <h4 className="font-bold text-xs text-slate-800">Lifestyle & Recovery Targets</h4>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-xs">
              <div>
                <p className="text-slate-500 text-[11px]">Hydration Goal</p>
                <p className="font-bold text-slate-800">
                  {patient.care_plan?.hydration_target_glasses != null
                    ? `${patient.care_plan.hydration_target_glasses} glasses / day`
                    : 'Not set'}
                </p>
              </div>
              <div>
                <p className="text-slate-500 text-[11px]">Hydration Interval</p>
                <p className="font-bold text-slate-800">
                  {patient.care_plan?.hydration_interval_hours != null
                    ? `Every ${patient.care_plan.hydration_interval_hours} hours`
                    : 'Not set'}
                </p>
              </div>
              <div>
                <p className="text-slate-500 text-[11px]">Walking Target</p>
                <p className="font-bold text-slate-800">
                  {patient.care_plan?.activity_target_minutes != null
                    ? `${patient.care_plan.activity_target_minutes} mins / day`
                    : 'Not set'}
                </p>
              </div>
              <div>
                <p className="text-slate-500 text-[11px]">Diet Instructions</p>
                <p className="font-bold text-slate-800">{patient.care_plan?.diet_instructions || 'Not set'}</p>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Tab 5: Calls History */}
      {activeTab === 'calls' && (
        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs overflow-hidden">
          <div className="p-4 border-b border-slate-200">
            <h3 className="font-bold text-sm text-slate-900">Telephone Call Sessions</h3>
            <p className="text-xs text-slate-500">Structured telephony records, saved recordings, and WhatsApp patient sharing.</p>
          </div>
          {waShareBanner && (
            <div className="mx-4 mt-3 p-3 rounded-xl bg-sky-50 border border-sky-200 text-xs text-sky-900 space-y-1">
              <p className="font-bold">
                {waShareBanner.already_sent
                  ? 'WhatsApp messages already sent (duplicates prevented).'
                  : `WhatsApp dispatch status: ${waShareBanner.overall_status.replace(/_/g, ' ')}`}
              </p>
              <div className="flex flex-wrap gap-2">
                {waShareBanner.recipients.map((r) => (
                  <span key={r.role} className="bg-white/80 px-2 py-0.5 rounded border border-slate-200 text-[11px]">
                    {r.relationship} ({r.masked_number || 'N/A'}): Audio {r.audio_status}, Text {r.text_status}
                  </span>
                ))}
              </div>
            </div>
          )}
          {waShareError && (
            <div className="mx-4 mt-3 p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700">
              {waShareError}
            </div>
          )}
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 uppercase tracking-wider font-semibold">
              <tr>
                <th className="px-4 py-3">Call Time</th>
                <th className="px-4 py-3">Direction & Type</th>
                <th className="px-4 py-3">Language</th>
                <th className="px-4 py-3">Duration</th>
                <th className="px-4 py-3">Disposition</th>
                <th className="px-4 py-3">Audio Recording</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3 text-right">Actions & Transcripts</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {calls.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-8 text-center text-slate-400">
                    No telephone check-in calls recorded yet for this patient.
                  </td>
                </tr>
              ) : (
                calls.map((c) => {
                  const recStatus = c.recording?.status || c.recording_status || (c.audio_url ? 'READY' : 'NONE');
                  const recReady = recStatus === 'READY' || Boolean(c.audio_url);
                  return (
                  <React.Fragment key={c.id}>
                    <tr className="hover:bg-slate-50 transition-colors">
                      <td className="px-4 py-3 font-medium text-slate-700">
                        {new Date((c as any).start_time || (c as any).created_at || Date.now()).toLocaleString()}
                      </td>
                      <td className="px-4 py-3 font-bold text-slate-800">{c.direction} · {c.call_type}</td>
                      <td className="px-4 py-3 uppercase font-semibold text-indigo-700">{c.language_used}</td>
                      <td className="px-4 py-3 text-slate-600">{c.duration_seconds}s</td>
                      <td className="px-4 py-3 font-semibold text-slate-800">{c.disposition || 'IN_PROGRESS'}</td>
                      <td className="px-4 py-3">
                        {recReady ? (
                          <AuthenticatedAudioPlayer
                            compact
                            token={token}
                            recordingId={c.recording?.id}
                            sessionId={c.id}
                            buttonLabel="Play recording"
                          />
                        ) : recStatus === 'PROCESSING' || recStatus === 'RECORDING' ? (
                          <span className="text-[10px] font-semibold text-amber-700 bg-amber-50 px-2 py-0.5 rounded-full border border-amber-200 animate-pulse">
                            Processing recording
                          </span>
                        ) : recStatus === 'FAILED' ? (
                          <span className="text-[10px] font-semibold text-rose-700 bg-rose-50 px-2 py-0.5 rounded-full border border-rose-200">
                            Recording failed
                          </span>
                        ) : recStatus === 'CONSENT_DECLINED' ? (
                          <span className="text-[10px] font-semibold text-slate-500 italic">Consent declined</span>
                        ) : (
                          <span className="text-[10px] text-slate-400 italic">No audio recorded</span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge status={c.status} size="sm" />
                      </td>
                      <td className="px-4 py-3 text-right space-x-1.5 whitespace-nowrap">
                        {c.status === 'COMPLETED' && recReady && (
                          <button
                            type="button"
                            onClick={async () => {
                              if (!token) return;
                              setWaShareError(null);
                              setWaShareBanner(null);
                              try {
                                const res = await apiClient.sendRecordingViaWhatsApp(token, c.id);
                                setWaShareBanner(res);
                              } catch (err: any) {
                                setWaShareError(err?.message || 'Unable to send WhatsApp recording.');
                              }
                            }}
                            className="inline-flex items-center gap-1 px-2.5 py-1 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-[11px] font-semibold transition-colors"
                          >
                            <MessageCircle className="w-3 h-3" />
                            <span>Send recording on WhatsApp</span>
                          </button>
                        )}
                        <button
                          onClick={() => setExpandedCallId(expandedCallId === c.id ? null : c.id)}
                          className="px-2.5 py-1 bg-slate-100 hover:bg-indigo-50 hover:text-indigo-600 rounded-lg text-[11px] font-semibold transition-colors"
                        >
                          {expandedCallId === c.id ? 'Hide Turns' : `Turns (${(c as any).turns?.length || 0})`}
                        </button>
                      </td>
                    </tr>
                    {expandedCallId === c.id && (
                      <tr className="bg-slate-50/80">
                        <td colSpan={8} className="p-4 border-y border-slate-200">
                          <div className="space-y-2">
                            <h4 className="font-bold text-xs text-slate-800 flex items-center justify-between">
                              <span>Conversational Turns & Patient Speech Transcripts</span>
                              <span className="text-[10px] text-slate-500 font-normal">Session ID: {c.id}</span>
                            </h4>
                            {!(c as any).turns || (c as any).turns.length === 0 ? (
                              <p className="text-[11px] text-slate-400 italic">No discrete dialogue turns recorded for this call.</p>
                            ) : (
                              <div className="space-y-2 max-h-60 overflow-y-auto pr-2">
                                {(c as any).turns.map((turn: any, tIdx: number) => (
                                  <div key={turn.id || tIdx} className="p-2.5 bg-white border border-slate-200 rounded-xl space-y-1 text-xs">
                                    <div className="flex items-center justify-between text-[10px] font-semibold text-slate-500">
                                      <span>Turn #{turn.turn_index ?? tIdx + 1} · {turn.step_key}</span>
                                      <span className="uppercase text-indigo-600">{turn.detected_language || c.language_used}</span>
                                    </div>
                                    <p className="text-slate-800"><strong className="text-indigo-700">AI Care Companion:</strong> {turn.agent_prompt}</p>
                                    <p className="text-slate-700"><strong className="text-emerald-700">Patient Speech:</strong> {turn.patient_audio_transcript || '<No speech captured>'}</p>
                                    {turn.extracted_entities && Object.keys(turn.extracted_entities).length > 0 && (
                                      <p className="text-[11px] text-slate-500 font-mono bg-slate-50 p-1 rounded-sm">
                                        Extracted: {JSON.stringify(turn.extracted_entities)}
                                      </p>
                                    )}
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Tab 6: Prescriptions & OCR (Phase 4) */}
      {activeTab === 'prescriptions' && (
        <div className="space-y-6">
          <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div>
              <h3 className="font-bold text-base text-slate-900 flex items-center gap-2">
                <FileText className="w-5 h-5 text-emerald-600" />
                <span>Prescription Upload & Verification</span>
              </h3>
              <p className="text-xs text-slate-500 mt-1">
                Upload scanned discharge prescriptions (PDF or image) for automated medication extraction and clinician verification.
              </p>
            </div>
            <button
              onClick={() => setShowRxModal(true)}
              className="py-2.5 px-4 bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs rounded-xl shadow-xs transition-all flex items-center justify-center gap-1.5 shrink-0"
            >
              <Upload className="w-4 h-4" />
              <span>Upload Prescription</span>
            </button>
          </div>

          {prescriptions.length === 0 ? (
            <div className="bg-white rounded-2xl border border-slate-200 p-12 text-center text-slate-400 text-xs">
              No prescriptions uploaded yet for this patient. Click "Upload Prescription" to run local OCR extraction.
            </div>
          ) : (
            <div className="space-y-4">
              {prescriptions.map((rx) => (
                <div key={rx.id} className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs space-y-4">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-100 pb-3">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 rounded-xl bg-emerald-50 text-emerald-700 flex items-center justify-center font-bold">
                        <FileText className="w-5 h-5" />
                      </div>
                      <div>
                        <h4 className="font-bold text-sm text-slate-900">{rx.filename}</h4>
                        <span className="text-[11px] text-slate-500">
                          Uploaded {new Date(rx.created_at).toLocaleString()} · {(rx.file_size / 1024).toFixed(1)} KB
                        </span>
                      </div>
                    </div>
                    <span className={`px-2.5 py-1 rounded-full text-xs font-bold self-start sm:self-auto ${rx.status === 'VERIFIED' ? 'bg-emerald-100 text-emerald-800 border border-emerald-200' : 'bg-amber-100 text-amber-800 border border-amber-200'}`}>
                      {rx.status}
                    </span>
                  </div>

                  {/* Verified Regimen */}
                  {rx.verified_medications && rx.verified_medications.length > 0 && (
                    <div>
                      <span className="text-xs font-bold text-slate-800 uppercase tracking-wider block mb-2">
                        Doctor-Verified Regimen ({rx.verified_medications.length} Drugs Activated)
                      </span>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        {rx.verified_medications.map((vm: any, i: number) => (
                          <div key={i} className="p-3 rounded-xl bg-slate-50 border border-slate-200 text-xs">
                            <span className="font-bold text-slate-900">{vm.medicine_name} {vm.dosage}</span>
                            <p className="text-slate-600 text-[11px] mt-0.5">{vm.frequency} · {(vm.dose_times || []).join(', ')}</p>
                            <p className="text-slate-500 text-[10px] mt-1">{vm.instructions}</p>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Clinician Notes */}
                  {rx.clinician_notes && (
                    <div className="p-3 bg-emerald-50/50 rounded-xl border border-emerald-100 text-xs text-emerald-900">
                      <strong>Clinician Approval Note:</strong> {rx.clinician_notes} (Approved by {rx.verified_by || 'Attending Clinician'})
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Tab 7: Monitoring Plan & Tasks (Phase 3) */}
      {activeTab === 'monitoring' && (
        <div className="space-y-6">
          <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div>
              <h3 className="font-bold text-base text-slate-900 flex items-center gap-2">
                <Calendar className="w-5 h-5 text-indigo-600" />
                <span>Automated Recovery Monitoring Tasks</span>
              </h3>
              <p className="text-xs text-slate-500 mt-1">
                Scheduled check-in plan, response categorisation, and clinical alert triggering.
              </p>
            </div>
            <button
              onClick={() => setShowMonitoringModal(true)}
              className="py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 text-white font-bold text-xs rounded-xl shadow-xs transition-all flex items-center justify-center gap-1.5 shrink-0"
            >
              <Calendar className="w-4 h-4" />
              <span>Configure Monitoring Plan</span>
            </button>
          </div>

          <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs overflow-hidden">
            <div className="p-4 border-b border-slate-200">
              <h4 className="font-bold text-xs text-slate-900 uppercase tracking-wider">Scheduled Check-in Tasks</h4>
            </div>
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 uppercase tracking-wider font-semibold">
                <tr>
                  <th className="px-4 py-3">Scheduled For</th>
                  <th className="px-4 py-3">Channel</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Category</th>
                  <th className="px-4 py-3">Category Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-medium">
                {monitoringTasks.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-8 text-center text-slate-400">
                      No scheduled monitoring tasks created yet. Configure a monitoring plan to generate automated tasks.
                    </td>
                  </tr>
                ) : (
                  monitoringTasks.map((t) => (
                    <tr key={t.id} className="hover:bg-slate-50">
                      <td className="px-4 py-3 font-mono text-[11px] text-slate-700">
                        {new Date(t.scheduled_for).toLocaleString()}
                      </td>
                      <td className="px-4 py-3 font-semibold text-slate-800">{t.channel}</td>
                      <td className="px-4 py-3">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${t.status === 'COMPLETED' ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}`}>
                          {t.status}
                        </span>
                      </td>
                      <td className="px-4 py-3">
                        <span className={`px-2 py-0.5 rounded-md text-[10px] font-bold ${t.category === 'NEEDS_CLINICIAN_REVIEW' ? 'bg-rose-100 text-rose-800' : (t.category === 'FOLLOW_UP_REQUIRED' ? 'bg-amber-100 text-amber-800' : 'bg-slate-100 text-slate-700')}`}>
                          {t.category}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-slate-600 max-w-xs truncate">{t.category_reason || '—'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab 8: Communications */}
      {activeTab === 'comms' && (
        <div className="space-y-6">
          <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs flex items-center justify-between">
            <div>
              <h3 className="font-bold text-base text-slate-900 flex items-center gap-2">
                <MessageSquare className="w-5 h-5 text-indigo-600" />
                <span>Outbound Communications History</span>
              </h3>
              <p className="text-xs text-slate-500 mt-1">
                Recorded voice check-ins, WhatsApp alerts, and medication reminders for this patient.
              </p>
            </div>
          </div>

          <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs overflow-hidden">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 uppercase tracking-wider font-semibold">
                <tr>
                  <th className="px-4 py-3">Timestamp</th>
                  <th className="px-4 py-3">Channel</th>
                  <th className="px-4 py-3">Type</th>
                  <th className="px-4 py-3">Message Content</th>
                  <th className="px-4 py-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-medium">
                {comms.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-8 text-center text-slate-400">
                      No communications logged yet for this patient.
                    </td>
                  </tr>
                ) : (
                  comms.map((c) => (
                    <tr key={c.id} className="hover:bg-slate-50">
                      <td className="px-4 py-3 font-mono text-[11px] text-slate-700 whitespace-nowrap">
                        {new Date(c.sent_at).toLocaleString()}
                      </td>
                      <td className="px-4 py-3 font-semibold text-slate-800 whitespace-nowrap">
                        <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-[10px] font-bold">
                          {c.channel}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-slate-600 whitespace-nowrap">{c.message_type}</td>
                      <td className="px-4 py-3 text-slate-800 max-w-md">{c.content}</td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800">
                          {c.status}
                        </span>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab 9: Patient Feedback (Phase 5) */}
      {activeTab === 'feedback' && (
        <div className="space-y-6">
          <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs">
            <h3 className="font-bold text-base text-slate-900 flex items-center gap-2">
              <Star className="w-5 h-5 text-amber-500 fill-amber-500" />
              <span>Patient Experience & Post-Discharge Feedback</span>
            </h3>
            <p className="text-xs text-slate-500 mt-1">
              Direct patient ratings and comments collected after daily check-ins and recovery milestones.
            </p>
          </div>

          {feedbacks.length === 0 ? (
            <div className="bg-white rounded-2xl border border-slate-200 p-12 text-center text-slate-400 text-xs">
              No feedback submitted by this patient yet. Feedback requests are automatically generated after check-ins.
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {feedbacks.map((fb) => (
                <div key={fb.id} className="bg-white rounded-2xl border border-slate-200 p-5 shadow-xs space-y-3">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-1 text-amber-400">
                      {Array.from({ length: fb.rating }).map((_, i) => (
                        <Star key={i} className="w-4 h-4 fill-current" />
                      ))}
                      <span className="ml-1 text-xs font-bold text-slate-700">{fb.rating} / 5</span>
                    </div>
                    <span className="text-[10px] font-mono text-slate-400">{new Date(fb.created_at).toLocaleDateString()}</span>
                  </div>
                  <span className="text-[10px] font-bold text-indigo-700 bg-indigo-50 px-2 py-0.5 rounded-md inline-block">
                    {fb.category.replace('_', ' ')}
                  </span>
                  <p className="text-xs text-slate-800 font-medium bg-slate-50 p-3 rounded-xl border border-slate-100">
                    "{fb.comments || 'Patient rated recovery support without written remarks.'}"
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Prescription Verification Modal (Phase 4) */}
      <PrescriptionVerificationModal
        isOpen={showRxModal}
        onClose={() => setShowRxModal(false)}
        patientId={patientId}
        patientName={`${patient.first_name} ${patient.last_name}`}
        token={token}
        onVerificationComplete={() => {
          if (!token) return;
          apiClient.getPrescriptionsForPatient(token, patientId).then((data) => setPrescriptions(data || []));
          apiClient.getPatient(token, patientId).then((data) => setPatient(data));
        }}
      />

      {/* Monitoring Plan Modal (Phase 3) */}
      <MonitoringPlanModal
        isOpen={showMonitoringModal}
        onClose={() => setShowMonitoringModal(false)}
        patientId={patientId}
        patientName={`${patient.first_name} ${patient.last_name}`}
        token={token}
        onPlanSaved={() => {
          if (!token) return;
          apiClient.getMonitoringTasks(token, patientId).then((data) => setMonitoringTasks(data || []));
          apiClient.getPatientCommunications(token, patientId).then((data) => setComms(data || []));
        }}
      />

      {/* Record Vital Modal */}
      {showVitalModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl p-6 max-w-md w-full space-y-4 shadow-xl border border-slate-200">
            <h3 className="font-bold text-base text-slate-900">Record Clinical Vital Reading</h3>
            <div className="space-y-3 text-xs">
              <div>
                <label className="font-semibold text-slate-700 block mb-1">Vital Parameter</label>
                <select
                  value={newVitalType}
                  onChange={(e) => setNewVitalType(e.target.value)}
                  className="w-full border border-slate-300 rounded-xl px-3 py-2 font-medium"
                >
                  <option value="SPO2">Pulse Oximetry (SpO2 %)</option>
                  <option value="BP">Blood Pressure (Systolic / Diastolic)</option>
                  <option value="GLUCOSE">Blood Glucose (mg/dL)</option>
                  <option value="PULSE">Heart Rate / Pulse (bpm)</option>
                </select>
              </div>

              <div>
                <label className="font-semibold text-slate-700 block mb-1">
                  {newVitalType === 'BP' ? 'Systolic (mmHg)' : 'Value'}
                </label>
                <input
                  type="number"
                  value={newVitalVal}
                  onChange={(e) => setNewVitalVal(parseFloat(e.target.value))}
                  className="w-full border border-slate-300 rounded-xl px-3 py-2 font-medium"
                />
              </div>

              {newVitalType === 'BP' && (
                <div>
                  <label className="font-semibold text-slate-700 block mb-1">Diastolic (mmHg)</label>
                  <input
                    type="number"
                    value={newVitalDia}
                    onChange={(e) => setNewVitalDia(parseFloat(e.target.value))}
                    className="w-full border border-slate-300 rounded-xl px-3 py-2 font-medium"
                  />
                </div>
              )}
            </div>

            <div className="flex justify-end space-x-2 pt-2">
              <button
                onClick={() => setShowVitalModal(false)}
                className="px-4 py-2 border border-slate-300 rounded-xl text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                onClick={handleRecordVital}
                className="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl text-xs font-semibold"
              >
                Save Reading & Evaluate Rules
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Pause Modal */}
      {showPauseModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl p-6 max-w-md w-full space-y-4 shadow-xl border border-slate-200">
            <h3 className="font-bold text-base text-slate-900">Pause Programme (PL-02)</h3>
            <p className="text-xs text-slate-500">
              Pausing ceases calls temporarily without losing any historical data or care plan configuration.
            </p>
            <input
              type="text"
              placeholder="Reason for pause (e.g. readmission, family emergency)..."
              value={pauseReason}
              onChange={(e) => setPauseReason(e.target.value)}
              className="w-full border border-slate-300 rounded-xl px-3 py-2 text-xs"
            />
            <div className="flex justify-end space-x-2">
              <button
                onClick={() => setShowPauseModal(false)}
                className="px-4 py-2 border border-slate-300 rounded-xl text-xs font-semibold text-slate-700"
              >
                Cancel
              </button>
              <button
                onClick={handlePausePatient}
                className="px-4 py-2 bg-amber-600 hover:bg-amber-700 text-white rounded-xl text-xs font-semibold"
              >
                Confirm Pause
              </button>
            </div>
          </div>
        </div>
      )}

    </div>
  );
};
