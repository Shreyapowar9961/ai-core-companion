import { apiClient } from '../api/client';

export interface RecorderStartResult {
  active: boolean;
  micCaptured: boolean;
  micStatus: 'active' | 'denied' | 'unavailable';
  error: string | null;
}

export interface RecorderTelemetry {
  micLevel: number;
  hasMicSignal: boolean;
  hasAiAudio: boolean;
  micDisconnected: boolean;
  micOsMuted: boolean;
}

export interface RecorderStopResult {
  blob: Blob | null;
  channels: number;
  capturesBothSides: boolean;
  hasMicAudio: boolean;
  hasAiAudio: boolean;
  micPeakRms: number;
  aiPeakRms: number;
  error: string | null;
}

export interface CapturedTurnAudio {
  wavBlob: Blob;
  peakRms: number;
  durationMs: number;
}

function encodeMonoWavFromFloatChunks(chunks: Float32Array[], sourceSampleRate: number): Blob {
  const totalLen = chunks.reduce((acc, c) => acc + c.length, 0);
  const targetRate = 16000;
  const ratio = Math.max(1, sourceSampleRate / targetRate);
  const outLength = Math.max(1, Math.floor(totalLen / ratio));

  // Flatten first
  const merged = new Float32Array(totalLen);
  let offset = 0;
  for (const c of chunks) {
    merged.set(c, offset);
    offset += c.length;
  }

  // Resample cleanly to 16kHz 16-bit PCM
  const pcm = new Int16Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const srcIdx = Math.min(totalLen - 1, Math.floor(i * ratio));
    const clamped = Math.max(-1, Math.min(1, merged[srcIdx] || 0));
    pcm[i] = clamped < 0 ? Math.round(clamped * 0x8000) : Math.round(clamped * 0x7fff);
  }

  const buffer = new ArrayBuffer(44 + pcm.byteLength);
  const view = new DataView(buffer);
  const writeStr = (pos: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(pos + i, s.charCodeAt(i));
  };
  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + pcm.byteLength, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true); // PCM subchunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, targetRate, true);
  view.setUint32(28, targetRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, 'data');
  view.setUint32(40, pcm.byteLength, true);
  new Int16Array(buffer, 44).set(pcm);

  return new Blob([buffer], { type: 'audio/wav' });
}

/**
 * DualChannelCallRecorder
 * Mixes BOTH sides of an active integrated browser call into ONE private recording:
 *   1) Remote / AI Companion audio prompts (synthesized MP3/WAV decoded via AudioContext,
 *      routed cleanly to BOTH headphones/speakers and the mixed recording bus).
 *   2) Patient microphone stream (routed via GainNode -> Turn PCM Processor -> Compressor -> Recording bus,
 *      plus a 0-gain silent pull to AudioContext.destination so Chromium always renders
 *      microphone frames even during pauses and when wearing headphones).
 */
export class DualChannelCallRecorder {
  private audioCtx: AudioContext | null = null;
  private mixDest: MediaStreamAudioDestinationNode | null = null;
  private mixCompressor: DynamicsCompressorNode | null = null;
  private micStream: MediaStream | null = null;
  private micSource: MediaStreamAudioSourceNode | null = null;
  private micGain: GainNode | null = null;
  private turnProcessor: ScriptProcessorNode | null = null;
  private micSilentPullGain: GainNode | null = null;
  private micAnalyser: AnalyserNode | null = null;
  private mediaRecorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private activeSource: AudioBufferSourceNode | null = null;
  private levelPollInterval: any = null;

  private isRecording = false;
  private isMicMuted = false;
  private micCaptured = false;
  private micDisconnected = false;
  private micOsMuted = false;
  private micSignalFrames = 0;
  private micPeakRms = 0;
  private aiPromptsPlayed = 0;
  private aiPeakRms = 0;
  private recordingError: string | null = null;
  private onTelemetryCb: ((t: RecorderTelemetry) => void) | null = null;

  // Per-turn spoken capture state (feeds Speech-to-Text when active)
  private capturingTurn = false;
  private turnPcmChunks: Float32Array[] = [];
  private turnPeakRms = 0;
  private turnSpeechDetected = false;
  private turnLastSpeechAt = 0;
  private turnAutoStopFired = false;
  private turnStartedAt = 0;
  private onTurnSpeechStartCb: (() => void) | null = null;
  private onTurnAutoSilenceEndCb: (() => void) | null = null;

  public setTelemetryListener(cb: ((t: RecorderTelemetry) => void) | null): void {
    this.onTelemetryCb = cb;
  }

  /** Must be called synchronously inside user click before any async awaits so AudioContext unlocks cleanly. */
  public prepareContextSync(): void {
    if (typeof window === 'undefined') return;
    const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
    if (!AudioCtx) return;
    if (!this.audioCtx || this.audioCtx.state === 'closed') {
      try {
        this.audioCtx = new AudioCtx();
      } catch {
        this.audioCtx = null;
      }
    }
    if (this.audioCtx && this.audioCtx.state === 'suspended') {
      this.audioCtx.resume().catch(() => {});
    }
  }

  public setMicMuted(muted: boolean): void {
    this.isMicMuted = muted;
    if (this.micGain && this.audioCtx) {
      this.micGain.gain.setValueAtTime(muted ? 0 : 2.8, this.audioCtx.currentTime);
    }
  }

  private emitTelemetry(micLevel: number): void {
    if (!this.onTelemetryCb) return;
    this.onTelemetryCb({
      micLevel,
      hasMicSignal: this.micSignalFrames > 0,
      hasAiAudio: this.aiPromptsPlayed > 0,
      micDisconnected: this.micDisconnected,
      micOsMuted: this.micOsMuted,
    });
  }

  public async start(
    consentGranted: boolean,
    options?: { headphonesMode?: boolean }
  ): Promise<RecorderStartResult> {
    const existingPreparedCtx = this.audioCtx && this.audioCtx.state !== 'closed' ? this.audioCtx : null;
    if (existingPreparedCtx) {
      // Preserve synchronously created context across cleanup
      this.audioCtx = null;
    }
    this.cleanup();
    this.chunks = [];
    this.recordingError = null;
    this.micCaptured = false;
    this.micDisconnected = false;
    this.micOsMuted = false;
    this.isMicMuted = false;
    this.micSignalFrames = 0;
    this.micPeakRms = 0;
    this.aiPromptsPlayed = 0;
    this.aiPeakRms = 0;
    this.cancelTurnCapture();

    const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
    if (existingPreparedCtx) {
      this.audioCtx = existingPreparedCtx;
    } else if (AudioCtx) {
      try {
        this.audioCtx = new AudioCtx();
      } catch (e: any) {
        this.recordingError = e?.message || 'Unable to initialize Web Audio context.';
      }
    }

    if (this.audioCtx) {
      try {
        if (this.audioCtx.state === 'suspended') {
          await this.audioCtx.resume();
        }
        this.mixDest = this.audioCtx.createMediaStreamDestination();
        this.mixCompressor = this.audioCtx.createDynamicsCompressor();
        this.mixCompressor.threshold.value = -20;
        this.mixCompressor.knee.value = 16;
        this.mixCompressor.ratio.value = 4;
        this.mixCompressor.attack.value = 0.003;
        this.mixCompressor.release.value = 0.15;
        this.mixCompressor.connect(this.mixDest);
      } catch (e: any) {
        this.recordingError = e?.message || 'Unable to initialize audio mixing pipeline.';
      }
    }

    if (!consentGranted) {
      this.isRecording = false;
      return { active: false, micCaptured: false, micStatus: 'unavailable', error: null };
    }

    let micStatus: 'active' | 'denied' | 'unavailable' = 'unavailable';
    const headphonesMode = options?.headphonesMode !== false;

    // Acquire microphone BEFORE the first prompt plays
    if (typeof navigator !== 'undefined' && navigator.mediaDevices?.getUserMedia) {
      try {
        try {
          this.micStream = await navigator.mediaDevices.getUserMedia({
            audio: headphonesMode
              ? { echoCancellation: false, noiseSuppression: false, autoGainControl: true }
              : { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
          });
        } catch {
          this.micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        }

        const track = this.micStream.getAudioTracks()[0];
        if (!track) {
          this.recordingError = 'No microphone audio track was returned by the browser.';
        } else {
          micStatus = 'active';
          this.micOsMuted = Boolean(track.muted);
          track.onended = () => {
            this.micDisconnected = true;
            this.emitTelemetry(0);
          };
          track.onmute = () => {
            this.micOsMuted = true;
            this.emitTelemetry(0);
          };
          track.onunmute = () => {
            this.micOsMuted = false;
            this.emitTelemetry(0);
          };

          if (this.audioCtx && this.mixCompressor) {
            this.micSource = this.audioCtx.createMediaStreamSource(this.micStream);
            this.micGain = this.audioCtx.createGain();
            this.micGain.gain.value = 2.8;

            this.micAnalyser = this.audioCtx.createAnalyser();
            this.micAnalyser.fftSize = 1024;

            // Inline PCM pass-through node feeds BOTH per-turn STT WAV capture AND main recording mix
            this.turnProcessor = this.audioCtx.createScriptProcessor(4096, 1, 1);
            this.turnProcessor.onaudioprocess = (ev) => {
              const input = ev.inputBuffer.getChannelData(0);
              const output = ev.outputBuffer.getChannelData(0);
              output.set(input);

              if (this.capturingTurn && !this.isMicMuted && !this.micDisconnected) {
                this.turnPcmChunks.push(new Float32Array(input));
                let sumSq = 0;
                for (let i = 0; i < input.length; i++) {
                  sumSq += input[i] * input[i];
                }
                const chunkRms = Math.sqrt(sumSq / input.length);
                if (chunkRms > this.turnPeakRms) this.turnPeakRms = chunkRms;

                const now = Date.now();
                if (chunkRms >= 0.015) {
                  if (!this.turnSpeechDetected) {
                    this.turnSpeechDetected = true;
                    this.onTurnSpeechStartCb?.();
                  }
                  this.turnLastSpeechAt = now;
                } else if (
                  this.turnSpeechDetected &&
                  !this.turnAutoStopFired &&
                  now - this.turnLastSpeechAt >= 1800
                ) {
                  this.turnAutoStopFired = true;
                  this.onTurnAutoSilenceEndCb?.();
                }
              }
            };

            this.micSource.connect(this.micGain);
            this.micGain.connect(this.turnProcessor);
            this.turnProcessor.connect(this.micAnalyser);
            this.micAnalyser.connect(this.mixCompressor);

            // Zero-gain pull node to destination keeps Chromium WebAudio pulling mic frames during silence
            this.micSilentPullGain = this.audioCtx.createGain();
            this.micSilentPullGain.gain.value = 0;
            this.micGain.connect(this.micSilentPullGain);
            this.micSilentPullGain.connect(this.audioCtx.destination);

            this.micCaptured = true;
            this.startMicLevelMonitor();
          }
        }
      } catch (err: any) {
        const name = err?.name || '';
        micStatus = name === 'NotAllowedError' || name === 'PermissionDeniedError' ? 'denied' : 'unavailable';
        this.recordingError = err?.message || 'Microphone access was denied or unavailable.';
      }
    } else {
      this.recordingError = 'Browser microphone API (getUserMedia) is unavailable.';
    }

    // Start MediaRecorder BEFORE first prompt plays
    if (typeof window !== 'undefined' && window.MediaRecorder && this.mixDest) {
      try {
        const preferredMime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
          ? 'audio/webm;codecs=opus'
          : MediaRecorder.isTypeSupported('audio/webm')
          ? 'audio/webm'
          : '';
        const mr = preferredMime
          ? new MediaRecorder(this.mixDest.stream, { mimeType: preferredMime })
          : new MediaRecorder(this.mixDest.stream);

        mr.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) {
            this.chunks.push(ev.data);
          }
        };
        mr.start(250);
        this.mediaRecorder = mr;
        this.isRecording = true;
      } catch (err: any) {
        this.recordingError = err?.message || 'Browser MediaRecorder failed to start.';
        this.isRecording = false;
      }
    } else if (!this.recordingError) {
      this.recordingError = 'Browser MediaRecorder API is not supported in this browser.';
    }

    return {
      active: this.isRecording,
      micCaptured: this.micCaptured,
      micStatus,
      error: this.recordingError,
    };
  }

  public beginTurnCapture(callbacks?: {
    onSpeechDetected?: () => void;
    onAutoSilenceEnd?: () => void;
  }): boolean {
    this.turnPcmChunks = [];
    this.turnPeakRms = 0;
    this.turnSpeechDetected = false;
    this.turnAutoStopFired = false;
    this.turnLastSpeechAt = Date.now();
    this.turnStartedAt = Date.now();
    this.onTurnSpeechStartCb = callbacks?.onSpeechDetected || null;
    this.onTurnAutoSilenceEndCb = callbacks?.onAutoSilenceEnd || null;
    const ready = Boolean(this.micStream && !this.micDisconnected && this.micCaptured);
    this.capturingTurn = ready;
    return ready;
  }

  public cancelTurnCapture(): void {
    this.capturingTurn = false;
    this.turnPcmChunks = [];
    this.onTurnSpeechStartCb = null;
    this.onTurnAutoSilenceEndCb = null;
  }

  public finishTurnCapture(): CapturedTurnAudio | null {
    this.capturingTurn = false;
    this.onTurnSpeechStartCb = null;
    this.onTurnAutoSilenceEndCb = null;
    if (this.turnPcmChunks.length === 0) return null;
    const sr = this.audioCtx?.sampleRate || 48000;
    const wavBlob = encodeMonoWavFromFloatChunks(this.turnPcmChunks, sr);
    const res: CapturedTurnAudio = {
      wavBlob,
      peakRms: this.turnPeakRms,
      durationMs: Math.max(100, Date.now() - this.turnStartedAt),
    };
    this.turnPcmChunks = [];
    return res;
  }

  private startMicLevelMonitor(): void {
    if (this.levelPollInterval) {
      clearInterval(this.levelPollInterval);
    }
    const buf = this.micAnalyser ? new Float32Array(this.micAnalyser.fftSize) : null;
    this.levelPollInterval = setInterval(() => {
      if (!this.micAnalyser || !buf) return;
      this.micAnalyser.getFloatTimeDomainData(buf);
      let sumSq = 0;
      for (let i = 0; i < buf.length; i++) {
        sumSq += buf[i] * buf[i];
      }
      const rms = Math.sqrt(sumSq / buf.length);
      if (!this.isMicMuted && !this.micDisconnected && rms >= 0.008) {
        this.micSignalFrames += 1;
        if (rms > this.micPeakRms) {
          this.micPeakRms = rms;
        }
      }
      this.emitTelemetry(Math.min(1, rms * 5));
    }, 80);
  }

  public stopAiPlayback(): void {
    if (this.activeSource) {
      try {
        this.activeSource.onended = null;
        this.activeSource.stop();
        this.activeSource.disconnect();
      } catch {
        // Already stopped
      }
      this.activeSource = null;
    }
  }

  /**
   * Plays a recordable Indian-voice TTS prompt through headphones/speakers AND feeds
   * the exact decoded PCM buffer into the mixed recording bus. Never silently uses en-US for MR/HI.
   */
  public async playAiPrompt(
    textToSpeak: string,
    langCode: 'en' | 'hi' | 'mr',
    token: string | null | undefined,
    speechEnabled: boolean,
    callbacks: {
      onStart: (meta: { provider: string; voiceName: string; nativeLanguage: boolean }) => void;
      onEnd: () => void;
      onTtsError?: (msg: string) => void;
    }
  ): Promise<void> {
    this.stopAiPlayback();
    const cleanText = textToSpeak.replace(/\[.*?\]/g, '').replace(/[*_#]/g, '').trim();
    if (!cleanText) {
      callbacks.onEnd();
      return;
    }

    if (!this.audioCtx || !token) {
      callbacks.onTtsError?.('AudioContext or authentication token unavailable for prompt audio.');
      callbacks.onEnd();
      return;
    }

    try {
      if (this.audioCtx.state === 'suspended') {
        await this.audioCtx.resume();
      }
      const { buffer, provider, voiceName, nativeLanguage } = await apiClient.fetchTtsAudioWithMeta(
        token,
        cleanText,
        langCode
      );
      const audioBuffer = await this.audioCtx.decodeAudioData(buffer.slice(0));

      const chData = audioBuffer.getChannelData(0);
      let peak = 0;
      for (let i = 0; i < chData.length; i += 8) {
        const v = Math.abs(chData[i]);
        if (v > peak) peak = v;
      }

      const source = this.audioCtx.createBufferSource();
      source.buffer = audioBuffer;
      const aiGain = this.audioCtx.createGain();
      aiGain.gain.value = 0.85;
      source.connect(aiGain);

      if (this.mixCompressor) {
        aiGain.connect(this.mixCompressor);
        if (peak > 0.005) {
          this.aiPromptsPlayed += 1;
          if (peak > this.aiPeakRms) this.aiPeakRms = peak;
        }
      }
      if (speechEnabled) {
        aiGain.connect(this.audioCtx.destination);
      }

      this.activeSource = source;
      callbacks.onStart({ provider, voiceName, nativeLanguage });
      this.emitTelemetry(0);

      source.onended = () => {
        if (this.activeSource === source) {
          this.activeSource = null;
        }
        try {
          aiGain.disconnect();
        } catch {
          // Ignore
        }
        callbacks.onEnd();
      };
      source.start(0);
    } catch (err: any) {
      const msg = err?.message || 'Unable to synthesize recordable prompt audio.';
      console.warn('Recordable TTS prompt unavailable:', msg);
      callbacks.onTtsError?.(msg);
      callbacks.onEnd();
    }
  }

  public async stopAndCollectBlob(): Promise<RecorderStopResult> {
    this.stopAiPlayback();
    this.capturingTurn = false;

    const hasMicAudio = this.micCaptured && !this.micDisconnected && this.micSignalFrames > 0;
    const hasAiAudio = this.aiPromptsPlayed > 0;
    const capturesBothSides = hasMicAudio && hasAiAudio;
    const recorder = this.mediaRecorder;
    this.mediaRecorder = null;

    if (!recorder || recorder.state === 'inactive') {
      const existingBlob =
        this.chunks.length > 0 ? new Blob(this.chunks, { type: 'audio/webm' }) : null;
      this.cleanupStreamsOnly();
      return {
        blob: existingBlob && existingBlob.size > 0 ? existingBlob : null,
        channels: capturesBothSides ? 2 : 1,
        capturesBothSides,
        hasMicAudio,
        hasAiAudio,
        micPeakRms: this.micPeakRms,
        aiPeakRms: this.aiPeakRms,
        error: existingBlob && existingBlob.size > 0 ? null : this.recordingError || 'No call audio was captured.',
      };
    }

    // Flush trailing microphone samples so the final spoken word is not truncated
    try {
      if (recorder.state === 'recording') {
        recorder.requestData();
      }
    } catch {
      // Ignore
    }
    await new Promise((r) => setTimeout(r, 420));

    return new Promise((resolve) => {
      recorder.onstop = () => {
        this.isRecording = false;
        const finalHasMic = this.micCaptured && !this.micDisconnected && this.micSignalFrames > 0;
        const finalHasAi = this.aiPromptsPlayed > 0;
        const finalBoth = finalHasMic && finalHasAi;
        const blob =
          this.chunks.length > 0
            ? new Blob(this.chunks, { type: recorder.mimeType || 'audio/webm' })
            : null;
        this.cleanupStreamsOnly();
        if (blob && blob.size > 0) {
          resolve({
            blob,
            channels: finalBoth ? 2 : 1,
            capturesBothSides: finalBoth,
            hasMicAudio: finalHasMic,
            hasAiAudio: finalHasAi,
            micPeakRms: this.micPeakRms,
            aiPeakRms: this.aiPeakRms,
            error: null,
          });
        } else {
          resolve({
            blob: null,
            channels: 1,
            capturesBothSides: false,
            hasMicAudio: false,
            hasAiAudio: finalHasAi,
            micPeakRms: this.micPeakRms,
            aiPeakRms: this.aiPeakRms,
            error: this.recordingError || 'Recorded audio stream was empty.',
          });
        }
      };

      try {
        if (recorder.state === 'recording') {
          recorder.requestData();
        }
        recorder.stop();
      } catch (err: any) {
        this.cleanupStreamsOnly();
        resolve({
          blob: null,
          channels: 1,
          capturesBothSides: false,
          hasMicAudio: false,
          hasAiAudio: hasAiAudio,
          micPeakRms: this.micPeakRms,
          aiPeakRms: this.aiPeakRms,
          error: err?.message || 'Failed to finalize call recording.',
        });
      }
    });
  }

  private cleanupStreamsOnly(): void {
    if (this.levelPollInterval) {
      clearInterval(this.levelPollInterval);
      this.levelPollInterval = null;
    }
    if (this.turnProcessor) {
      try {
        this.turnProcessor.onaudioprocess = null;
        this.turnProcessor.disconnect();
      } catch {
        // Ignore
      }
      this.turnProcessor = null;
    }
    if (this.micSilentPullGain) {
      try {
        this.micSilentPullGain.disconnect();
      } catch {
        // Ignore
      }
      this.micSilentPullGain = null;
    }
    if (this.micAnalyser) {
      try {
        this.micAnalyser.disconnect();
      } catch {
        // Ignore
      }
      this.micAnalyser = null;
    }
    if (this.micGain) {
      try {
        this.micGain.disconnect();
      } catch {
        // Ignore
      }
      this.micGain = null;
    }
    if (this.micSource) {
      try {
        this.micSource.disconnect();
      } catch {
        // Ignore
      }
      this.micSource = null;
    }
    if (this.micStream) {
      this.micStream.getTracks().forEach((t) => t.stop());
      this.micStream = null;
    }
    if (this.mixCompressor) {
      try {
        this.mixCompressor.disconnect();
      } catch {
        // Ignore
      }
      this.mixCompressor = null;
    }
    if (this.audioCtx) {
      this.audioCtx.close().catch(() => {});
      this.audioCtx = null;
    }
    this.mixDest = null;
  }

  public cleanup(): void {
    this.stopAiPlayback();
    this.cancelTurnCapture();
    if (this.mediaRecorder && this.mediaRecorder.state !== 'inactive') {
      try {
        this.mediaRecorder.onstop = null;
        this.mediaRecorder.stop();
      } catch {
        // Ignore
      }
    }
    this.mediaRecorder = null;
    this.isRecording = false;
    this.cleanupStreamsOnly();
  }
}
