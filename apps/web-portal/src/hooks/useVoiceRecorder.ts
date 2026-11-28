import { useCallback, useEffect, useRef, useState } from 'react';

export const PREFERRED_AUDIO_MIME_TYPES = [
  'audio/webm;codecs=opus',
  'audio/ogg;codecs=opus',
  'audio/webm',
  'audio/mp4',
] as const;

export const MIN_RECORD_SECONDS = 0.8;
export const MAX_RECORD_SECONDS = 30;
export const SILENCE_THRESHOLD = 0.008;
export const MIN_BLOB_BYTES = 500;

export function selectSupportedAudioMime(): string {
  if (typeof MediaRecorder === 'undefined' || typeof MediaRecorder.isTypeSupported !== 'function') {
    return 'audio/webm';
  }
  for (const candidate of PREFERRED_AUDIO_MIME_TYPES) {
    if (MediaRecorder.isTypeSupported(candidate)) {
      return candidate;
    }
  }
  return '';
}

export interface RecordedClip {
  blob: Blob;
  mimeType: string;
  durationSec: number;
  peakLevel: number;
}

export interface UseVoiceRecorderOptions {
  onRecordingComplete?: (clip: RecordedClip) => void;
}

export function useVoiceRecorder(options: UseVoiceRecorderOptions = {}) {
  const [isRecording, setIsRecording] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [audioLevel, setAudioLevel] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [activeMimeType, setActiveMimeType] = useState<string>('audio/webm');

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const startMsRef = useRef<number>(0);
  const peakLevelRef = useRef<number>(0);
  const levelSamplesRef = useRef<number>(0);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const meterTimerRef = useRef<number | null>(null);
  const timerRef = useRef<number | null>(null);
  const autoStopTimerRef = useRef<number | null>(null);
  const completeCbRef = useRef(options.onRecordingComplete);
  completeCbRef.current = options.onRecordingComplete;

  const teardownMedia = useCallback(() => {
    if (meterTimerRef.current !== null) {
      window.clearInterval(meterTimerRef.current);
      meterTimerRef.current = null;
    }
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (autoStopTimerRef.current !== null) {
      window.clearTimeout(autoStopTimerRef.current);
      autoStopTimerRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    recorderRef.current = null;
    setAudioLevel(0);
  }, []);

  useEffect(() => {
    return () => {
      teardownMedia();
    };
  }, [teardownMedia]);

  const stopRecording = useCallback(() => {
    const rec = recorderRef.current;
    if (rec && rec.state !== 'inactive') {
      try {
        rec.stop();
      } catch {
        teardownMedia();
        setIsRecording(false);
      }
    } else {
      teardownMedia();
      setIsRecording(false);
    }
  }, [teardownMedia]);

  const startRecording = useCallback(async () => {
    setError(null);
    if (
      typeof navigator === 'undefined' ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== 'function'
    ) {
      setError('Microphone recording is not supported in this browser.');
      return false;
    }
    if (typeof MediaRecorder === 'undefined') {
      setError('MediaRecorder API is unavailable on this browser.');
      return false;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      const selectedMime = selectSupportedAudioMime();
      const recorder = selectedMime
        ? new MediaRecorder(stream, { mimeType: selectedMime })
        : new MediaRecorder(stream);
      const effectiveMime = recorder.mimeType || selectedMime || 'audio/webm';
      setActiveMimeType(effectiveMime);

      chunksRef.current = [];
      peakLevelRef.current = 0;
      levelSamplesRef.current = 0;
      startMsRef.current = performance.now();

      recorder.ondataavailable = (ev: BlobEvent) => {
        if (ev.data && ev.data.size > 0) {
          chunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = () => {
        const durationSec = Math.max(0, (performance.now() - startMsRef.current) / 1000);
        const peak = peakLevelRef.current;
        const measuredSamples = levelSamplesRef.current;
        const blob = new Blob(chunksRef.current, { type: effectiveMime });
        chunksRef.current = [];
        teardownMedia();
        setIsRecording(false);

        const belowNoiseFloor = measuredSamples > 10 && peak < SILENCE_THRESHOLD;
        if (durationSec < MIN_RECORD_SECONDS || belowNoiseFloor || blob.size < MIN_BLOB_BYTES) {
          setError("Didn't catch that — try speaking closer.");
          return;
        }

        completeCbRef.current?.({
          blob,
          mimeType: effectiveMime,
          durationSec,
          peakLevel: peak,
        });
      };

      recorderRef.current = recorder;
      recorder.start(200);
      setIsRecording(true);
      setElapsedSec(0);

      // Live RMS audio monitoring (gracefully degrades if AudioContext stays suspended/restricted)
      try {
        const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
        if (AudioCtx) {
          const ctx: AudioContext = new AudioCtx();
          if (ctx.state === 'suspended') {
            void ctx.resume().catch(() => {});
          }
          audioCtxRef.current = ctx;
          const source = ctx.createMediaStreamSource(stream);
          const analyser = ctx.createAnalyser();
          analyser.fftSize = 256;
          source.connect(analyser);
          const dataArray = new Uint8Array(analyser.fftSize);

          const sampleLevel = () => {
            if (!recorderRef.current || recorderRef.current.state === 'inactive') {
              return;
            }
            if (ctx.state === 'running') {
              analyser.getByteTimeDomainData(dataArray);
              let sumSquares = 0;
              for (let i = 0; i < dataArray.length; i++) {
                const centered = (dataArray[i] - 128) / 128;
                sumSquares += centered * centered;
              }
              const rms = Math.sqrt(sumSquares / dataArray.length);
              levelSamplesRef.current += 1;
              if (rms > peakLevelRef.current) {
                peakLevelRef.current = rms;
              }
              setAudioLevel(Math.min(1, rms * 4));
            }
          };
          meterTimerRef.current = window.setInterval(sampleLevel, 50);
        }
      } catch {
        // Proceed cleanly without meter if AudioContext fails
      }

      timerRef.current = window.setInterval(() => {
        const secs = (performance.now() - startMsRef.current) / 1000;
        setElapsedSec(Math.min(MAX_RECORD_SECONDS, Number(secs.toFixed(1))));
      }, 150);

      autoStopTimerRef.current = window.setTimeout(() => {
        stopRecording();
      }, MAX_RECORD_SECONDS * 1000);

      return true;
    } catch {
      teardownMedia();
      setIsRecording(false);
      setError('Microphone permission denied or unavailable.');
      return false;
    }
  }, [stopRecording, teardownMedia]);

  const clearError = useCallback(() => setError(null), []);

  return {
    isRecording,
    elapsedSec,
    audioLevel,
    error,
    activeMimeType,
    startRecording,
    stopRecording,
    clearError,
  };
}
