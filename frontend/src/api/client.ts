import {
  Patient, Caregiver, Alert, PriorityPatientItem, DashboardMetrics, DailyProgressScore,
  SymptomCheckin, VitalReading, CallSession, CallTurn, KnowledgeArticle,
  DeclinedQueryLog, EscalationRule, PatientJourney,
  PrescriptionUpload, MonitoringPlan, CheckinTask, CommunicationLog, PatientFeedback, PatientDashboardSummary,
  CompletedCallItem, WhatsAppAutomatedSendResponse, PatientRecordingDetails,
  SmsLinkSendResponse, SmsRecordingAccessMetadata, SmsVerifyAccessResponse
} from '../types';

const API_BASE = '/api/v1';

// Coalesce identical concurrent GET requests (e.g., StrictMode double-mount or overlapping widgets)
const inFlightGetRequests = new Map<string, Promise<any>>();

async function fetchWithAuth<T>(
  url: string,
  token?: string | null,
  options: RequestInit = {}
): Promise<T> {
  const method = (options.method || 'GET').toUpperCase();
  const dedupKey = method === 'GET' ? `${url}::${token || ''}` : null;

  if (dedupKey && inFlightGetRequests.has(dedupKey)) {
    return inFlightGetRequests.get(dedupKey) as Promise<T>;
  }

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
    ...(options.headers as Record<string, string> || {}),
  };

  const requestPromise = (async (): Promise<T> => {
    try {
      const res = await fetch(`${API_BASE}${url}`, {
        ...options,
        headers,
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        const err: any = new Error(errData.detail || `HTTP Error ${res.status}`);
        err.status = res.status;
        throw err;
      }

      return await res.json();
    } catch (err: any) {
      console.warn(`API call ${url} fallback/note:`, err.message);
      throw err;
    } finally {
      if (dedupKey) {
        inFlightGetRequests.delete(dedupKey);
      }
    }
  })();

  if (dedupKey) {
    inFlightGetRequests.set(dedupKey, requestPromise);
  }

  return requestPromise;
}

export const apiClient = {
  // Authentication
  login: async (email: string, password: string) => {
    const res = await fetch(`${API_BASE}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || 'Authentication failed. Please check credentials.');
    }
    return await res.json();
  },

  getMe: (token?: string | null) =>
    fetchWithAuth<any>(`/auth/me`, token),

  logout: async (token?: string | null) => {
    if (!token) return;
    try {
      await fetch(`${API_BASE}/auth/logout`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        }
      });
    } catch (e) {
      // Best-effort logout notification
    }
  },

  // Dashboard & Metrics
  getDashboardMetrics: (token?: string | null, facilityId?: string) =>
    fetchWithAuth<DashboardMetrics>(`/dashboard/summary${facilityId ? `?facility_id=${facilityId}` : ''}`, token),

  getPriorityPatients: (token?: string | null, facilityId?: string) =>
    fetchWithAuth<PriorityPatientItem[]>(`/dashboard/priority-patients${facilityId ? `?facility_id=${facilityId}` : ''}`, token),

  getPatientEvidenceSummary: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<any>(`/dashboard/patient/${patientId}/evidence-summary`, token),

  // Patients
  getPatients: (token?: string | null, facilityId?: string) =>
    fetchWithAuth<Patient[]>(`/patients/${facilityId ? `?facility_id=${facilityId}` : ''}`, token),

  getPatient: (token: string | null | undefined, id: string) =>
    fetchWithAuth<Patient>(`/patients/${id}`, token),

  registerPatient: (token: string | null | undefined, data: any) =>
    fetchWithAuth<Patient>(`/patients/`, token, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  pausePatient: (token: string | null | undefined, id: string, reason: string) =>
    fetchWithAuth<Patient>(`/patients/${id}/pause`, token, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),

  resumePatient: (token: string | null | undefined, id: string, reason: string) =>
    fetchWithAuth<Patient>(`/patients/${id}/resume`, token, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),

  withdrawConsent: (token: string | null | undefined, id: string, scope: string = 'FULL', reason?: string) =>
    fetchWithAuth<any>(`/patients/${id}/consent/withdraw`, token, {
      method: 'POST',
      body: JSON.stringify({ scope, reason }),
    }),

  updatePatientProfile: (token: string | null | undefined, patientId: string, data: Partial<Patient>) =>
    fetchWithAuth<Patient>(`/patients/${patientId}`, token, {
      method: 'PATCH',
      body: JSON.stringify(data),
    }),

  updateCaregiver: (
    token: string | null | undefined,
    patientId: string,
    caregiverId: string,
    data: { whatsapp_number?: string; phone?: string; whatsapp_opt_in?: boolean }
  ) =>
    fetchWithAuth<Caregiver>(`/patients/${patientId}/caregivers/${caregiverId}`, token, {
      method: 'PATCH',
      body: JSON.stringify(data),
    }),

  // Clinical & Vitals
  getPatientVitals: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<VitalReading[]>(`/vitals/patient/${patientId}/readings`, token),

  getPatientSymptoms: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<SymptomCheckin[]>(`/checkins/patient/${patientId}`, token),

  recordManualVitals: (token: string | null | undefined, patientId: string, vitalType: string, value: number, secondaryValue?: number, unit: string = '%') =>
    fetchWithAuth<VitalReading>(`/vitals/patient/${patientId}/reading`, token, {
      method: 'POST',
      body: JSON.stringify({
        patient_id: patientId,
        vital_type: vitalType,
        value,
        secondary_value: secondaryValue,
        unit,
        voice_confirmed: true
      }),
    }),

  // Progress & Reporting
  getPatientProgressScores: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<DailyProgressScore[]>(`/progress/patient/${patientId}/trends`, token),

  getTodayProgressScore: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<DailyProgressScore>(`/progress/patient/${patientId}/today`, token),

  // Alerts & Triage
  getAlerts: (token?: string | null, status?: string) =>
    fetchWithAuth<Alert[]>(`/rules-alerts/alerts${status ? `?status_filter=${status}` : ''}`, token),

  acknowledgeAlert: (token: string | null | undefined, alertId: string, notes?: string) =>
    fetchWithAuth<Alert>(`/rules-alerts/alerts/${alertId}/acknowledge`, token, {
      method: 'POST',
      body: JSON.stringify({ notes }),
    }),

  resolveAlert: (token: string | null | undefined, alertId: string, resolutionActionNotes: string) =>
    fetchWithAuth<Alert>(`/rules-alerts/alerts/${alertId}/resolve`, token, {
      method: 'POST',
      body: JSON.stringify({ resolution_action_notes: resolutionActionNotes }),
    }),

  // Conversation & Call Simulator
  startCallSession: (
    token: string | null | undefined,
    patientId: string,
    callType: string = 'MORNING_CHECKIN',
    language?: string,
    recordingConsentConfirmed: boolean = true
  ) =>
    fetchWithAuth<any>(`/conversation/start`, token, {
      method: 'POST',
      body: JSON.stringify({
        patient_id: patientId,
        call_type: callType,
        direction: 'OUTBOUND',
        language: language,
        initial_language: language,
        recording_consent_confirmed: recordingConsentConfirmed
      }),
    }),

  endCallSession: (token: string | null | undefined, sessionId: string, durationSeconds?: number) =>
    fetchWithAuth<any>(
      `/conversation/sessions/${sessionId}/end${durationSeconds !== undefined ? `?duration_seconds=${durationSeconds}` : ''}`,
      token,
      { method: 'POST' }
    ),

  processCallTurn: (
    token: string | null | undefined,
    sessionId: string,
    userSpeech: string,
    inputMethod: 'voice' | 'typed' = 'voice'
  ) =>
    fetchWithAuth<any>(`/conversation/turn`, token, {
      method: 'POST',
      body: JSON.stringify({
        session_id: sessionId,
        user_speech_text: userSpeech,
        user_speech: userSpeech,
        input_method: inputMethod,
      }),
    }),

  resumeInterruptedCall: (token: string | null | undefined, sessionId: string) =>
    fetchWithAuth<any>(`/conversation/resume`, token, {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId }),
    }),

  recordCallDisposition: (token: string | null | undefined, sessionId: string, disposition: string, isSimulation: boolean = false, notes?: string) =>
    fetchWithAuth<any>(`/conversation/sessions/${sessionId}/disposition`, token, {
      method: 'POST',
      body: JSON.stringify({ disposition, is_simulation: isSimulation, notes }),
    }),

  getPatientCalls: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<CallSession[]>(`/conversation/patient/${patientId}/calls`, token),

  getCompletedCalls: (token: string | null | undefined, facilityId?: string, provider?: 'vonage' | 'meta') => {
    const params = new URLSearchParams();
    if (facilityId) params.set('facility_id', facilityId);
    if (provider) params.set('provider', provider);
    const qs = params.toString();
    return fetchWithAuth<CompletedCallItem[]>(
      `/conversation/calls/completed${qs ? `?${qs}` : ''}`,
      token
    );
  },

  sendRecordingViaWhatsApp: (token: string | null | undefined, sessionId: string, provider?: 'vonage' | 'meta') =>
    fetchWithAuth<WhatsAppAutomatedSendResponse>(`/conversation/sessions/${sessionId}/send-whatsapp`, token, {
      method: 'POST',
      ...(provider ? { body: JSON.stringify({ provider }) } : {}),
    }),

  sendRecordingLinkViaSms: (token: string | null | undefined, sessionId: string) =>
    fetchWithAuth<SmsLinkSendResponse>(`/conversation/sessions/${sessionId}/send-sms`, token, {
      method: 'POST',
    }),

  getSmsRecordingAccessMetadata: async (recordingId: string, linkToken: string): Promise<SmsRecordingAccessMetadata> => {
    const res = await fetch(
      `${API_BASE}/conversation/sms-access/${recordingId}?token=${encodeURIComponent(linkToken)}`
    );
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      const err: any = new Error(errData.detail || 'Invalid or expired SMS recording link.');
      err.status = res.status;
      throw err;
    }
    return res.json();
  },

  verifySmsRecordingAccess: async (
    recordingId: string,
    linkToken: string,
    phoneLast4: string,
    dateOfBirth: string
  ): Promise<SmsVerifyAccessResponse> => {
    const res = await fetch(`${API_BASE}/conversation/sms-access/${recordingId}/verify`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: linkToken, phone_last4: phoneLast4, date_of_birth: dateOfBirth }),
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      const err: any = new Error(errData.detail || 'Verification details did not match.');
      err.status = res.status;
      throw err;
    }
    return res.json();
  },

  fetchSmsVerifiedAudioBlobUrl: async (recordingId: string, accessToken: string): Promise<string> => {
    const res = await fetch(
      `${API_BASE}/conversation/sms-access/${recordingId}/audio?access_token=${encodeURIComponent(accessToken)}`
    );
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || 'Unable to load verified call audio.');
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },

  getRecordingDetails: (token: string | null | undefined, recordingId: string) =>
    fetchWithAuth<PatientRecordingDetails>(`/conversation/recordings/${recordingId}`, token),

  fetchRecordingBlobUrl: async (token: string | null | undefined, recordingId: string): Promise<string> => {
    const res = await fetch(`${API_BASE}/conversation/recordings/${recordingId}/audio`, {
      headers: token ? { 'Authorization': `Bearer ${token}` } : {}
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      const err: any = new Error(errData.detail || 'Unable to load private audio recording.');
      err.status = res.status;
      throw err;
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },

  fetchSessionAudioBlobUrl: async (token: string | null | undefined, sessionId: string): Promise<string> => {
    const res = await fetch(`${API_BASE}/conversation/sessions/${sessionId}/audio/stream`, {
      headers: token ? { 'Authorization': `Bearer ${token}` } : {}
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      const err: any = new Error(errData.detail || 'Unable to load call audio recording.');
      err.status = res.status;
      throw err;
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },

  getSpeechCapabilities: (token: string | null | undefined) =>
    fetchWithAuth<Record<string, {
      language: string;
      label: string;
      tts_recordable: boolean;
      native_voice_available: boolean;
      provider: string;
      voice_name: string;
      limitation?: string | null;
    }>>(`/conversation/speech-capabilities`, token),

  transcribeSpeechAudio: async (
    token: string | null | undefined,
    audioBlob: Blob,
    language: 'en' | 'hi' | 'mr'
  ): Promise<{ transcript: string; language: string; locale: string; provider: string }> => {
    const fd = new FormData();
    fd.append('audio_file', audioBlob, `turn_${language}.wav`);
    fd.append('language', language);
    const res = await fetch(`${API_BASE}/conversation/stt`, {
      method: 'POST',
      headers: token ? { 'Authorization': `Bearer ${token}` } : {},
      body: fd,
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      const err: any = new Error(errData.detail || `Speech recognition failed (HTTP ${res.status})`);
      err.status = res.status;
      throw err;
    }
    return await res.json();
  },

  fetchTtsAudioBuffer: async (token: string | null | undefined, text: string, language: string): Promise<ArrayBuffer> => {
    const res = await fetch(`${API_BASE}/conversation/tts`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({ text, language }),
    });
    if (!res.ok) {
      throw new Error('TTS synthesis unavailable');
    }
    return await res.arrayBuffer();
  },

  fetchTtsAudioWithMeta: async (
    token: string | null | undefined,
    text: string,
    language: string
  ): Promise<{ buffer: ArrayBuffer; provider: string; voiceName: string; nativeLanguage: boolean }> => {
    const res = await fetch(`${API_BASE}/conversation/tts`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({ text, language }),
    });
    if (!res.ok) {
      throw new Error(`TTS synthesis unavailable (HTTP ${res.status})`);
    }
    const provider = res.headers.get('x-tts-provider') || '';
    const voiceName = res.headers.get('x-tts-voice') || '';
    const nativeLanguage = (res.headers.get('x-tts-native-language') || '').toLowerCase() === 'true';
    return {
      buffer: await res.arrayBuffer(),
      provider,
      voiceName,
      nativeLanguage,
    };
  },

  // CV-08: Call Audio Recording Upload & Stream
  uploadCallAudio: async (
    token: string | null | undefined,
    sessionId: string,
    audioBlob: Blob,
    options?: {
      channels?: number;
      durationSeconds?: number;
      capturesBothSides?: boolean;
      hasMicAudio?: boolean;
      hasAiAudio?: boolean;
    }
  ) => {
    const formData = new FormData();
    formData.append('audio_file', audioBlob, `call_${sessionId}.webm`);
    if (options?.channels !== undefined) {
      formData.append('channels', String(options.channels));
    }
    if (options?.durationSeconds !== undefined) {
      formData.append('duration_seconds', String(options.durationSeconds));
    }
    if (options?.capturesBothSides !== undefined) {
      formData.append('captures_both_sides', String(options.capturesBothSides));
    }
    if (options?.hasMicAudio !== undefined) {
      formData.append('has_mic_audio', String(options.hasMicAudio));
    }
    if (options?.hasAiAudio !== undefined) {
      formData.append('has_ai_audio', String(options.hasAiAudio));
    }
    const headers: Record<string, string> = {};
    if (token) headers['Authorization'] = `Bearer ${token}`;

    const res = await fetch(`${API_BASE}/conversation/sessions/${sessionId}/audio`, {
      method: 'POST',
      headers,
      body: formData,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: 'Failed to upload audio' }));
      throw new Error(err.detail || 'Audio upload failed');
    }
    return await res.json();
  },

  markRecordingFailed: (token: string | null | undefined, sessionId: string, errorMessage: string) =>
    fetchWithAuth<any>(`/conversation/sessions/${sessionId}/recording-failed`, token, {
      method: 'POST',
      body: JSON.stringify({ error_message: errorMessage }),
    }),

  getCallAudioStreamUrl: (sessionId: string) => {
    return `${API_BASE}/conversation/sessions/${sessionId}/audio/stream`;
  },

  // ON-07: HL7 FHIR R4 Hospital Ingestion
  previewFhirImport: (token: string | null | undefined, bundleData: any) =>
    fetchWithAuth<any>(`/patients/import/fhir/preview`, token, {
      method: 'POST',
      body: JSON.stringify(bundleData),
    }),

  importFhirPatient: (token: string | null | undefined, bundleData: any, checkDuplicates: boolean = true, activate: boolean = true) =>
    fetchWithAuth<any>(`/patients/import/fhir?check_duplicates=${checkDuplicates}&activate=${activate}`, token, {
      method: 'POST',
      body: JSON.stringify(bundleData),
    }),

  // Rules Engine
  getRules: (token?: string | null) =>
    fetchWithAuth<EscalationRule[]>(`/rules-alerts/rules`, token),

  saveRule: (token: string | null | undefined, rule: any) =>
    fetchWithAuth<EscalationRule>(`/rules-alerts/rules`, token, {
      method: 'POST',
      body: JSON.stringify(rule),
    }),

  // Knowledge Base
  getKnowledgeArticles: (token?: string | null) =>
    fetchWithAuth<KnowledgeArticle[]>(`/knowledge/articles`, token),

  getDeclinedQueries: (token?: string | null) =>
    fetchWithAuth<DeclinedQueryLog[]>(`/knowledge/declined-queries`, token),

  // Audit & Governance
  getPatientJourney: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<PatientJourney>(`/audit/journey/${patientId}`, token),

  // Phase 2: Patient Registration & Password Reset
  registerPatientAccount: async (data: { email: string; password: string; phone: string; patient_id?: string }) => {
    const res = await fetch(`${API_BASE}/auth/patient-register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || 'Patient registration failed.');
    }
    return await res.json();
  },

  resetPassword: async (email: string, newPassword: string) => {
    const res = await fetch(`${API_BASE}/auth/reset-password`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, new_password: newPassword }),
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || 'Password reset failed.');
    }
    return await res.json();
  },

  // Phase 2: Patient Portal Endpoints
  getPortalProfile: (token?: string | null) =>
    fetchWithAuth<any>(`/portal/profile`, token),

  getPortalDashboard: (token?: string | null) =>
    fetchWithAuth<PatientDashboardSummary>(`/portal/dashboard`, token),

  getPortalCheckinsUpcoming: (token?: string | null) =>
    fetchWithAuth<CheckinTask[]>(`/portal/checkins/upcoming`, token),

  getPortalCheckinsHistory: (token?: string | null) =>
    fetchWithAuth<any[]>(`/portal/checkins/history`, token),

  submitPortalCheckin: (token: string | null | undefined, data: any) =>
    fetchWithAuth<any>(`/portal/checkins/submit`, token, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  getPortalMedicationsSchedule: (token?: string | null) =>
    fetchWithAuth<any[]>(`/portal/medications/schedule`, token),

  getPortalPrescriptions: (token?: string | null) =>
    fetchWithAuth<any[]>(`/portal/prescriptions`, token),

  getPortalMedicationsHistory: (token?: string | null) =>
    fetchWithAuth<any[]>(`/portal/medications/history`, token),

  confirmPortalMedicationTaken: (token: string | null | undefined, data: any) =>
    fetchWithAuth<any>(`/portal/medications/confirm-taken`, token, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  reportPortalMedicationMissed: (token: string | null | undefined, data: any) =>
    fetchWithAuth<any>(`/portal/medications/report-missed`, token, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  getPortalNotifications: (token?: string | null) =>
    fetchWithAuth<CommunicationLog[]>(`/portal/notifications`, token),

  getPortalUnreadNotificationCount: (token?: string | null) =>
    fetchWithAuth<{ unread_count: number }>(`/portal/notifications/unread-count`, token),

  markPortalNotificationRead: (token: string | null | undefined, notificationId: string) =>
    fetchWithAuth<CommunicationLog>(`/portal/notifications/${notificationId}/read`, token, {
      method: 'PUT',
    }),

  markAllPortalNotificationsRead: (token: string | null | undefined) =>
    fetchWithAuth<{ marked_read_count: number; status: string }>(`/portal/notifications/mark-all-read`, token, {
      method: 'PUT',
    }),

  getPortalCommunications: (token?: string | null) =>
    fetchWithAuth<CommunicationLog[]>(`/portal/communications`, token),

  submitPortalFeedback: (token: string | null | undefined, data: { rating: number; category: string; comments?: string; checkin_task_id?: string }) =>
    fetchWithAuth<any>(`/portal/feedback`, token, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  getPortalFeedback: (token?: string | null) =>
    fetchWithAuth<PatientFeedback[]>(`/portal/feedback`, token),

  updatePortalLanguage: (token: string | null | undefined, language: string) =>
    fetchWithAuth<any>(`/portal/language`, token, {
      method: 'PUT',
      body: JSON.stringify({ language }),
    }),

  // Phase 4: Prescriptions & OCR
  uploadPrescription: async (token: string | null | undefined, patientId: string, file: File) => {
    const formData = new FormData();
    formData.append('patient_id', patientId);
    formData.append('file', file);

    const headers: Record<string, string> = {};
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    const res = await fetch(`${API_BASE}/prescriptions/upload`, {
      method: 'POST',
      headers,
      body: formData,
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Prescription upload failed.');
    }
    return await res.json();
  },

  getPrescriptionsForPatient: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<PrescriptionUpload[]>(`/prescriptions/patient/${patientId}`, token),

  verifyPrescription: (token: string | null | undefined, prescriptionId: string, data: any) =>
    fetchWithAuth<any>(`/prescriptions/${prescriptionId}/verify`, token, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  downloadPrescriptionFile: async (token: string | null | undefined, prescriptionId: string) => {
    const res = await fetch(`${API_BASE}/prescriptions/${prescriptionId}/file`, {
      headers: token ? { 'Authorization': `Bearer ${token}` } : {}
    });
    if (!res.ok) throw new Error('Failed to load prescription document.');
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    window.open(url, '_blank');
  },

  // Phase 3 & 5: Monitoring & Communications
  getMonitoringPlan: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<MonitoringPlan>(`/monitoring/plans/patient/${patientId}`, token),

  saveMonitoringPlan: (token: string | null | undefined, data: MonitoringPlan) =>
    fetchWithAuth<any>(`/monitoring/plans`, token, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  getMonitoringTasks: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<CheckinTask[]>(`/monitoring/tasks/patient/${patientId}`, token),

  triggerMonitoringScheduler: (token?: string | null) =>
    fetchWithAuth<any>(`/monitoring/scheduler/trigger`, token, { method: 'POST' }),

  getPatientCommunications: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<CommunicationLog[]>(`/monitoring/communications/patient/${patientId}`, token),

  getPatientFeedback: (token: string | null | undefined, patientId: string) =>
    fetchWithAuth<PatientFeedback[]>(`/monitoring/feedback/patient/${patientId}`, token),

  // Feature H: Firebase Cloud Messaging (FCM) Web Push
  registerDeviceToken: (token: string | null | undefined, data: { fcm_token: string; device_type?: string; user_agent?: string }) =>
    fetchWithAuth<{ status: string; registration_id: string; is_active: boolean }>(`/portal/notifications/device-token`, token, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  unregisterDeviceToken: (token: string | null | undefined, fcm_token?: string) =>
    fetchWithAuth<{ status: string; deactivated_count: number }>(`/portal/notifications/device-token`, token, {
      method: 'DELETE',
      body: JSON.stringify({ fcm_token }),
    }),

  getNotificationPreferences: (token: string | null | undefined) =>
    fetchWithAuth<{
      push_enabled: boolean;
      has_registered_device: boolean;
      active_devices_count: number;
      registered_at: string | null;
      last_sent_at: string | null;
    }>(`/portal/notifications/preferences`, token),

  updateNotificationPreferences: (token: string | null | undefined, push_enabled: boolean) =>
    fetchWithAuth<{ status: string; push_enabled: boolean }>(`/portal/notifications/preferences`, token, {
      method: 'PUT',
      body: JSON.stringify({ push_enabled }),
    }),
};
