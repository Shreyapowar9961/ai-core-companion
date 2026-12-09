import React, { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { apiClient } from '../api/client';
import { PatientRecordingDetails } from '../types';
import { AuthenticatedAudioPlayer } from '../components/AuthenticatedAudioPlayer';
import {
  HeartPulse,
  ShieldCheck,
  ShieldAlert,
  Clock,
  Calendar,
  Volume2,
  ArrowLeft,
  LogOut,
  Loader2,
  AlertCircle,
  RefreshCw,
} from 'lucide-react';

export const PatientRecordingPage: React.FC = () => {
  const { recordingId } = useParams<{ recordingId: string }>();
  const { currentUser, token, logout } = useAuth();
  const navigate = useNavigate();

  const [details, setDetails] = useState<PatientRecordingDetails | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);

  const loadRecording = async () => {
    if (!token || !recordingId) return;
    setIsLoading(true);
    setErrorMsg(null);
    setErrorStatus(null);
    try {
      const res = await apiClient.getRecordingDetails(token, recordingId);
      setDetails(res);
    } catch (err: any) {
      setErrorStatus(err?.status || null);
      setErrorMsg(err?.message || 'Unable to access this call recording.');
      setDetails(null);
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    loadRecording();
  }, [token, recordingId]);

  // Poll if recording is still processing
  useEffect(() => {
    if (!details || details.is_ready) return;
    if (details.status !== 'PROCESSING' && details.status !== 'RECORDING') return;
    const interval = setInterval(() => {
      loadRecording();
    }, 4000);
    return () => clearInterval(interval);
  }, [details]);

  const handleSwitchAccount = async () => {
    const nextPath = recordingId ? `/recordings/${recordingId}` : '/portal';
    await logout();
    navigate(`/login?next=${encodeURIComponent(nextPath)}`, { replace: true });
  };

  const handleBackHome = () => {
    if (currentUser?.role === 'PATIENT') {
      navigate('/portal');
    } else {
      navigate('/');
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col font-sans">
      {/* Mobile-friendly top bar */}
      <header className="bg-white border-b border-slate-200 sticky top-0 z-20">
        <div className="max-w-xl mx-auto px-4 h-14 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="p-2 bg-emerald-600 text-white rounded-xl shadow-xs">
              <HeartPulse className="w-4 h-4" />
            </div>
            <div>
              <span className="font-bold text-sm text-slate-900 block leading-tight">AI Care Companion</span>
              <span className="text-[10px] text-slate-500 block">Private Call Recording</span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleBackHome}
              className="inline-flex items-center gap-1 text-xs font-semibold text-indigo-700 bg-indigo-50 hover:bg-indigo-100 px-3 py-1.5 rounded-lg"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              <span>{currentUser?.role === 'PATIENT' ? 'My Portal' : 'Dashboard'}</span>
            </button>
            <button
              type="button"
              onClick={handleSwitchAccount}
              title="Sign Out"
              className="p-2 text-slate-500 hover:text-rose-600 hover:bg-rose-50 rounded-lg"
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        </div>
      </header>

      <main className="flex-1 px-4 py-6 sm:py-10">
        <div className="max-w-xl mx-auto">
          {isLoading ? (
            <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center shadow-xs space-y-3">
              <Loader2 className="w-8 h-8 text-indigo-600 animate-spin mx-auto" />
              <p className="text-sm font-semibold text-slate-700">Verifying private access to recording...</p>
            </div>
          ) : errorMsg ? (
            <div className="bg-white rounded-2xl border border-rose-200 p-6 sm:p-8 shadow-xs space-y-4">
              <div className="flex items-start gap-3">
                <div className="p-2.5 rounded-xl bg-rose-50 text-rose-600 shrink-0">
                  <ShieldAlert className="w-6 h-6" />
                </div>
                <div>
                  <h1 className="text-base font-bold text-slate-900">
                    {errorStatus === 403 ? 'Access Denied — Private Recording' : 'Recording Unavailable'}
                  </h1>
                  <p className="text-xs text-slate-600 mt-1 leading-relaxed">{errorMsg}</p>
                  {errorStatus === 403 && (
                    <p className="text-[11px] text-slate-500 mt-2">
                      This call recording is restricted to the intended patient who participated in the call. If you are signed into a different account, sign out and verify with the intended patient account.
                    </p>
                  )}
                </div>
              </div>
              <div className="flex flex-col sm:flex-row gap-2.5 pt-2">
                <button
                  type="button"
                  onClick={handleSwitchAccount}
                  className="flex-1 bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold py-2.5 px-4 rounded-xl transition-colors"
                >
                  Sign In as Intended Patient
                </button>
                <button
                  type="button"
                  onClick={handleBackHome}
                  className="flex-1 bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold py-2.5 px-4 rounded-xl transition-colors"
                >
                  Return to My Portal
                </button>
              </div>
            </div>
          ) : details ? (
            <div className="bg-white rounded-3xl border border-slate-200 shadow-sm overflow-hidden">
              {/* Top banner */}
              <div className="bg-gradient-to-r from-indigo-700 to-emerald-700 text-white p-5 sm:p-6">
                <div className="inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider bg-white/15 px-2.5 py-1 rounded-full mb-2">
                  <ShieldCheck className="w-3.5 h-3.5 text-emerald-300" />
                  <span>Verified Patient Audio Playback</span>
                </div>
                <h1 className="text-lg sm:text-xl font-bold tracking-tight">
                  Post-Discharge Call Recording
                </h1>
                <p className="text-xs text-indigo-100 mt-1">
                  {details.facility_name} · Care Team: {details.clinician_name}
                </p>
              </div>

              <div className="p-5 sm:p-6 space-y-5">
                {/* Metadata */}
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div className="p-3 bg-slate-50 rounded-xl border border-slate-100">
                    <span className="text-[10px] font-semibold text-slate-400 uppercase block">Call Date & Time</span>
                    <span className="font-bold text-slate-800 mt-0.5 flex items-center gap-1.5">
                      <Calendar className="w-3.5 h-3.5 text-indigo-600 shrink-0" />
                      <span>{new Date(details.call_date_time).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</span>
                    </span>
                  </div>
                  <div className="p-3 bg-slate-50 rounded-xl border border-slate-100">
                    <span className="text-[10px] font-semibold text-slate-400 uppercase block">Duration & Capture</span>
                    <span className="font-bold text-slate-800 mt-0.5 flex items-center gap-1.5">
                      <Clock className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                      <span>{details.duration_seconds}s · Both Sides</span>
                    </span>
                  </div>
                </div>

                {/* Audio Player or Status */}
                {details.is_ready ? (
                  <div className="p-4 sm:p-5 rounded-2xl bg-indigo-50/70 border border-indigo-200 space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold text-indigo-950 flex items-center gap-2">
                        <Volume2 className="w-4 h-4 text-indigo-600" />
                        <span>Listen to Your Call Recording</span>
                      </span>
                      <span className="text-[10px] font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded-full">
                        Ready
                      </span>
                    </div>
                    <AuthenticatedAudioPlayer
                      token={token}
                      recordingId={details.recording_id}
                      autoFetch
                    />
                  </div>
                ) : details.status === 'PROCESSING' || details.status === 'RECORDING' ? (
                  <div className="p-5 rounded-2xl bg-amber-50 border border-amber-200 text-amber-900 space-y-2 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-bold flex items-center gap-2">
                        <Loader2 className="w-4 h-4 animate-spin text-amber-600" />
                        <span>Processing recording...</span>
                      </span>
                      <button
                        type="button"
                        onClick={loadRecording}
                        className="inline-flex items-center gap-1 text-amber-800 font-semibold underline"
                      >
                        <RefreshCw className="w-3 h-3" />
                        <span>Refresh</span>
                      </button>
                    </div>
                    <p className="text-[11px] text-amber-800">
                      Your call audio is still being finalized. Playback will become available automatically in a moment.
                    </p>
                  </div>
                ) : (
                  <div className="p-5 rounded-2xl bg-rose-50 border border-rose-200 text-rose-900 space-y-1 text-xs">
                    <p className="font-bold flex items-center gap-1.5">
                      <AlertCircle className="w-4 h-4 text-rose-600" />
                      <span>{details.status === 'CONSENT_DECLINED' ? 'Recording Consent Declined' : 'Recording Failed'}</span>
                    </p>
                    <p className="text-[11px] text-rose-800">
                      {details.error_message || 'The audio recording for this call is unavailable.'}
                    </p>
                  </div>
                )}

                <p className="text-[11px] text-slate-400 text-center">
                  Signed in as <strong className="text-slate-600">{currentUser?.name}</strong> · Private patient-only access enforced.
                </p>
              </div>
            </div>
          ) : null}
        </div>
      </main>
    </div>
  );
};
