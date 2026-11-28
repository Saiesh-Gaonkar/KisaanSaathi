import { useCallback, useEffect, useRef, useState } from 'react';
import type { PreferredLanguage } from '../types';

// Minimal valid 1-sample silent WAV data URL to unlock Safari/iOS HTMLAudioElement inside user gesture
const SILENT_WAV_DATA_URI =
  'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA';

export type AudioPlaybackState =
  | 'idle'
  | 'loading'
  | 'playing'
  | 'paused'
  | 'needs_tap'
  | 'text_only';

function base64ToBlobUrl(audioBase64: string, mimeType: string): string {
  const binary = atob(audioBase64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  const blob = new Blob([bytes], { type: mimeType || 'audio/mpeg' });
  return URL.createObjectURL(blob);
}

export function canUseBrowserSpeechFallback(language: PreferredLanguage | string): boolean {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
    return false;
  }
  try {
    const prefix = language.trim().toLowerCase().slice(0, 2);
    const voices = window.speechSynthesis.getVoices?.() || [];
    return voices.some((v) => v.lang.toLowerCase().startsWith(prefix));
  } catch {
    return false;
  }
}

export function useMobileAudioPlayer() {
  const [playbackState, setPlaybackState] = useState<AudioPlaybackState>('idle');
  const audioElRef = useRef<HTMLAudioElement | null>(null);
  const objectUrlRef = useRef<string | null>(null);

  const ensureAudioElement = useCallback((): HTMLAudioElement => {
    if (!audioElRef.current) {
      const el = new Audio();
      el.setAttribute('playsinline', 'true');
      el.onended = () => setPlaybackState('idle');
      el.onerror = () => setPlaybackState('text_only');
      audioElRef.current = el;
    }
    return audioElRef.current;
  }, []);

  const revokeCurrentUrl = useCallback(() => {
    if (objectUrlRef.current) {
      try {
        URL.revokeObjectURL(objectUrlRef.current);
      } catch {
        // Ignore in test environments
      }
      objectUrlRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      revokeCurrentUrl();
      if (audioElRef.current) {
        audioElRef.current.pause();
        audioElRef.current = null;
      }
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, [revokeCurrentUrl]);

  /**
   * Synchronously call inside a user click/tap handler (Mic tap / Send / Play button)
   * so iOS Safari unlocks HTMLAudioElement for subsequent async TTS playback.
   */
  const unlockAudioOnGesture = useCallback(() => {
    try {
      const el = ensureAudioElement();
      el.muted = true;
      el.src = SILENT_WAV_DATA_URI;
      const playPromise = el.play();
      if (playPromise && typeof playPromise.then === 'function') {
        playPromise
          .then(() => {
            el.pause();
            el.muted = false;
          })
          .catch(() => {
            el.muted = false;
          });
      } else {
        el.muted = false;
      }
    } catch {
      // Ignore in headless/non-media DOM environments
    }
  }, [ensureAudioElement]);

  const stopPlayback = useCallback(() => {
    if (audioElRef.current) {
      audioElRef.current.pause();
      audioElRef.current.currentTime = 0;
    }
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
    setPlaybackState('idle');
  }, []);

  const retryManualPlay = useCallback(async () => {
    const el = audioElRef.current;
    if (!el || !el.src) return;
    try {
      el.muted = false;
      await el.play();
      setPlaybackState('playing');
    } catch {
      setPlaybackState('needs_tap');
    }
  }, []);

  const playTurnAudio = useCallback(
    async (
      audioBase64: string | null | undefined,
      mimeType: string | null | undefined,
      spokenText: string,
      language: PreferredLanguage | string
    ) => {
      revokeCurrentUrl();

      if (audioBase64) {
        try {
          const el = ensureAudioElement();
          el.muted = false;
          const url = base64ToBlobUrl(audioBase64, mimeType || 'audio/mpeg');
          objectUrlRef.current = url;
          el.src = url;
          await el.play();
          setPlaybackState('playing');
          return;
        } catch (err: any) {
          const msg = String(err?.message || '').toLowerCase();
          if (err?.name === 'NotAllowedError' || msg.includes('notallowed')) {
            setPlaybackState('needs_tap');
            return;
          }
          setPlaybackState('needs_tap');
          return;
        }
      }

      // TTS unavailable/text_only -> invoke browser speechSynthesis ONLY if matching locale voice exists
      if (spokenText && canUseBrowserSpeechFallback(language)) {
        try {
          const utter = new SpeechSynthesisUtterance(spokenText);
          const prefix = language.trim().toLowerCase().slice(0, 2);
          const match = window.speechSynthesis
            .getVoices()
            .find((v) => v.lang.toLowerCase().startsWith(prefix));
          if (match) {
            utter.voice = match;
            utter.lang = match.lang;
          }
          utter.onend = () => setPlaybackState('idle');
          utter.onerror = () => setPlaybackState('text_only');
          window.speechSynthesis.cancel();
          window.speechSynthesis.speak(utter);
          setPlaybackState('playing');
          return;
        } catch {
          // Fall through cleanly to text_only
        }
      }

      setPlaybackState('text_only');
    },
    [ensureAudioElement, revokeCurrentUrl]
  );

  return {
    playbackState,
    setPlaybackState,
    unlockAudioOnGesture,
    playTurnAudio,
    retryManualPlay,
    stopPlayback,
  };
}
