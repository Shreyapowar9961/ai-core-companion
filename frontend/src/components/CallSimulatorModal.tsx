import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useAuth } from '../context/AuthContext';
import { apiClient } from '../api/client';
import { DualChannelCallRecorder } from '../utils/callAudioRecorder';
import { AuthenticatedAudioPlayer } from './AuthenticatedAudioPlayer';
import {
  X,
  Phone,
  PhoneOff,
  PhoneCall,
  Mic,
  MicOff,
  Volume2,
  VolumeX,
  RotateCcw,
  Sparkles,
  AlertCircle,
  CheckCircle2,
  Languages,
  Clock,
  Info,
  Radio,
  Activity,
  Heart,
  Pill,
  ShieldAlert,
  Loader2,
  Send,
  Play,
  Headphones,
  ChevronDown
} from 'lucide-react';

interface CallSimulatorModalProps {
  isOpen: boolean;
  onClose: () => void;
  defaultPatientId?: string;
}

export type CallTurnState = 'IDLE' | 'CONNECTING' | 'AI_SPEAKING' | 'LISTENING' | 'PROCESSING' | 'COMPLETED' | 'ERROR';

export const CallSimulatorModal: React.FC<CallSimulatorModalProps> = ({
  isOpen,
  onClose,
  defaultPatientId
}) => {
  const { token } = useAuth();
  const [patients, setPatients] = useState<Array<{ id: string; name: string; diagnosis: string; lang: 'en' | 'hi' | 'mr'; recordingConsent: boolean }>>([]);
  const [patientId, setPatientId] = useState<string>(defaultPatientId || '');
  const [callType, setCallType] = useState('MORNING_CHECKIN');
  const [language, setLanguage] = useState<'en' | 'hi' | 'mr'>('en');

  // Turn-Taking & Voice States
  const [callStatus, setCallStatus] = useState<CallTurnState>('IDLE');
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [stepKey, setStepKey] = useState<string>('IDENTITY_CHECK');
  const [agentPrompt, setAgentPrompt] = useState<string>('');
  const [turnIndex, setTurnIndex] = useState(0);
  const [callDuration, setCallDuration] = useState(0);

  // Audio controls
  const [speechSynthesisEnabled, setSpeechSynthesisEnabled] = useState(true);
  const [isMuted, setIsMuted] = useState(false);
  const [speechSupported, setSpeechSupported] = useState(true);
  const [micPermissionDenied, setMicPermissionDenied] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [silencePromptVisible, setSilencePromptVisible] = useState(false);

  // Transcripts & Clinical Summary Data
  const [userSpeechInput, setUserSpeechInput] = useState('');
  const [turnsHistory, setTurnsHistory] = useState<Array<{ agent: string; patient?: string; step: string; timestamp: string; inputMethod?: 'voice' | 'typed' }>>([]);
  const [alertsTriggered, setAlertsTriggered] = useState<any[]>([]);
  const [clinicalSummary, setClinicalSummary] = useState<{
    vitals: Record<string, any>;
    symptoms: Record<string, any>;
    medication: Record<string, any>;
    disposition: string;
  }>({
    vitals: {},
    symptoms: {},
    medication: {},
    disposition: 'IN_PROGRESS'
  });

  // Refs for audio lifecycle
  const keepAliveIntervalRef = useRef<any>(null);
  const recognitionRef = useRef<any>(null);
  const timerRef = useRef<any>(null);
  const silenceTimerRef = useRef<any>(null);
  const restartListeningTimerRef = useRef<any>(null);
  const isCompletedRef = useRef<boolean>(false);
  const isMutedRef = useRef<boolean>(false);
  const isProcessingRef = useRef<boolean>(false);
  const currentLanguageRef = useRef<'en' | 'hi' | 'mr'>('en');
  const callStatusRef = useRef<CallTurnState>('IDLE');
  const callDurationRef = useRef<number>(0);

  // CV-08 / Dual Turn Capture & STT Pipeline State
  const recorderRef = useRef<DualChannelCallRecorder>(new DualChannelCallRecorder());
  const [headphonesMode, setHeadphonesMode] = useState<boolean>(true);
  const [isTurnRecording, setIsTurnRecording] = useState<boolean>(false);
  const [speechDetectedInTurn, setSpeechDetectedInTurn] = useState<boolean>(false);
  const [failedTurnAudioUrl, setFailedTurnAudioUrl] = useState<string | null>(null);
  const failedTurnBlobRef = useRef<Blob | null>(null);
  const failedTurnAudioUrlRef = useRef<string | null>(null);
  const activeTurnSeqRef = useRef<number>(0);
  const submittedTurnSeqRef = useRef<number>(0);
  const recognitionTurnSeqRef = useRef<number>(0);
  const sttFinishingRef = useRef<boolean>(false);
  const [recordingConsentConfirmed, setRecordingConsentConfirmed] = useState<boolean>(true);
  const [recordingLifecycle, setRecordingLifecycle] = useState<'IDLE' | 'RECORDING' | 'PROCESSING' | 'READY' | 'FAILED' | 'CONSENT_DECLINED'>('IDLE');
  const [recordingId, setRecordingId] = useState<string | null>(null);
  const [recordingErrorMsg, setRecordingErrorMsg] = useState<string | null>(null);
  const [recordedBothSides, setRecordedBothSides] = useState<boolean>(false);
  const [micLevel, setMicLevel] = useState<number>(0);
  const [hasMicSignal, setHasMicSignal] = useState<boolean>(false);
  const [hasAiAudio, setHasAiAudio] = useState<boolean>(false);
  const [micDisconnected, setMicDisconnected] = useState<boolean>(false);
  const [micOsMuted, setMicOsMuted] = useState<boolean>(false);
  const [micAccessError, setMicAccessError] = useState<string | null>(null);
  const [sttError, setSttError] = useState<string | null>(null);
  const [sttFatalRef, setSttFatal] = useState<boolean>(false);
  const sttFatalStateRef = useRef<boolean>(false);
  const [ttsError, setTtsError] = useState<string | null>(null);
  const [speechCaps, setSpeechCaps] = useState<Record<string, any> | null>(null);

  const selectedPatient = patients.find((p) => p.id === patientId);
  const patientConsentOnFile = selectedPatient ? selectedPatient.recordingConsent : true;

  useEffect(() => {
    recorderRef.current.setTelemetryListener((t) => {
      setMicLevel(t.micLevel);
      setHasMicSignal(t.hasMicSignal);
      setHasAiAudio(t.hasAiAudio);
      setMicDisconnected(t.micDisconnected);
      setMicOsMuted(t.micOsMuted);
    });
    return () => {
      recorderRef.current.setTelemetryListener(null);
    };
  }, []);

  const stopAndUploadAudio = useCallback(async (curSessionId: string, consentActive: boolean) => {
    if (!consentActive) {
      recorderRef.current.cleanup();
      setRecordingLifecycle('CONSENT_DECLINED');
      setRecordedBothSides(false);
      return;
    }

    setRecordingLifecycle('PROCESSING');
    const {
      blob,
      channels,
      capturesBothSides,
      hasMicAudio,
      hasAiAudio: aiPresent,
      error,
    } = await recorderRef.current.stopAndCollectBlob();

    setHasMicSignal(hasMicAudio);
    setHasAiAudio(aiPresent);
    setRecordedBothSides(capturesBothSides);

    if (!blob) {
      const msg = error || 'No audio data captured during call.';
      setRecordingLifecycle('FAILED');
      setRecordingErrorMsg(msg);
      if (token && curSessionId) {
        apiClient.markRecordingFailed(token, curSessionId, msg).catch(() => {});
      }
      return;
    }

    try {
      const res = await apiClient.uploadCallAudio(token, curSessionId, blob, {
        channels,
        durationSeconds: callDurationRef.current,
        capturesBothSides,
        hasMicAudio,
        hasAiAudio: aiPresent,
      });
      setRecordingId(res.recording_id || null);
      setRecordedBothSides(Boolean(res.captures_both_sides));
      setRecordingLifecycle('READY');
      if (!res.captures_both_sides) {
        setRecordingErrorMsg(
          !hasMicAudio
            ? 'One-sided recording saved: simulator audio was recorded, but no audible microphone signal from the patient was detected.'
            : 'One-sided recording saved: patient microphone was recorded, but simulator prompt audio was missing.'
        );
      } else {
        setRecordingErrorMsg(null);
      }
    } catch (err: any) {
      const msg = err?.message || 'Failed to save call recording.';
      setRecordingLifecycle('FAILED');
      setRecordingErrorMsg(msg);
      if (token && curSessionId) {
        apiClient.markRecordingFailed(token, curSessionId, msg).catch(() => {});
      }
    }
  }, [token]);

  isMutedRef.current = isMuted;
  currentLanguageRef.current = language;
  callStatusRef.current = callStatus;
  callDurationRef.current = callDuration;
  sttFatalStateRef.current = sttFatalRef;

  // 1. Fetch available patients and speech capabilities on mount / open
  useEffect(() => {
    if (!isOpen || !token) return;
    apiClient.getSpeechCapabilities(token)
      .then((caps) => setSpeechCaps(caps))
      .catch(() => setSpeechCaps(null));
    apiClient.getPatients(token)
      .then((data) => {
        if (data && data.length > 0) {
          const mapped = data.map((p) => ({
            id: p.id,
            name: `${p.first_name} ${p.last_name}`.trim(),
            diagnosis: p.diagnosis,
            lang: (p.preferred_language || 'en') as 'en' | 'hi' | 'mr',
            recordingConsent: p.consent ? Boolean(p.consent.call_recording) : false
          }));
          setPatients(mapped);

          const matched = mapped.find(p => p.id === defaultPatientId);
          if (matched) {
            setPatientId(matched.id);
            setLanguage(matched.lang);
            setRecordingConsentConfirmed(matched.recordingConsent);
          } else if (mapped.length > 0) {
            setPatientId(mapped[0].id);
            setLanguage(mapped[0].lang);
            setRecordingConsentConfirmed(mapped[0].recordingConsent);
          }
        }
      })
      .catch((err) => console.warn('Could not fetch patients for call simulator:', err.message));
  }, [isOpen, token, defaultPatientId]);

  // 2. Check browser SpeechRecognition support
  useEffect(() => {
    const SpeechRec = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRec) {
      setSpeechSupported(false);
    }
  }, []);

  // 3. Call Duration Timer
  useEffect(() => {
    if (sessionId && callStatus !== 'IDLE' && callStatus !== 'COMPLETED' && callStatus !== 'CONNECTING') {
      timerRef.current = setInterval(() => {
        setCallDuration((prev) => prev + 1);
      }, 1000);
    } else {
      if (timerRef.current) clearInterval(timerRef.current);
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [sessionId, callStatus]);

  const clearFailedTurnAudio = useCallback(() => {
    if (failedTurnAudioUrlRef.current) {
      URL.revokeObjectURL(failedTurnAudioUrlRef.current);
      failedTurnAudioUrlRef.current = null;
    }
    failedTurnBlobRef.current = null;
    setFailedTurnAudioUrl(null);
  }, []);

  const saveFailedTurnAudio = useCallback((blob: Blob) => {
    if (failedTurnAudioUrlRef.current) {
      URL.revokeObjectURL(failedTurnAudioUrlRef.current);
    }
    const url = URL.createObjectURL(blob);
    failedTurnBlobRef.current = blob;
    failedTurnAudioUrlRef.current = url;
    setFailedTurnAudioUrl(url);
  }, []);

  // Clean-up on unmount / modal close
  useEffect(() => {
    return () => {
      recorderRef.current.cleanup();
      if (recognitionRef.current) {
        try {
          recognitionRef.current.abort();
        } catch (e) {
          // Ignored
        }
      }
      if (failedTurnAudioUrlRef.current) {
        URL.revokeObjectURL(failedTurnAudioUrlRef.current);
        failedTurnAudioUrlRef.current = null;
      }
      if (timerRef.current) clearInterval(timerRef.current);
      if (silenceTimerRef.current) clearTimeout(silenceTimerRef.current);
    };
  }, []);

  const activePatientName = patients.find(p => p.id === patientId)?.name || (patients.length > 0 ? patients[0].name : 'Patient');

  const formatTimer = (seconds: number) => {
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  };

  // Pre-configured response chips for quick evaluation across languages
  const quickResponses: Record<string, Record<'en' | 'hi' | 'mr', string[]>> = {
    IDENTITY_CHECK: {
      en: ['Yes, speaking.', `This is ${activePatientName}.`, 'Hello, who is calling?', 'No, wrong number.'],
      hi: ['हाँ, मैं बोल रहा हूँ।', 'हाँ जी, मैं ही हूँ।', 'नमस्ते, कौन बोल रहा है?', 'नहीं, गलत नंबर है।'],
      mr: ['हो, मी बोलतोय.', 'हो, मीच आहे.', 'नमस्कार, कोण बोलतंय?', 'नाही, चुकीचा नंबर आहे.']
    },
    WELLBEING: {
      en: ['I am feeling fine today, recovering well.', 'Feeling a bit weak and tired.', 'I have severe chest discomfort!'],
      hi: ['आज मैं ठीक महसूस कर रहा हूँ, कोई समस्या नहीं है।', 'थोड़ी कमजोरी और थकान लग रही है।', 'छाती में बहुत तेज दर्द हो रहा है!'],
      mr: ['आज मला छान वाटत आहे, तब्येत बरी आहे.', 'थोडा अशक्तपणा जाणवत आहे.', 'माझ्या छातीत खूप त्रास होत आहे!']
    },
    SYMPTOMS_PAIN: {
      en: ['No pain at all today, 0 out of 10.', 'Mild pain around 2 out of 10.', 'Severe sharp pain, 9 out of 10!'],
      hi: ['आज बिल्कुल दर्द नहीं है, शून्य।', 'हल्का सा दर्द है, 2 या 3।', 'बहुत तेज असहनीय दर्द है, 9!'],
      mr: ['आज अजिबात दुखणे नाही, 0.', 'थोडेसे दुखत आहे, 2 किंवा 3.', 'खूप तीव्र असह्य वेदना होत आहेत, 9!']
    },
    SYMPTOMS_BREATHLESSNESS: {
      en: ['Breathing normally, no breathlessness.', 'Slight shortness of breath on walking.', 'Severe difficulty breathing!'],
      hi: ['साँस बिल्कुल सामान्य है, कोई तकलीफ़ नहीं।', 'चलने पर थोड़ी साँस फूलती है।', 'साँस लेने में बहुत ज्यादा परेशानी हो रही है!'],
      mr: ['श्वास व्यवस्थित चालू आहे, काही त्रास नाही.', 'चालताना थोडी धाप लागते.', 'श्वास घेण्यास तीव्र अडचण होत आहे!']
    },
    VITALS_SPO2: {
      en: ['Oxygen is 98 percent.', 'SpO2 is 94 percent.', 'Oxygen is 86 percent.'],
      hi: ['ऑक्सीजन 98 प्रतिशत है।', 'ऑक्सीजन 94 है।', 'ऑक्सीजन 86 प्रतिशत आ रहा है।'],
      mr: ['ऑक्सिजन 98 टक्के आहे.', 'ऑक्सिजन 94 टक्के आहे.', 'ऑक्सिजन 86 टक्के दाखवत आहे.']
    },
    VITALS_BP: {
      en: ['Blood pressure is 120 over 80.', 'BP is 135 over 88.', 'Did not check blood pressure.'],
      hi: ['ब्लड प्रेशर 120 और 80 है।', 'बीपी 140 और 90 है।', 'आज बीपी नहीं नापा।'],
      mr: ['रक्तदाब 120 आणि 80 आहे.', 'बीपी 135 आणि 88 आहे.', 'आज बीपी तपासले नाही.']
    },
    MEDICATION: {
      en: ['Yes, I took my morning tablet with water.', 'Remind me later in 30 minutes.', 'Missed it because I felt dizzy.'],
      hi: ['हाँ, मैंने सुबह की गोली पानी के साथ ले ली है।', 'मुझे 30 मिनट बाद दोबारा याद दिलाइए।', 'चक्कर आने की वजह से दवा नहीं ली।'],
      mr: ['हो, मी सकाळची गोळी पाण्यासोबत घेतली आहे.', 'मला 30 मिनिटांनंतर पुन्हा आठवण करा.', 'त्रास झाल्यामुळे औषध घेतले नाही.']
    },
    LIFESTYLE_HYDRATION: {
      en: ['Yes, drank 6 glasses of water today.', 'Yes, drinking water regularly.', 'Drank only 2 glasses so far.'],
      hi: ['हाँ, आज 6 गिलास पानी पी लिया है।', 'हाँ, समय पर पर्याप्त पानी पी रहा हूँ।', 'आज केवल 2 गिलास पानी पिया है।'],
      mr: ['हो, आज 6 ग्लास पाणी पिऊन झाले आहे.', 'हो, वेळेवर पुरेसे पाणी पीत आहे.', 'आज फक्त 2 ग्लास पाणी प्यायलो.']
    },
    APPOINTMENT: {
      en: ['Yes, I will attend the appointment.', 'Please reschedule for next week.', 'No, I cannot attend.'],
      hi: ['हाँ, मैं अपॉइंटमेंट में उपस्थित रहूँगा।', 'कृपया अगले हफ्ते का समय बदल दीजिए।', 'नहीं, मैं उपस्थित नहीं हो पाऊँगा।'],
      mr: ['हो, मी भेटीसाठी उपस्थित राहीन.', 'कृपया पुढच्या आठवड्याची तारीख द्या.', 'नाही, मला येणे शक्य होणार नाही.']
    }
  };

  // Helper to stop browser SpeechRecognition / turn capture
  const stopListening = useCallback((cancelCapture = true) => {
    if (restartListeningTimerRef.current) {
      clearTimeout(restartListeningTimerRef.current);
      restartListeningTimerRef.current = null;
    }
    if (recognitionRef.current) {
      try {
        recognitionRef.current.abort();
      } catch (e) {
        // Ignored
      }
      recognitionRef.current = null;
    }
    if (cancelCapture) {
      recorderRef.current.cancelTurnCapture();
      setIsTurnRecording(false);
    }
    setInterimTranscript('');
    if (silenceTimerRef.current) clearTimeout(silenceTimerRef.current);
    setSilencePromptVisible(false);
  }, []);

  // Helper to stop TTS
  const stopSpeechSynthesis = useCallback(() => {
    recorderRef.current.stopAiPlayback();
    if (keepAliveIntervalRef.current) clearInterval(keepAliveIntervalRef.current);
  }, []);

  const handleSendSpeechRef = useRef<(speechText: string, inputMethod?: 'voice' | 'typed', turnSeqOverride?: number) => Promise<void>>(
    async () => {}
  );
  const startListeningRef = useRef<() => void>(() => {});
  const finishVoiceCaptureRef = useRef<(reason: 'manual' | 'auto_silence', expectedTurnSeq?: number) => Promise<void>>(
    async () => {}
  );

  // Convert captured WAV audio into transcript via backend STT
  const finishVoiceAnswerCapture = useCallback(
    async (_reason: 'manual' | 'auto_silence', expectedTurnSeq?: number) => {
      const seq = expectedTurnSeq ?? recognitionTurnSeqRef.current;
      if (sttFinishingRef.current || isProcessingRef.current || submittedTurnSeqRef.current >= seq) {
        return;
      }
      sttFinishingRef.current = true;
      stopListening(false);
      setIsTurnRecording(false);

      const captured = recorderRef.current.finishTurnCapture();
      if (!captured || !captured.wavBlob || captured.durationMs < 250 || captured.peakRms < 0.006) {
        setCallStatus('LISTENING');
        setSilencePromptVisible(true);
        setSttError(
          'No clear voice detected in your microphone clip. Click "Speak your answer", speak clearly, and then click "Finish speaking", or type your answer below.'
        );
        sttFinishingRef.current = false;
        return;
      }

      setCallStatus('PROCESSING');
      setSttError(null);
      try {
        const res = await apiClient.transcribeSpeechAudio(token, captured.wavBlob, currentLanguageRef.current);
        const transcript = (res.transcript || '').trim();
        if (!transcript) {
          saveFailedTurnAudio(captured.wavBlob);
          setCallStatus('LISTENING');
          setSttError('Could not recognize words from the captured audio. Play it below, click Retry Recognition, or type your response.');
          sttFinishingRef.current = false;
          return;
        }
        clearFailedTurnAudio();
        await handleSendSpeechRef.current(transcript, 'voice', seq);
      } catch (err: any) {
        saveFailedTurnAudio(captured.wavBlob);
        setCallStatus('LISTENING');
        setSttError(
          err?.message ||
            'Speech recognition could not understand the captured audio. Play back your clip below, retry recognition, speak again, or type your reply.'
        );
      } finally {
        sttFinishingRef.current = false;
      }
    },
    [clearFailedTurnAudio, saveFailedTurnAudio, stopListening, token]
  );
  finishVoiceCaptureRef.current = finishVoiceAnswerCapture;

  const handleRetryFailedAudio = useCallback(async () => {
    const blob = failedTurnBlobRef.current;
    if (!blob || isProcessingRef.current) return;
    const seq = ++activeTurnSeqRef.current;
    recognitionTurnSeqRef.current = seq;
    setCallStatus('PROCESSING');
    setSttError(null);
    try {
      const res = await apiClient.transcribeSpeechAudio(token, blob, currentLanguageRef.current);
      const transcript = (res.transcript || '').trim();
      if (!transcript) {
        setCallStatus('LISTENING');
        setSttError('Still unable to extract text from this clip. Try speaking closer to the mic or type your answer below.');
        return;
      }
      clearFailedTurnAudio();
      await handleSendSpeechRef.current(transcript, 'voice', seq);
    } catch (err: any) {
      setCallStatus('LISTENING');
      setSttError(err?.message || 'Retry recognition failed. You can speak again or type your answer below.');
    }
  }, [clearFailedTurnAudio, token]);

  // 4. Start Speech Capture + Recognition for Patient Turn
  const startListening = useCallback(() => {
    if (isCompletedRef.current || isMutedRef.current || isProcessingRef.current) return;

    stopListening(true);
    clearFailedTurnAudio();

    const turnSeq = ++activeTurnSeqRef.current;
    recognitionTurnSeqRef.current = turnSeq;
    sttFinishingRef.current = false;
    setCallStatus('LISTENING');
    setInterimTranscript('');
    setSilencePromptVisible(false);
    setSttError(null);
    setSpeechDetectedInTurn(false);

    const turnCaptureStarted = recorderRef.current.beginTurnCapture({
      onSpeechDetected: () => {
        if (recognitionTurnSeqRef.current !== turnSeq) return;
        setSpeechDetectedInTurn(true);
        setSilencePromptVisible(false);
        if (silenceTimerRef.current) clearTimeout(silenceTimerRef.current);
      },
      onAutoSilenceEnd: () => {
        if (recognitionTurnSeqRef.current !== turnSeq || sttFinishingRef.current || submittedTurnSeqRef.current >= turnSeq) {
          return;
        }
        finishVoiceCaptureRef.current('auto_silence', turnSeq);
      },
    });

    if (silenceTimerRef.current) clearTimeout(silenceTimerRef.current);
    silenceTimerRef.current = setTimeout(() => {
      if (recognitionTurnSeqRef.current === turnSeq && !submittedTurnSeqRef.current) {
        setSilencePromptVisible(true);
      }
    }, 10000);

    const SpeechRec = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRec || sttFatalStateRef.current) {
      setSpeechSupported(Boolean(SpeechRec));
      setIsTurnRecording(turnCaptureStarted);
      if (!turnCaptureStarted) {
        setSttError('Microphone stream is unavailable for speech capture. Please check permissions or type your answer below.');
      }
      return;
    }

    setIsTurnRecording(true);
    try {
      const recognition = new SpeechRec();
      recognition.continuous = false;
      recognition.interimResults = true;
      const bcp47Lang =
        currentLanguageRef.current === 'hi'
          ? 'hi-IN'
          : currentLanguageRef.current === 'mr'
          ? 'mr-IN'
          : 'en-IN';
      recognition.lang = bcp47Lang;

      recognition.onstart = () => {
        if (recognitionTurnSeqRef.current !== turnSeq) return;
        setCallStatus('LISTENING');
        setInterimTranscript('');
      };

      recognition.onresult = (event: any) => {
        if (
          recognitionTurnSeqRef.current !== turnSeq ||
          sttFinishingRef.current ||
          submittedTurnSeqRef.current >= turnSeq
        ) {
          return;
        }
        let currentInterim = '';
        if (silenceTimerRef.current) clearTimeout(silenceTimerRef.current);
        setSilencePromptVisible(false);
        setSpeechDetectedInTurn(true);
        setSttError(null);

        for (let i = event.resultIndex; i < event.results.length; ++i) {
          const transcript = event.results[i][0].transcript;
          if (event.results[i].isFinal && transcript.trim()) {
            sttFinishingRef.current = true;
            setInterimTranscript('');
            stopListening(false);
            recorderRef.current.finishTurnCapture();
            setIsTurnRecording(false);
            handleSendSpeechRef.current(transcript.trim(), 'voice', turnSeq);
            return;
          } else {
            currentInterim += transcript;
          }
        }
        setInterimTranscript(currentInterim);
      };

      recognition.onerror = (event: any) => {
        const errType = event?.error || 'unknown';
        if (errType === 'aborted') return;
        console.warn('Web Speech recognition notice:', errType, 'lang=', bcp47Lang);
        if (errType === 'not-allowed') {
          setMicPermissionDenied(true);
          setSttFatal(true);
          stopListening(true);
          setSttError('Microphone permission denied by browser.');
        } else if (errType === 'audio-capture') {
          setSttFatal(true);
          stopListening(true);
          setSttError('No audio capture device found for microphone.');
        } else if (errType === 'network' || errType === 'service-not-allowed' || errType === 'language-not-supported') {
          // Keep local WAV turn recorder running seamlessly via backend /conversation/stt!
          setSttFatal(true);
          setSttError(null);
        }
        setCallStatus('LISTENING');
      };

      recognition.onend = () => {
        if (recognitionRef.current === recognition) {
          recognitionRef.current = null;
        }
      };

      recognitionRef.current = recognition;
      recognition.start();
    } catch (err: any) {
      console.warn('Web Speech startup skipped; using direct mic WAV capture:', err);
      setIsTurnRecording(turnCaptureStarted);
    }
  }, [clearFailedTurnAudio, stopListening]);
  startListeningRef.current = startListening;

  // 5. Speak Agent Prompt (Mixed into Call Recording Stream + Headphones/Speakers)
  const speakAgentPrompt = useCallback((
    textToSpeak: string,
    langCode: 'en' | 'hi' | 'mr',
    onFinishOverride?: () => void
  ) => {
    stopListening();
    recorderRef.current.stopAiPlayback();

    recorderRef.current.playAiPrompt(
      textToSpeak,
      langCode,
      token,
      speechSynthesisEnabled,
      {
        onStart: () => {
          setTtsError(null);
          setCallStatus('AI_SPEAKING');
        },
        onTtsError: (msg) => {
          setTtsError(msg);
        },
        onEnd: () => {
          if (onFinishOverride) {
            onFinishOverride();
            return;
          }
          if (!isCompletedRef.current) {
            setCallStatus('LISTENING');
            setTimeout(() => {
              if (!isCompletedRef.current && !isMutedRef.current) {
                startListeningRef.current();
              }
            }, 250);
          }
        },
      }
    );
  }, [speechSynthesisEnabled, stopListening, token]);

  // 6. Initiate Call Session
  const handleStartCall = async () => {
    // Synchronously unlock AudioContext on click before async requests
    recorderRef.current.prepareContextSync();
    activeTurnSeqRef.current = 0;
    submittedTurnSeqRef.current = 0;
    recognitionTurnSeqRef.current = 0;
    sttFinishingRef.current = false;
    clearFailedTurnAudio();
    setIsTurnRecording(false);
    setSpeechDetectedInTurn(false);

    isCompletedRef.current = false;
    isProcessingRef.current = false;
    setCallStatus('CONNECTING');
    setTurnsHistory([]);
    setAlertsTriggered([]);
    setCallDuration(0);
    setSilencePromptVisible(false);
    setRecordingId(null);
    setRecordingErrorMsg(null);
    setRecordedBothSides(false);
    setHasMicSignal(false);
    setHasAiAudio(false);
    setMicLevel(0);
    setMicDisconnected(false);
    setMicOsMuted(false);
    setMicAccessError(null);
    setMicPermissionDenied(false);
    setSttError(null);
    setSttFatal(false);
    setTtsError(null);
    setRecordingLifecycle('IDLE');
    setClinicalSummary({
      vitals: {},
      symptoms: {},
      medication: {},
      disposition: 'IN_PROGRESS'
    });

    const willRecord = Boolean(patientConsentOnFile && recordingConsentConfirmed);

    try {
      const session = await apiClient.startCallSession(token, patientId, callType, language, willRecord);
      setSessionId(session.id);

      const recAllowed = Boolean(session.recording_consent_granted);
      if (recAllowed) {
        // Acquire microphone & start MediaRecorder BEFORE first prompt plays
        const recStart = await recorderRef.current.start(true, { headphonesMode });
        setRecordingLifecycle(recStart.active ? 'RECORDING' : 'FAILED');
        if (recStart.micStatus === 'denied') {
          setMicPermissionDenied(true);
          setMicAccessError(recStart.error || 'Microphone permission denied by browser.');
        } else if (!recStart.micCaptured || !recStart.active) {
          setMicAccessError(recStart.error || 'Microphone stream unavailable.');
        }
        if (!recStart.active && recStart.error) {
          setRecordingErrorMsg(recStart.error);
        }
      } else {
        await recorderRef.current.start(false);
        setRecordingLifecycle('CONSENT_DECLINED');
        setRecordingErrorMsg('Call recording disabled: patient recording consent not confirmed.');
      }

      const initialStep = session.current_step_key || 'IDENTITY_CHECK';
      setStepKey(initialStep);

      // Brief simulated ringing tone delay (1.0s)
      setTimeout(() => {
        const rawPrompt = session.initial_prompt_text || 'Hello, I am calling from Apex Heart & Recovery Center.';
        const prompt = recAllowed
          ? `Note: With your consent, this call is being recorded for your care record. ${rawPrompt}`
          : rawPrompt;
        setAgentPrompt(prompt);
        setTurnsHistory([
          {
            agent: prompt,
            step: initialStep,
            timestamp: new Date().toLocaleTimeString()
          }
        ]);
        speakAgentPrompt(prompt, language);
      }, 1000);
    } catch (err: any) {
      console.error('Call initialization failed:', err.message);
      setCallStatus('ERROR');
      const errText = `Connection failed: ${err.message || 'Unable to connect to hospital telephony service.'}`;
      setAgentPrompt(errText);
      setTurnsHistory([
        { agent: errText, step: 'ERROR', timestamp: new Date().toLocaleTimeString() }
      ]);
    }
  };

  // 7. Process Patient Speech or Typed Turn (Single-Submit Turn-Taking Handshake)
  const handleSendSpeech = async (
    speechText: string,
    inputMethod: 'voice' | 'typed' = 'voice',
    turnSeqOverride?: number
  ) => {
    const trimmed = speechText.trim();
    if (!trimmed || !sessionId || isProcessingRef.current) return;
    if (turnSeqOverride !== undefined && turnSeqOverride <= submittedTurnSeqRef.current) {
      return;
    }

    const effectiveSeq = turnSeqOverride ?? ++activeTurnSeqRef.current;
    submittedTurnSeqRef.current = effectiveSeq;

    isProcessingRef.current = true;
    stopListening(true);
    clearFailedTurnAudio();
    setCallStatus('PROCESSING');
    setUserSpeechInput('');

    const curStep = stepKey;
    setTurnsHistory((prev) => [
      ...prev,
      { agent: '', patient: trimmed, step: curStep, timestamp: new Date().toLocaleTimeString(), inputMethod }
    ]);

    try {
      const res = await apiClient.processCallTurn(token, sessionId, trimmed, inputMethod);
      const nextStep = res.next_step_key || res.step_key;
      setStepKey(nextStep);
      setAgentPrompt(res.agent_prompt_text);
      setTurnIndex(res.turn_index);

      const turnLang = (res.language || language) as 'en' | 'hi' | 'mr';
      if (res.language) setLanguage(turnLang);

      // Update extracted clinical summary data without inventing unassessed values
      if (res.extracted_data) {
        const cmpGeneral =
          res.extracted_data.comparison?.general ||
          res.extracted_data.symptoms_preliminary?.comparison?.general;
        setClinicalSummary((prev) => ({
          ...prev,
          vitals: {
            ...prev.vitals,
            ...(res.extracted_data.spo2 ? { SpO2: `${res.extracted_data.spo2}%` } : {}),
            ...(res.extracted_data.bp ? { BP: res.extracted_data.bp } : {}),
          },
          symptoms: {
            ...prev.symptoms,
            ...(res.extracted_data.pain_level !== undefined && res.extracted_data.pain_level !== null
              ? { Pain: `${res.extracted_data.pain_level}/10` }
              : {}),
            ...(res.extracted_data.breathlessness ? { Breathlessness: res.extracted_data.breathlessness } : {}),
            ...(cmpGeneral ? { Comparison: String(cmpGeneral) } : {}),
          },
          medication: { ...prev.medication, ...(res.extracted_data.medication ? res.extracted_data.medication : {}) }
        }));
      }

      if (res.is_red_flag) {
        setAlertsTriggered((prev) => [
          ...prev,
          {
            severity: 'CRITICAL',
            title: 'RED-FLAG Emergency Escalation Triggered',
            reason: trimmed
          }
        ]);
      }

      // Append AI response to turns history
      setTurnsHistory((prev) => {
        const copy = [...prev];
        const last = copy[copy.length - 1];
        if (last && !last.agent) {
          last.agent = res.agent_prompt_text;
          last.step = curStep;
        } else {
          copy.push({
            agent: res.agent_prompt_text,
            step: nextStep,
            timestamp: new Date().toLocaleTimeString()
          });
        }
        return copy;
      });

      isProcessingRef.current = false;

      const consentActive = Boolean(patientConsentOnFile && recordingConsentConfirmed);
      if (res.is_completed) {
        isCompletedRef.current = true;
        setClinicalSummary((prev) => ({ ...prev, disposition: res.disposition || 'COMPLETED' }));
        if (consentActive) setRecordingLifecycle('PROCESSING');
        speakAgentPrompt(res.agent_prompt_text, turnLang, () => {
          setCallStatus('COMPLETED');
          if (sessionId) stopAndUploadAudio(sessionId, consentActive);
        });
      } else {
        speakAgentPrompt(res.agent_prompt_text, turnLang);
      }
    } catch (err: any) {
      console.error('Turn processing failed:', err.message);
      isProcessingRef.current = false;
      const errText = `[Speech processing note: ${err.message || 'Network timeout'}]`;
      setTurnsHistory((prev) => [
        ...prev,
        { agent: errText, step: curStep, timestamp: new Date().toLocaleTimeString() }
      ]);
      setCallStatus('LISTENING');
    }
  };
  handleSendSpeechRef.current = handleSendSpeech;

  // 8. End Call & Summary Generation
  const handleEndCall = async () => {
    isCompletedRef.current = true;
    stopSpeechSynthesis();
    stopListening();
    setCallStatus('COMPLETED');
    setClinicalSummary((prev) => ({ ...prev, disposition: 'ENDED_BY_USER' }));
    setTurnsHistory((prev) => [
      ...prev,
      { agent: '[CALL ENDED — CLINICAL RECOVERY DATA SAVED]', step: stepKey, timestamp: new Date().toLocaleTimeString() }
    ]);
    if (sessionId) {
      await apiClient.endCallSession(token, sessionId, callDurationRef.current).catch(() => {});
      await stopAndUploadAudio(sessionId, Boolean(patientConsentOnFile && recordingConsentConfirmed));
    }
  };

  // 9. Repeat Question / Ask Again
  const handleRepeatQuestion = () => {
    if (callStatus === 'COMPLETED' || !agentPrompt) return;
    speakAgentPrompt(agentPrompt, language);
  };

  // 10. Failed Call Simulation Scenarios
  const handleSimulateCallDisposition = async (disposition: 'NO_ANSWER' | 'BUSY' | 'UNREACHABLE') => {
    if (!sessionId) return;
    try {
      const res = await apiClient.recordCallDisposition(token, sessionId, disposition, true, "Simulated carrier event");
      isCompletedRef.current = true;
      stopSpeechSynthesis();
      stopListening();
      if (sessionId) stopAndUploadAudio(sessionId, Boolean(patientConsentOnFile && recordingConsentConfirmed));
      setCallStatus('COMPLETED');

      let demoMsg = `[SIMULATION] Call outcome: ${disposition}. `;
      if (res.status === 'RETRY_SCHEDULED') {
        demoMsg += `Retry #${res.retry_count} scheduled (+${res.backoff_minutes}m backoff). Next retry at: ${new Date(res.next_retry_at).toLocaleTimeString()}.`;
      } else if (res.status === 'LIMIT_REACHED') {
        demoMsg += `Retry limit reached (${res.retry_count}/${res.retry_limit}). Escalated to clinical review.`;
      }
      setClinicalSummary((prev) => ({ ...prev, disposition }));
      setTurnsHistory((prev) => [
        ...prev,
        { agent: demoMsg, step: 'SIMULATION_OUTCOME', timestamp: new Date().toLocaleTimeString() }
      ]);
    } catch (err: any) {
      console.error('Failed to simulate disposition:', err.message);
    }
  };

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 overflow-y-auto bg-slate-900/60 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
      <div 
        className="bg-white rounded-3xl shadow-2xl max-w-3xl w-full overflow-hidden border border-slate-200 flex flex-col max-h-[92vh]"
        role="dialog"
        aria-modal="true"
        aria-labelledby="call-sim-title"
      >
        {/* Header */}
        <div className="bg-gradient-to-r from-indigo-700 via-indigo-800 to-indigo-900 text-white px-6 py-4 flex items-center justify-between shadow-md">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 bg-white/10 rounded-2xl border border-white/10 shadow-inner">
              <Phone className="w-5 h-5 text-emerald-400" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h3 id="call-sim-title" className="font-bold text-base tracking-tight">
                  Automated Voice Recovery Follow-up
                </h3>
              </div>
              <p className="text-xs text-indigo-200 mt-0.5">
                Patient: <strong className="text-white">{activePatientName}</strong> • Voice &amp; Text Post-Discharge Check-in
              </p>
            </div>
          </div>
          <div className="flex items-center space-x-2">
            <button
              onClick={() => setSpeechSynthesisEnabled(!speechSynthesisEnabled)}
              title={speechSynthesisEnabled ? "AI Audio Output Enabled" : "AI Audio Output Muted"}
              className={`p-2 rounded-xl text-xs font-medium transition-colors ${
                speechSynthesisEnabled ? 'bg-indigo-600 text-white' : 'bg-white/10 text-indigo-200'
              }`}
            >
              {speechSynthesisEnabled ? <Volume2 className="w-4 h-4" /> : <VolumeX className="w-4 h-4" />}
            </button>
            <button
              onClick={onClose}
              className="p-2 hover:bg-white/10 rounded-xl text-indigo-200 hover:text-white transition-colors"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* Configuration Bar */}
        <div className="bg-slate-50 border-b border-slate-200 px-6 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center space-x-4">
            <div className="flex items-center space-x-1.5">
              <span className="text-slate-500 font-medium">Patient:</span>
              <select
                value={patientId}
                onChange={(e) => {
                  const selId = e.target.value;
                  setPatientId(selId);
                  const p = patients.find(item => item.id === selId);
                  if (p) {
                    setLanguage(p.lang);
                    setRecordingConsentConfirmed(p.recordingConsent);
                  }
                }}
                disabled={callStatus !== 'IDLE' && callStatus !== 'COMPLETED'}
                className="bg-white border border-slate-300 rounded-lg px-2.5 py-1 font-medium text-slate-800 focus:ring-1 focus:ring-indigo-500"
              >
                {patients.length > 0 ? (
                  patients.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.diagnosis})
                    </option>
                  ))
                ) : (
                  <option value={patientId}>{patientId}</option>
                )}
              </select>
            </div>

            <div className="flex items-center space-x-1.5">
              <Languages className="w-3.5 h-3.5 text-indigo-600" />
              <select
                value={language}
                onChange={(e) => setLanguage(e.target.value as any)}
                disabled={callStatus !== 'IDLE' && callStatus !== 'COMPLETED'}
                className="bg-white border border-slate-300 rounded-lg px-2 py-1 font-medium text-slate-800"
              >
                <option value="en">English (en-IN)</option>
                <option value="hi">Hindi (hi-IN)</option>
                <option value="mr">Marathi (mr-IN)</option>
              </select>
            </div>

            <label
              className="flex items-center gap-1.5 text-[11px] font-medium text-slate-700 cursor-pointer"
              title="Preserves clean microphone audio without browser echo-cancellation clipping when wearing headphones"
            >
              <input
                type="checkbox"
                checked={headphonesMode}
                disabled={callStatus !== 'IDLE' && callStatus !== 'COMPLETED'}
                onChange={(e) => setHeadphonesMode(e.target.checked)}
                className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
              />
              <Headphones className="w-3.5 h-3.5 text-indigo-600" />
              <span>Headphones mode</span>
            </label>
          </div>

          <div className="flex items-center space-x-2">
            {callStatus === 'IDLE' || callStatus === 'COMPLETED' ? (
              <button
                onClick={handleStartCall}
                className="bg-emerald-600 hover:bg-emerald-700 text-white font-semibold px-4 py-1.5 rounded-xl flex items-center space-x-1.5 transition-all shadow-sm active:scale-95"
              >
                <Phone className="w-3.5 h-3.5" />
                <span>{sessionId ? 'Start New Check-in Call' : 'Start Check-in Call'}</span>
              </button>
            ) : (
              <div className="flex items-center space-x-2">
                <button
                  onClick={handleRepeatQuestion}
                  disabled={callStatus === 'PROCESSING' || callStatus === 'CONNECTING'}
                  title="Repeat the current AI question"
                  className="bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold px-2.5 py-1.5 rounded-xl flex items-center space-x-1 text-xs border border-slate-200 transition-colors"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  <span>Repeat Question</span>
                </button>
                <button
                  onClick={() => {
                    const next = !isMuted;
                    setIsMuted(next);
                    recorderRef.current.setMicMuted(next);
                    if (next) stopListening(true);
                  }}
                  className={`px-2.5 py-1.5 rounded-xl text-xs font-semibold flex items-center space-x-1 border transition-colors ${
                    isMuted ? 'bg-amber-100 border-amber-300 text-amber-800' : 'bg-slate-100 border-slate-200 text-slate-700'
                  }`}
                >
                  {isMuted ? <MicOff className="w-3.5 h-3.5 text-amber-700" /> : <Mic className="w-3.5 h-3.5 text-emerald-600" />}
                  <span>{isMuted ? 'Mic Muted' : 'Mic Active'}</span>
                </button>
                <button
                  onClick={handleEndCall}
                  className="bg-rose-600 hover:bg-rose-700 text-white font-semibold px-3 py-1.5 rounded-xl flex items-center space-x-1.5 transition-colors shadow-sm"
                >
                  <PhoneOff className="w-3.5 h-3.5" />
                  <span>End Call</span>
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Participant Recording Disclosure & Consent Check */}
        <div className={`px-6 py-2 border-b text-[11px] flex items-center justify-between gap-2 ${
          patientConsentOnFile
            ? 'bg-emerald-50/70 border-emerald-200/70 text-emerald-900'
            : 'bg-rose-50 border-rose-200 text-rose-800'
        }`}>
          <label className="flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={patientConsentOnFile && recordingConsentConfirmed}
              disabled={!patientConsentOnFile || (callStatus !== 'IDLE' && callStatus !== 'COMPLETED')}
              onChange={(e) => setRecordingConsentConfirmed(e.target.checked)}
              className="rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
            />
            <span>
              {patientConsentOnFile
                ? 'Recording Consent Confirmed: Both sides of this voice call will be recorded privately for clinical care & patient playback.'
                : 'Call recording disabled: Patient has withheld call_recording consent in their consent record.'}
            </span>
          </label>
          {recordingLifecycle === 'RECORDING' && (
            <div className="flex items-center gap-2.5 shrink-0">
              <div className="flex items-center gap-1 text-[10px] font-semibold">
                <Mic className={`w-3 h-3 ${micDisconnected ? 'text-rose-600' : hasMicSignal ? 'text-emerald-600' : 'text-amber-600'}`} />
                <div className="w-14 h-1.5 bg-slate-200 rounded-full overflow-hidden" title="Live patient microphone signal level">
                  <div
                    className={`h-full transition-all duration-75 ${hasMicSignal ? 'bg-emerald-500' : 'bg-amber-400'}`}
                    style={{ width: `${Math.max(4, Math.round(micLevel * 100))}%` }}
                  />
                </div>
                <span className={micDisconnected ? 'text-rose-700' : hasMicSignal ? 'text-emerald-700' : 'text-amber-700'}>
                  {micDisconnected
                    ? 'Mic Lost'
                    : isMuted || micOsMuted
                    ? 'Mic Muted'
                    : hasMicSignal
                    ? 'Mic Audio OK'
                    : 'Mic Silent'}
                </span>
              </div>
              <span className={`font-bold flex items-center gap-1 ${
                hasMicSignal && hasAiAudio ? 'text-rose-600 animate-pulse' : 'text-amber-700'
              }`}>
                <Radio className="w-3.5 h-3.5" />
                <span>{hasMicSignal && hasAiAudio ? 'REC (Both Sides)' : 'REC (Waiting for Both Sides)'}</span>
              </span>
            </div>
          )}
        </div>

        {/* Truthful Per-Language Speech Recognition (STT) & Prompt TTS Capability Notice */}
        {(() => {
          const activeCap = speechCaps?.[language];
          const sttLang = language === 'hi' ? 'hi-IN' : language === 'mr' ? 'mr-IN' : 'en-IN';
          if (!activeCap && !sttError && !ttsError) return null;
          const hasLimitation = activeCap && !activeCap.native_voice_available;
          return (
            <div className={`px-6 py-2 border-b text-[11px] space-y-0.5 ${
              sttError || ttsError
                ? 'bg-rose-50 border-rose-200 text-rose-800'
                : hasLimitation
                ? 'bg-amber-50 border-amber-200 text-amber-900'
                : 'bg-slate-50 border-slate-200 text-slate-600'
            }`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span>
                  <strong>Prompt Audio (TTS):</strong>{' '}
                  {activeCap?.native_voice_available
                    ? `${activeCap.voice_name} (recordable ${language.toUpperCase()})`
                    : activeCap?.limitation || `Native ${language.toUpperCase()} prompt voice unavailable; text input remains available`}
                </span>
                <span>
                  <strong>Speech Input (STT):</strong>{' '}
                  {sttError
                    ? `Attention (${sttLang})`
                    : `${sttLang} (${!speechSupported || sttFatalRef ? 'Captured Mic Audio -> Server STT' : 'Live Mic + Server STT'})`}
                </span>
              </div>
              {sttError && <p className="font-semibold text-rose-700">{sttError}</p>}
              {ttsError && <p className="font-semibold text-rose-700">{ttsError}</p>}
            </div>
          );
        })()}

        {/* Turn-Taking Dynamic Lifecycle Banner */}
        {callStatus !== 'IDLE' && (
          <div className="bg-slate-50 border-b border-slate-200 px-6 py-2.5 flex items-center justify-between text-xs transition-all">
            <div className="flex items-center gap-2.5">
              {callStatus === 'CONNECTING' && (
                <>
                  <span className="relative flex h-2.5 w-2.5">
                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-amber-400 opacity-75"></span>
                    <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-amber-500"></span>
                  </span>
                  <span className="font-bold text-amber-900">Ringing handset... (Dialing {activePatientName})</span>
                </>
              )}

              {callStatus === 'AI_SPEAKING' && (
                <>
                  <span className="flex items-center gap-1">
                    <span className="w-1.5 h-3 bg-indigo-600 rounded-full animate-bounce"></span>
                    <span className="w-1.5 h-4 bg-indigo-500 rounded-full animate-bounce delay-75"></span>
                    <span className="w-1.5 h-2.5 bg-indigo-600 rounded-full animate-bounce delay-150"></span>
                  </span>
                  <span className="font-bold text-indigo-900">AI Care Companion Speaking (Mic muted to prevent echo)</span>
                </>
              )}

              {callStatus === 'LISTENING' && (
                <>
                  <span className="relative flex h-3 w-3">
                    <span className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-75 ${isTurnRecording ? 'bg-emerald-400' : 'bg-slate-400'}`}></span>
                    <span className={`relative inline-flex rounded-full h-3 w-3 ${isTurnRecording ? 'bg-emerald-500' : 'bg-slate-500'}`}></span>
                  </span>
                  <span className="font-bold text-emerald-900 flex items-center gap-1">
                    <Mic className={`w-3.5 h-3.5 ${isTurnRecording ? 'text-emerald-600 animate-pulse' : 'text-slate-500'}`} />
                    <span>
                      {isTurnRecording
                        ? speechDetectedInTurn
                          ? 'Listening & capturing your voice... Pause or click "Finish speaking"'
                          : 'Listening for your voice... Speak now, or type your answer below'
                        : 'Ready for your reply — Click "Speak your answer" or type below'}
                    </span>
                  </span>
                </>
              )}

              {callStatus === 'PROCESSING' && (
                <>
                  <Loader2 className="w-3.5 h-3.5 text-amber-600 animate-spin" />
                  <span className="font-bold text-amber-900">Processing Clinical Turn & Analyzing Speech...</span>
                </>
              )}

              {callStatus === 'COMPLETED' && (
                <>
                  <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                  <span className="font-bold text-slate-800">Call Completed · Recovery Data Recorded</span>
                </>
              )}

              {callStatus === 'ERROR' && (
                <>
                  <AlertCircle className="w-4 h-4 text-rose-600" />
                  <span className="font-bold text-rose-900">Telephony Disconnected</span>
                </>
              )}
            </div>

            <div className="flex items-center gap-3">
              <span className="font-mono text-[11px] text-slate-500 flex items-center gap-1">
                <Clock className="w-3.5 h-3.5 text-slate-400" />
                {formatTimer(callDuration)}
              </span>
              <span className="text-[10px] text-indigo-700 bg-indigo-100/70 px-2 py-0.5 rounded-md font-semibold">
                Turn {turnIndex} · {stepKey}
              </span>
            </div>
          </div>
        )}

        {/* Live Speech Interim Wave Bar */}
        {callStatus === 'LISTENING' && interimTranscript && (
          <div className="bg-emerald-50 border-b border-emerald-100 px-6 py-2 flex items-center justify-between text-xs text-emerald-900 animate-pulse">
            <span className="flex items-center gap-1.5 font-medium">
              <Mic className="w-3 h-3 text-emerald-600 shrink-0" />
              <span>Hearing: <em>"{interimTranscript}"</em></span>
            </span>
            <span className="text-[10px] bg-emerald-200/60 px-2 py-0.5 rounded-full font-semibold">
              Live Speech Input
            </span>
          </div>
        )}

        {/* Silence Timeout Notification */}
        {callStatus === 'LISTENING' && silencePromptVisible && (
          <div className="bg-amber-50 border-b border-amber-200 px-6 py-2 text-xs text-amber-800 flex items-center justify-between">
            <span className="flex items-center gap-1.5">
              <Info className="w-3.5 h-3.5 text-amber-600 shrink-0" />
              <span>No speech detected yet. Click Speak your answer when ready, type below, or repeat the question.</span>
            </span>
            <button
              onClick={handleRepeatQuestion}
              className="text-[11px] font-bold text-indigo-700 underline hover:text-indigo-900"
            >
              Repeat Question
            </button>
          </div>
        )}

        {/* Microphone Permission / Hardware / Silence Warning */}
        {(micPermissionDenied || micAccessError || micDisconnected || micOsMuted) && (
          <div className="bg-rose-50 border-b border-rose-200 px-6 py-2 text-xs text-rose-800 flex items-center justify-between">
            <span className="flex items-center gap-1.5">
              <AlertCircle className="w-3.5 h-3.5 text-rose-600 shrink-0" />
              <span>
                {micDisconnected
                  ? 'Microphone disconnected mid-call. Patient voice is not being recorded.'
                  : micOsMuted
                  ? 'Microphone appears muted by OS or headset hardware switch.'
                  : micAccessError || 'Microphone permission denied by browser. Quick replies work, but patient voice will not be recorded.'}
              </span>
            </span>
          </div>
        )}

        {/* Live Conversation Transcript Area */}
        <div className="flex-1 overflow-y-auto p-6 space-y-4 custom-scrollbar bg-slate-100/50 min-h-[260px] max-h-[340px]">
          {turnsHistory.length === 0 ? (
            <div className="h-full flex flex-col items-center justify-center text-center p-8 text-slate-400">
              <Phone className="w-12 h-12 text-slate-300 mb-2 stroke-1" />
              <p className="font-semibold text-slate-700 text-sm">Automated Voice Recovery Monitoring</p>
              <p className="text-xs max-w-sm mt-1 text-slate-500">
                Click <strong>"Start Check-in Call"</strong> above to launch an interactive, turn-based post-discharge conversation for {activePatientName}.
              </p>
              <div className="mt-4 p-3 bg-emerald-50 border border-emerald-200/80 rounded-xl text-[11px] text-emerald-800 max-w-md text-left flex items-start gap-2">
                <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
                <span>
                  <strong>Full Voice Lifecycle:</strong> AI speaks complete phrases, pauses, listens for your speech via browser microphone, processes your reply, and delivers appropriate clinical follow-ups.
                </span>
              </div>
            </div>
          ) : (
            turnsHistory.map((t, idx) => (
              <div key={idx} className="space-y-2">
                {/* Agent Turn */}
                {t.agent && (
                  <div className="flex items-start space-x-2.5">
                    <div className="w-7 h-7 rounded-full bg-indigo-600 text-white flex items-center justify-center shrink-0 text-xs font-bold shadow-xs">
                      AI
                    </div>
                    <div className="bg-white border border-indigo-100 rounded-2xl rounded-tl-xs px-4 py-3 shadow-xs max-w-[85%] text-slate-800 text-xs leading-relaxed">
                      <div className="flex items-center justify-between mb-1 text-[10px] text-slate-400">
                        <span className="font-semibold text-indigo-600 uppercase tracking-wider">{t.step}</span>
                        <span>{t.timestamp}</span>
                      </div>
                      <p className="text-slate-800 font-medium">{t.agent}</p>
                    </div>
                  </div>
                )}

                {/* Patient Turn */}
                {t.patient && (
                  <div className="flex items-start justify-end space-x-2.5">
                    <div className="bg-indigo-600 text-white rounded-2xl rounded-tr-xs px-4 py-3 shadow-xs max-w-[85%] text-xs leading-relaxed">
                      <div className="flex items-center justify-between gap-2 mb-1 text-[10px] text-indigo-200">
                        <span className="font-semibold">
                          {t.inputMethod === 'typed' ? 'Typed by patient' : 'Recorded voice (mic)'}
                        </span>
                        <span>{t.timestamp}</span>
                      </div>
                      <p className="font-normal">{t.patient}</p>
                    </div>
                    <div className="w-7 h-7 rounded-full bg-slate-700 text-white flex items-center justify-center shrink-0 text-xs font-bold shadow-xs">
                      PT
                    </div>
                  </div>
                )}
              </div>
            ))
          )}

          {/* Alert Callouts */}
          {alertsTriggered.length > 0 && (
            <div className="p-3 bg-rose-50 border border-rose-200 rounded-xl text-xs space-y-1">
              <div className="flex items-center space-x-2 text-rose-700 font-bold">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>Clinical Escalation Alert Triggered:</span>
              </div>
              {alertsTriggered.map((a, i) => (
                <p key={i} className="text-rose-600 pl-6 text-[11px]">
                  • <strong>{a.title}</strong>: {a.reason}
                </p>
              ))}
            </div>
          )}

          {/* Post-Call Clinical Summary Card */}
          {callStatus === 'COMPLETED' && (
            <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3">
              <div className="flex items-center justify-between border-b border-slate-100 pb-2">
                <span className="font-bold text-xs text-slate-800 flex items-center gap-1.5">
                  <Activity className="w-4 h-4 text-indigo-600" />
                  Clinical Session Summary
                </span>
                <span className="text-[11px] font-semibold text-emerald-700 bg-emerald-50 px-2.5 py-0.5 rounded-full border border-emerald-200">
                  {clinicalSummary.disposition} ({formatTimer(callDuration)})
                </span>
              </div>

              <div className="grid grid-cols-3 gap-3 text-xs">
                <div className="p-2.5 bg-slate-50 rounded-xl">
                  <span className="text-[10px] text-slate-500 font-semibold block uppercase">Vitals Recorded</span>
                  <div className="mt-1 space-y-0.5">
                    <p className="font-bold text-slate-800">SpO2: {clinicalSummary.vitals.SpO2 || 'Not provided'}</p>
                    <p className="font-bold text-slate-800">BP: {clinicalSummary.vitals.BP || 'Not provided'}</p>
                  </div>
                </div>

                <div className="p-2.5 bg-slate-50 rounded-xl">
                  <span className="text-[10px] text-slate-500 font-semibold block uppercase">Symptoms</span>
                  <div className="mt-1 space-y-0.5">
                    <p className="font-bold text-slate-800">Pain: {clinicalSummary.symptoms.Pain || 'Not assessed'}</p>
                    <p className="text-slate-600 text-[11px]">{clinicalSummary.symptoms.Breathlessness || 'Breathlessness: Not assessed'}</p>
                    {clinicalSummary.symptoms.Comparison && (
                      <p className="text-emerald-700 text-[11px] font-medium capitalize">
                        Status vs yesterday: {clinicalSummary.symptoms.Comparison}
                      </p>
                    )}
                  </div>
                </div>

                <div className="p-2.5 bg-slate-50 rounded-xl">
                  <span className="text-[10px] text-slate-500 font-semibold block uppercase">Medication</span>
                  <div className="mt-1 space-y-0.5">
                    <p className="font-bold text-slate-800">
                      {clinicalSummary.medication.status ? `Status: ${clinicalSummary.medication.status}` : 'Not recorded yet'}
                    </p>
                    <p className="text-slate-600 text-[11px]">
                      {clinicalSummary.medication.name || 'No medication dose logged'}
                    </p>
                  </div>
                </div>
              </div>

              {/* Call Audio Recording Playback (CV-08) */}
              <div className="p-3 bg-indigo-50/60 border border-indigo-100 rounded-xl space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-bold text-indigo-900 flex items-center gap-1.5">
                    <Volume2 className="w-3.5 h-3.5 text-indigo-600" />
                    <span>
                      {recordingLifecycle === 'READY'
                        ? recordedBothSides
                          ? 'Saved Call Audio Recording (Both Sides)'
                          : 'Saved Call Audio Recording (One Side Only)'
                        : 'Saved Call Audio Recording'}
                    </span>
                  </span>
                  {recordingLifecycle === 'READY' ? (
                    recordedBothSides ? (
                      <span className="text-[10px] font-semibold text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded-full border border-emerald-200">
                        ✓ Both Sides Captured
                      </span>
                    ) : (
                      <span className="text-[10px] font-semibold text-amber-800 bg-amber-50 px-2 py-0.5 rounded-full border border-amber-200">
                        ⚠ Patient Mic Audio Missing
                      </span>
                    )
                  ) : recordingLifecycle === 'PROCESSING' || recordingLifecycle === 'RECORDING' ? (
                    <span className="text-[10px] font-semibold text-amber-700 bg-amber-50 px-2 py-0.5 rounded-full border border-amber-200 animate-pulse">
                      Processing recording...
                    </span>
                  ) : recordingLifecycle === 'FAILED' ? (
                    <span className="text-[10px] font-semibold text-rose-700 bg-rose-50 px-2 py-0.5 rounded-full border border-rose-200">
                      Recording failed
                    </span>
                  ) : recordingLifecycle === 'CONSENT_DECLINED' ? (
                    <span className="text-[10px] font-semibold text-slate-600 bg-slate-100 px-2 py-0.5 rounded-full border border-slate-200">
                      Consent declined
                    </span>
                  ) : (
                    <span className="text-[10px] font-semibold text-slate-500 bg-slate-100 px-2 py-0.5 rounded-full">
                      No recording
                    </span>
                  )}
                </div>
                {recordingErrorMsg && (recordingLifecycle === 'FAILED' || (recordingLifecycle === 'READY' && !recordedBothSides)) && (
                  <p className={`text-[11px] ${recordingLifecycle === 'FAILED' ? 'text-rose-700' : 'text-amber-800'}`}>
                    {recordingErrorMsg}
                  </p>
                )}
                {sessionId && recordingLifecycle === 'READY' && (
                  <AuthenticatedAudioPlayer
                    token={token}
                    recordingId={recordingId}
                    sessionId={sessionId}
                    autoFetch
                  />
                )}
              </div>
            </div>
          )}
        </div>

        {/* Patient Response Options & Controls */}
        <div className="p-4 bg-white border-t border-slate-200 space-y-3">
          {/* Preserved Audio Clip When STT Needs Retry */}
          {failedTurnAudioUrl && callStatus !== 'IDLE' && callStatus !== 'COMPLETED' && (
            <div className="bg-amber-50 border border-amber-200 rounded-xl p-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex items-center gap-2 min-w-0">
                <Play className="w-3.5 h-3.5 text-amber-700 shrink-0" />
                <span className="font-semibold text-amber-900">Captured audio saved:</span>
                <audio controls src={failedTurnAudioUrl} className="h-7 max-w-[210px]" />
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={handleRetryFailedAudio}
                  disabled={callStatus === 'PROCESSING'}
                  className="bg-amber-600 hover:bg-amber-700 disabled:bg-slate-300 text-white text-[11px] font-semibold px-2.5 py-1 rounded-lg transition-colors"
                >
                  Retry Recognition
                </button>
                <button
                  type="button"
                  onClick={clearFailedTurnAudio}
                  className="bg-white hover:bg-slate-100 border border-amber-300 text-amber-900 text-[11px] font-semibold px-2 py-1 rounded-lg"
                >
                  Discard
                </button>
              </div>
            </div>
          )}

          {/* Primary Controls: Speak Your Answer OR Type & Send */}
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
            {isTurnRecording ? (
              <button
                type="button"
                onClick={() => finishVoiceAnswerCapture('manual')}
                disabled={callStatus === 'IDLE' || callStatus === 'COMPLETED' || callStatus === 'PROCESSING' || callStatus === 'CONNECTING' || isMuted}
                className="bg-rose-600 hover:bg-rose-700 disabled:bg-slate-300 text-white text-xs font-semibold px-3.5 py-2 rounded-xl flex items-center justify-center gap-1.5 transition-colors shrink-0 shadow-xs"
              >
                <span className="h-2 w-2 rounded-full bg-white animate-pulse" />
                <span>Finish speaking</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={startListening}
                disabled={callStatus === 'IDLE' || callStatus === 'COMPLETED' || callStatus === 'PROCESSING' || callStatus === 'CONNECTING' || callStatus === 'AI_SPEAKING' || isMuted}
                className="bg-emerald-600 hover:bg-emerald-700 disabled:bg-slate-300 text-white text-xs font-semibold px-3.5 py-2 rounded-xl flex items-center justify-center gap-1.5 transition-colors shrink-0 shadow-xs"
              >
                <Mic className="w-3.5 h-3.5" />
                <span>Speak your answer</span>
              </button>
            )}

            <div className="flex-1 flex items-center space-x-2">
              <input
                type="text"
                placeholder={
                  callStatus === 'AI_SPEAKING'
                    ? 'AI is speaking... Please wait for question to finish'
                    : callStatus === 'PROCESSING'
                    ? 'Processing your reply...'
                    : callStatus === 'COMPLETED'
                    ? 'Call ended. Start a new call above to begin another check-in.'
                    : callStatus === 'IDLE'
                    ? 'Start check-in call above to begin...'
                    : `Type your reply in ${language === 'mr' ? 'Marathi' : language === 'hi' ? 'Hindi' : 'English'} or click Speak your answer...`
                }
                value={userSpeechInput}
                disabled={callStatus === 'IDLE' || callStatus === 'COMPLETED' || callStatus === 'PROCESSING' || callStatus === 'CONNECTING' || callStatus === 'AI_SPEAKING'}
                onChange={(e) => setUserSpeechInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleSendSpeech(userSpeechInput, 'typed')}
                className="flex-1 border border-slate-300 rounded-xl px-3.5 py-2 text-xs focus:outline-hidden focus:ring-2 focus:ring-indigo-500 disabled:bg-slate-100 disabled:text-slate-400"
              />
              <button
                type="button"
                onClick={() => handleSendSpeech(userSpeechInput, 'typed')}
                disabled={callStatus === 'IDLE' || callStatus === 'COMPLETED' || callStatus === 'PROCESSING' || callStatus === 'AI_SPEAKING' || !userSpeechInput.trim()}
                className="bg-indigo-600 hover:bg-indigo-700 disabled:bg-slate-300 text-white text-xs font-semibold px-3.5 py-2 rounded-xl flex items-center gap-1.5 transition-colors shrink-0"
              >
                <Send className="w-3.5 h-3.5" />
                <span>Send</span>
              </button>
            </div>
          </div>

          {/* Optional Prepared Suggestions (Collapsed by default so conversation uses real voice or typed text) */}
          {callStatus !== 'IDLE' && callStatus !== 'COMPLETED' && (
            <details className="text-[11px] text-slate-500">
              <summary className="cursor-pointer font-semibold text-slate-500 hover:text-indigo-700 flex items-center gap-1 select-none">
                <ChevronDown className="w-3.5 h-3.5" />
                <Sparkles className="w-3 h-3 text-indigo-500" />
                <span>Optional suggested replies ({language.toUpperCase()})</span>
              </summary>
              <div className="flex flex-wrap gap-1.5 mt-2">
                {(quickResponses[stepKey]?.[language] || quickResponses[stepKey]?.['en'] || [
                  'Yes', 'No', 'I am feeling better today', 'Doctor se baat karao'
                ]).map((chip, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => handleSendSpeech(chip, 'typed')}
                    disabled={callStatus === 'PROCESSING' || callStatus === 'AI_SPEAKING'}
                    className="text-[11px] bg-slate-100 hover:bg-indigo-50 hover:text-indigo-700 hover:border-indigo-300 border border-slate-200 text-slate-700 px-2.5 py-1 rounded-lg transition-colors disabled:opacity-50"
                  >
                    &quot;{chip}&quot;
                  </button>
                ))}
              </div>
            </details>
          )}

          {/* Carrier Failure Simulation Testing Bar */}
          {callStatus !== 'IDLE' && callStatus !== 'COMPLETED' && (
            <div className="bg-slate-50 border border-slate-200 rounded-xl p-2.5">
              <div className="flex items-center justify-between mb-2">
                <span className="text-[11px] font-bold text-slate-700 flex items-center gap-1">
                  <Radio className="w-3.5 h-3.5 text-amber-600" />
                  Telephony Carrier Scenarios:
                </span>
                <span className="text-[10px] text-slate-400">In-browser simulation</span>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <button
                  onClick={() => handleSimulateCallDisposition('NO_ANSWER')}
                  className="py-1.5 px-2 bg-white hover:bg-amber-50 border border-slate-200 hover:border-amber-300 text-slate-700 hover:text-amber-800 rounded-lg text-[11px] font-semibold transition-colors"
                >
                  Simulate No Answer
                </button>
                <button
                  onClick={() => handleSimulateCallDisposition('BUSY')}
                  className="py-1.5 px-2 bg-white hover:bg-amber-50 border border-slate-200 hover:border-amber-300 text-slate-700 hover:text-amber-800 rounded-lg text-[11px] font-semibold transition-colors"
                >
                  Simulate Busy Line
                </button>
                <button
                  onClick={() => handleSimulateCallDisposition('UNREACHABLE')}
                  className="py-1.5 px-2 bg-white hover:bg-amber-50 border border-slate-200 hover:border-amber-300 text-slate-700 hover:text-amber-800 rounded-lg text-[11px] font-semibold transition-colors"
                >
                  Simulate Unavailable
                </button>
              </div>
            </div>
          )}

        </div>
      </div>
    </div>
  );
};
