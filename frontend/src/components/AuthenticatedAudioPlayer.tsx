import React, { useEffect, useState } from 'react';
import { Volume2, Play, Loader2, AlertCircle } from 'lucide-react';
import { apiClient } from '../api/client';

interface AuthenticatedAudioPlayerProps {
  token?: string | null;
  recordingId?: string | null;
  sessionId?: string | null;
  compact?: boolean;
  autoFetch?: boolean;
  buttonLabel?: string;
}

/**
 * Plays private call recordings using authenticated Bearer requests -> Blob URL.
 * Never exposes provider credentials or raw unauthenticated audio URLs.
 */
export const AuthenticatedAudioPlayer: React.FC<AuthenticatedAudioPlayerProps> = ({
  token,
  recordingId,
  sessionId,
  compact = false,
  autoFetch = false,
  buttonLabel = 'Play recording',
}) => {
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const loadAudio = async () => {
    if (!token || (!recordingId && !sessionId)) return;
    setIsLoading(true);
    setError(null);
    try {
      const url = recordingId
        ? await apiClient.fetchRecordingBlobUrl(token, recordingId)
        : await apiClient.fetchSessionAudioBlobUrl(token, sessionId!);
      setBlobUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return url;
      });
    } catch (err: any) {
      setError(err?.message || 'Failed to load recording.');
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    if (autoFetch && token && (recordingId || sessionId)) {
      loadAudio();
    }
  }, [autoFetch, token, recordingId, sessionId]);

  useEffect(() => {
    return () => {
      if (blobUrl) URL.revokeObjectURL(blobUrl);
    };
  }, [blobUrl]);

  if (error) {
    return (
      <div className="inline-flex items-center gap-1.5 text-[11px] text-rose-600 bg-rose-50 border border-rose-200 px-2.5 py-1 rounded-lg">
        <AlertCircle className="w-3.5 h-3.5 shrink-0" />
        <span>{error}</span>
      </div>
    );
  }

  if (blobUrl) {
    return (
      <div className={compact ? 'inline-flex items-center gap-2' : 'w-full space-y-1'}>
        <audio
          controls
          autoPlay={!autoFetch}
          preload="auto"
          src={blobUrl}
          className={compact ? 'h-8 w-full sm:w-52 max-w-full' : 'w-full h-11'}
        />
      </div>
    );
  }

  return (
    <button
      type="button"
      onClick={loadAudio}
      disabled={isLoading || !token}
      className={
        compact
          ? 'inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-xl bg-indigo-50 hover:bg-indigo-100 text-indigo-700 border border-indigo-200 text-xs font-semibold transition-colors disabled:opacity-50 w-full sm:w-auto'
          : 'inline-flex items-center justify-center gap-2 w-full sm:w-auto px-5 py-3 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-bold shadow-xs transition-colors disabled:opacity-50'
      }
    >
      {isLoading ? (
        <Loader2 className="w-4 h-4 animate-spin" />
      ) : compact ? (
        <Play className="w-3.5 h-3.5 fill-current" />
      ) : (
        <Volume2 className="w-4 h-4" />
      )}
      <span>{isLoading ? 'Loading recording...' : buttonLabel}</span>
    </button>
  );
};
