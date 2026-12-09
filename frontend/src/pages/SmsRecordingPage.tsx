import React, { useEffect, useState } from 'react';
import { useParams, useSearchParams, Link } from 'react-router-dom';
import { apiClient } from '../api/client';
import { SmsRecordingAccessMetadata, SmsVerifyAccessResponse } from '../types';
import {
  HeartPulse,
  ShieldCheck,
  ShieldAlert,
  Lock,
  Volume2,
  Clock,
  Calendar,
  Loader2,
  AlertCircle,
} from 'lucide-react';

export const SmsRecordingPage: React.FC = () => {
  const { recordingId } = useParams<{ recordingId: string }>();
  const [searchParams] = useSearchParams();
  const linkToken = searchParams.get('token') || '';

  const [meta, setMeta] = useState<SmsRecordingAccessMetadata | null>(null);
  const [verifiedData, setVerifiedData] = useState<SmsVerifyAccessResponse | null>(null);
  const [audioBlobUrl, setAudioBlobUrl] = useState<string | null>(null);

  const [phoneLast4, setPhoneLast4] = useState('');
  const [dob, setDob] = useState('');
  const [isLoadingMeta, setIsLoadingMeta] = useState(true);
  const [isVerifying, setIsVerifying] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    if (!recordingId || !linkToken) {
      setIsLoadingMeta(false);
      setErrorMsg('This SMS recording link is missing its security token.');
      return;
    }
    setIsLoadingMeta(true);
    setErrorMsg(null);
    apiClient
      .getSmsRecordingAccessMetadata(recordingId, linkToken)
      .then((res) => {
        if (active) setMeta(res);
      })
      .catch((err) => {
        if (active) setErrorMsg(err?.message || 'This SMS recording link is invalid or expired.');
      })
      .finally(() => {
        if (active) setIsLoadingMeta(false);
      });
    return () => {
      active = false;
    };
  }, [recordingId, linkToken]);

  useEffect(() => {
    return () => {
      if (audioBlobUrl) {
        URL.revokeObjectURL(audioBlobUrl);
      }
    };
  }, [audioBlobUrl]);

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!recordingId || !linkToken) return;
    setIsVerifying(true);
    setErrorMsg(null);
    try {
      const verified = await apiClient.verifySmsRecordingAccess(
        recordingId,
        linkToken,
        phoneLast4.replace(/\D/g, '').slice(-4),
        dob
      );
      setVerifiedData(verified);
      if (verified.is_ready && verified.access_token) {
        const blobUrl = await apiClient.fetchSmsVerifiedAudioBlobUrl(recordingId, verified.access_token);
        setAudioBlobUrl(blobUrl);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || 'Verification failed. Please check the last 4 digits of your phone and patient DOB.');
    } finally {
      setIsVerifying(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col font-sans">
      <header className="bg-white border-b border-slate-200 sticky top-0 z-20">
        <div className="max-w-lg mx-auto px-4 h-14 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="p-2 bg-emerald-600 text-white rounded-xl shadow-xs">
              <HeartPulse className="w-4 h-4" />
            </div>
            <div>
              <span className="font-bold text-sm text-slate-900 block leading-tight">AI Care Companion</span>
              <span className="text-[10px] text-slate-500 block">Verified SMS Recording Access</span>
            </div>
          </div>
          {recordingId && (
            <Link
              to={`/login?next=${encodeURIComponent(`/recordings/${recordingId}`)}`}
              className="text-xs font-semibold text-indigo-700 hover:text-indigo-900"
            >
              Patient Sign In
            </Link>
          )}
        </div>
      </header>

      <main className="flex-1 px-4 py-6 sm:py-10">
        <div className="max-w-lg mx-auto">
          {isLoadingMeta ? (
            <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center shadow-xs space-y-3">
              <Loader2 className="w-8 h-8 text-indigo-600 animate-spin mx-auto" />
              <p className="text-sm font-semibold text-slate-700">Checking secure link...</p>
            </div>
          ) : !meta ? (
            <div className="bg-white rounded-2xl border border-rose-200 p-6 shadow-xs space-y-3">
              <div className="flex items-start gap-3">
                <ShieldAlert className="w-6 h-6 text-rose-600 shrink-0" />
                <div>
                  <h1 className="text-base font-bold text-slate-900">Link Invalid or Expired</h1>
                  <p className="text-xs text-slate-600 mt-1">{errorMsg}</p>
                </div>
              </div>
            </div>
          ) : !verifiedData ? (
            <div className="bg-white rounded-3xl border border-slate-200 shadow-sm overflow-hidden">
              <div className="bg-gradient-to-r from-indigo-700 to-slate-800 text-white p-5 sm:p-6">
                <div className="inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider bg-white/15 px-2.5 py-1 rounded-full mb-2">
                  <Lock className="w-3.5 h-3.5 text-emerald-300" />
                  <span>Recipient Identity Check</span>
                </div>
                <h1 className="text-lg font-bold tracking-tight">Verify to Listen to Call Recording</h1>
                <p className="text-xs text-indigo-100 mt-1">
                  {meta.facility_name} · Intended for {meta.recipient_role === 'CARETAKER' ? 'Authorized Caretaker' : 'Patient'} ({meta.masked_number_hint || 'Phone on record'})
                </p>
              </div>

              <form onSubmit={handleVerify} className="p-5 sm:p-6 space-y-4">
                {errorMsg && (
                  <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-xs flex items-start gap-2">
                    <AlertCircle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
                    <span>{errorMsg}</span>
                  </div>
                )}
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Last 4 digits of your registered mobile number
                  </label>
                  <input
                    type="text"
                    inputMode="numeric"
                    maxLength={4}
                    required
                    value={phoneLast4}
                    onChange={(e) => setPhoneLast4(e.target.value.replace(/\D/g, '').slice(0, 4))}
                    placeholder="4 digits"
                    className="w-full border border-slate-300 rounded-xl px-3.5 py-2.5 text-sm font-mono tracking-widest focus:ring-2 focus:ring-indigo-500 focus:outline-hidden"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Patient Date of Birth
                  </label>
                  <input
                    type="date"
                    required
                    value={dob}
                    onChange={(e) => setDob(e.target.value)}
                    className="w-full border border-slate-300 rounded-xl px-3.5 py-2.5 text-sm focus:ring-2 focus:ring-indigo-500 focus:outline-hidden"
                  />
                </div>
                <button
                  type="submit"
                  disabled={isVerifying || phoneLast4.length !== 4 || !dob}
                  className="w-full bg-indigo-600 hover:bg-indigo-700 disabled:bg-slate-300 text-white text-xs font-bold py-3 rounded-xl transition-colors flex items-center justify-center gap-2"
                >
                  {isVerifying && <Loader2 className="w-4 h-4 animate-spin" />}
                  <span>Verify &amp; Unlock Private Recording</span>
                </button>
              </form>
            </div>
          ) : (
            <div className="bg-white rounded-3xl border border-slate-200 shadow-sm overflow-hidden">
              <div className="bg-gradient-to-r from-indigo-700 to-emerald-700 text-white p-5 sm:p-6">
                <div className="inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider bg-white/15 px-2.5 py-1 rounded-full mb-2">
                  <ShieldCheck className="w-3.5 h-3.5 text-emerald-300" />
                  <span>Verified {verifiedData.recipient_role === 'CARETAKER' ? 'Authorized Caretaker' : 'Patient'} Playback</span>
                </div>
                <h1 className="text-lg font-bold tracking-tight">Post-Discharge Call Recording</h1>
                <p className="text-xs text-indigo-100 mt-1">
                  {verifiedData.facility_name} · Clinician: {verifiedData.clinician_name}
                </p>
              </div>
              <div className="p-5 sm:p-6 space-y-4">
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div className="p-3 bg-slate-50 rounded-xl border border-slate-100">
                    <span className="text-[10px] font-semibold text-slate-400 uppercase block">Call Date</span>
                    <span className="font-bold text-slate-800 mt-0.5 flex items-center gap-1.5">
                      <Calendar className="w-3.5 h-3.5 text-indigo-600 shrink-0" />
                      <span>{new Date(verifiedData.call_date_time).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</span>
                    </span>
                  </div>
                  <div className="p-3 bg-slate-50 rounded-xl border border-slate-100">
                    <span className="text-[10px] font-semibold text-slate-400 uppercase block">Duration</span>
                    <span className="font-bold text-slate-800 mt-0.5 flex items-center gap-1.5">
                      <Clock className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                      <span>{verifiedData.duration_seconds}s · {verifiedData.captures_both_sides ? 'Both Sides' : 'Audio Ready'}</span>
                    </span>
                  </div>
                </div>
                <div className="p-4 rounded-2xl bg-indigo-50/70 border border-indigo-200 space-y-2.5">
                  <span className="text-xs font-bold text-indigo-950 flex items-center gap-2">
                    <Volume2 className="w-4 h-4 text-indigo-600" />
                    <span>Recording Audio ({verifiedData.recipient_label})</span>
                  </span>
                  {audioBlobUrl ? (
                    <audio controls src={audioBlobUrl} className="w-full h-10" />
                  ) : (
                    <p className="text-xs text-amber-800">Recording audio is unavailable right now.</p>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  );
};
