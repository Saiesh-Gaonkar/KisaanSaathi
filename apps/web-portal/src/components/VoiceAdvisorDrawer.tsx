import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Loader2,
  MessageSquare,
  Mic,
  Send,
  Square,
  Volume2,
  X,
} from 'lucide-react';
import {
  confirmPendingAction,
  fetchTurnAudio,
  sendTextTurn,
  sendVoiceTurn,
  uploadShcPhoto,
} from '../services/advisorApi';
import { getBackendBaseUrl, setBackendBaseUrlOverride } from '../services/aiSimulation';
import type { AdvisorTurnResponse, PendingAction } from '../services/advisorApi';
import { useMobileAudioPlayer } from '../hooks/useMobileAudioPlayer';
import { useVoiceRecorder } from '../hooks/useVoiceRecorder';
import type { FarmPlot, PreferredLanguage } from '../types';

export interface VoiceAdvisorDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  defaultLanguage?: PreferredLanguage;
  plots?: FarmPlot[];
  uid?: string | null;
  onActionConfirmed?: (actionType: string) => void;
  initialResponse?: AdvisorTurnResponse | null;
}

const LANGUAGE_PILLS: ReadonlyArray<{
  code: PreferredLanguage;
  label: string;
  preview?: boolean;
}> = [
  { code: 'kn', label: 'ಕನ್ನಡ (kn)' },
  { code: 'hi', label: 'हिन्दी (hi)' },
  { code: 'en', label: 'English (en)' },
  { code: 'pa', label: 'ਪੰਜਾਬੀ (pa)', preview: true },
  { code: 'mr', label: 'मराठी (mr)' },
];

const LANGUAGE_NAMES: Record<string, string> = {
  en: 'English',
  kn: 'Kannada',
  hi: 'Hindi',
  pa: 'Punjabi',
  mr: 'Marathi',
};

function computeSecondsRemaining(expiresAt: string | undefined): number {
  if (!expiresAt) return 300;
  const ms = Date.parse(expiresAt);
  if (Number.isNaN(ms)) return 300;
  return Math.max(0, Math.ceil((ms - Date.now()) / 1000));
}

function formatCountdown(totalSec: number): string {
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}

export const VoiceAdvisorDrawer: React.FC<VoiceAdvisorDrawerProps> = ({
  isOpen,
  onClose,
  defaultLanguage = 'en',
  plots = [],
  uid = null,
  onActionConfirmed,
  initialResponse = null,
}) => {
  const [selectedLang, setSelectedLang] = useState<PreferredLanguage>(defaultLanguage);
  const [selectedPlotId, setSelectedPlotId] = useState<string>('');
  const [sessionId, setSessionId] = useState<string | null>(
    initialResponse?.session_id ?? null
  );
  const [typedQuery, setTypedQuery] = useState('');
  const [editableTranscript, setEditableTranscript] = useState(
    initialResponse?.transcript ?? ''
  );
  const [activeResponse, setActiveResponse] = useState<AdvisorTurnResponse | null>(
    initialResponse
  );
  const [turnLoading, setTurnLoading] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);
  const [backendUrlInput, setBackendUrlInput] = useState<string>(() => getBackendBaseUrl());
  const [smsOpen, setSmsOpen] = useState(false);

  // Single-use & expiry countdown tracking for PendingAction
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [consumedActionIds, setConsumedActionIds] = useState<Record<string, boolean>>({});
  const [dismissedActionIds, setDismissedActionIds] = useState<Record<string, boolean>>({});
  const [confirmMessage, setConfirmMessage] = useState<string | null>(null);
  const [remainingSec, setRemainingSec] = useState<number>(() =>
    computeSecondsRemaining(initialResponse?.pending_action?.expires_at)
  );

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const confirmLockRef = useRef<string | null>(null);

  const {
    playbackState,
    setPlaybackState,
    unlockAudioOnGesture,
    playTurnAudio,
    retryManualPlay,
    stopPlayback,
  } = useMobileAudioPlayer();

  const applyTurnResponse = async (resp: AdvisorTurnResponse) => {
    setActiveResponse(resp);
    setSessionId(resp.session_id);
    setEditableTranscript(resp.transcript || '');
    setConfirmMessage(null);
    confirmLockRef.current = null;
    if (resp.pending_action?.expires_at) {
      setRemainingSec(computeSecondsRemaining(resp.pending_action.expires_at));
    }

    if (resp.turn_id && resp.spoken_text) {
      setPlaybackState('loading');
      try {
        const tts = await fetchTurnAudio(resp.session_id, resp.turn_id, {
          uid,
        });
        await playTurnAudio(
          tts.audio_base64,
          tts.audio_mime_type,
          resp.spoken_text,
          resp.language || selectedLang
        );
      } catch {
        await playTurnAudio(null, null, resp.spoken_text, resp.language || selectedLang);
      }
    } else if (resp.audio_base64) {
      await playTurnAudio(
        resp.audio_base64,
        resp.audio_mime_type,
        resp.spoken_text,
        resp.language || selectedLang
      );
    } else {
      setPlaybackState('idle');
    }
  };

  const recorder = useVoiceRecorder({
    onRecordingComplete: async (clip) => {
      setTurnLoading(true);
      setApiError(null);
      try {
        const resp = await sendVoiceTurn({
          audioBlob: clip.blob,
          language: selectedLang,
          sessionId,
          plotId: selectedPlotId || null,
          includeAudio: false,
          uid,
        });
        await applyTurnResponse(resp);
      } catch (err: any) {
        setApiError(err?.detail || err?.message || 'Voice request failed. Please try again.');
        setPlaybackState('idle');
      } finally {
        setTurnLoading(false);
      }
    },
  });

  useEffect(() => {
    if (!initialResponse) return;
    setActiveResponse(initialResponse);
    setSessionId(initialResponse.session_id);
    setEditableTranscript(initialResponse.transcript || '');
    if (initialResponse.pending_action?.expires_at) {
      setRemainingSec(computeSecondsRemaining(initialResponse.pending_action.expires_at));
    }
  }, [initialResponse]);

  const activePending: PendingAction | null = useMemo(() => {
    const pa = activeResponse?.pending_action;
    if (!pa) return null;
    if (dismissedActionIds[pa.action_id]) return null;
    return pa;
  }, [activeResponse, dismissedActionIds]);

  useEffect(() => {
    if (!activePending?.expires_at) return;
    const updateTick = () => {
      setRemainingSec(computeSecondsRemaining(activePending.expires_at));
    };
    updateTick();
    const id = window.setInterval(updateTick, 1000);
    return () => window.clearInterval(id);
  }, [activePending]);

  if (!isOpen) return null;

  const handleMicToggle = async () => {
    unlockAudioOnGesture();
    recorder.clearError();
    setApiError(null);
    if (recorder.isRecording) {
      recorder.stopRecording();
    } else {
      stopPlayback();
      await recorder.startRecording();
    }
  };

  const handleSendText = async (overrideText?: string) => {
    const msg = (overrideText ?? typedQuery).trim();
    if (!msg || turnLoading) return;
    unlockAudioOnGesture();
    setApiError(null);
    setTurnLoading(true);
    try {
      const resp = await sendTextTurn({
        text: msg,
        language: selectedLang,
        sessionId,
        plotId: selectedPlotId || null,
        uid,
      });
      if (!overrideText) setTypedQuery('');
      await applyTurnResponse(resp);
    } catch (err: any) {
      setApiError(err?.detail || err?.message || 'Could not process query.');
    } finally {
      setTurnLoading(false);
    }
  };

  const handleShcUpload = async (ev: React.ChangeEvent<HTMLInputElement>) => {
    const file = ev.target.files?.[0];
    ev.target.value = '';
    if (!file) return;
    unlockAudioOnGesture();
    setApiError(null);
    setTurnLoading(true);
    try {
      const resp = await uploadShcPhoto({
        imageFile: file,
        plotId: selectedPlotId || null,
        sessionId,
        language: selectedLang,
        uid,
      });
      await applyTurnResponse(resp);
    } catch (err: any) {
      setApiError(err?.detail || err?.message || 'SHC photo upload failed.');
    } finally {
      setTurnLoading(false);
    }
  };

  const handleConfirmPending = async () => {
    if (!activePending || !activeResponse) return;
    if (
      confirmBusy ||
      confirmLockRef.current === activePending.action_id ||
      consumedActionIds[activePending.action_id] ||
      activePending.consumed ||
      remainingSec <= 0
    ) {
      return;
    }

    confirmLockRef.current = activePending.action_id;
    setConsumedActionIds((prev) => ({ ...prev, [activePending.action_id]: true }));
    setConfirmBusy(true);
    setApiError(null);
    try {
      const res = await confirmPendingAction({
        sessionId: activeResponse.session_id,
        actionId: activePending.action_id,
        payloadHash: activePending.payload_hash,
        uid,
      });
      setConfirmMessage(res.message || 'Confirmed and saved.');
      onActionConfirmed?.(res.action_type);
    } catch (err: any) {
      setConsumedActionIds((prev) => {
        const next = { ...prev };
        delete next[activePending.action_id];
        return next;
      });
      confirmLockRef.current = null;
      setApiError(err?.detail || err?.message || 'Confirmation failed.');
    } finally {
      setConfirmBusy(false);
    }
  };

  const handleCancelPending = () => {
    if (!activePending) return;
    setDismissedActionIds((prev) => ({ ...prev, [activePending.action_id]: true }));
  };

  const isActionConsumed = Boolean(
    activePending &&
      (activePending.consumed || consumedActionIds[activePending.action_id])
  );
  const isActionExpired = Boolean(activePending && remainingSec <= 0);
  const confirmDisabled = Boolean(
    confirmBusy || isActionConsumed || isActionExpired
  );

  const suggestedSwitch = activeResponse?.suggested_language_switch;

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-xs flex items-end sm:items-stretch sm:justify-end"
      role="dialog"
      aria-label="KisaanSaathi Voice Advisor"
      data-testid="voice-advisor-drawer"
    >
      <div className="bg-white w-full sm:max-w-lg h-[88dvh] max-h-full sm:h-full rounded-t-3xl sm:rounded-none flex flex-col shadow-2xl border-t sm:border-t-0 sm:border-l border-slate-200 overflow-hidden">
        {/* Header */}
        <div className="px-4 sm:px-5 py-3.5 sm:py-4 border-b border-slate-100 flex items-center justify-between bg-emerald-700 text-white shrink-0">
          <div className="flex items-center space-x-2.5">
            <Mic className="w-5 h-5" />
            <div>
              <h2 className="text-base font-bold leading-tight">
                KisaanSaathi Voice Advisor
              </h2>
              <p className="text-[11px] text-emerald-100">
                Irrigation • Spray Safety • SHC • Mandi Sell/Hold
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              stopPlayback();
              onClose();
            }}
            aria-label="Close voice advisor"
            className="p-1.5 rounded-lg hover:bg-emerald-600/70 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Language Pills + Optional Plot Context */}
        <div className="px-4 sm:px-5 py-2.5 sm:py-3 border-b border-slate-100 bg-slate-50 space-y-2 shrink-0">
          <div className="flex overflow-x-auto no-scrollbar sm:flex-wrap gap-1.5 pb-0.5" role="group" aria-label="Advisor Language">
            {LANGUAGE_PILLS.map((pill) => {
              const active = selectedLang === pill.code;
              return (
                <button
                  key={pill.code}
                  type="button"
                  data-testid={`lang-pill-${pill.code}`}
                  aria-pressed={active}
                  onClick={() => setSelectedLang(pill.code)}
                  className={`px-3 py-1.5 sm:px-2.5 sm:py-1 rounded-full text-xs font-semibold border transition flex items-center space-x-1 shrink-0 ${
                    active
                      ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                      : 'bg-white text-slate-700 border-slate-200 hover:border-emerald-400'
                  }`}
                >
                  <span>{pill.label}</span>
                  {pill.preview && (
                    <span
                      className={`text-[10px] px-1 rounded ${
                        active ? 'bg-emerald-500 text-white' : 'bg-amber-100 text-amber-800'
                      }`}
                    >
                      Preview
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          {plots.length > 0 && (
            <div className="flex items-center space-x-2">
              <label htmlFor="voice-plot-select" className="text-[11px] font-semibold text-slate-600">
                Field:
              </label>
              <select
                id="voice-plot-select"
                value={selectedPlotId}
                onChange={(e) => setSelectedPlotId(e.target.value)}
                className="flex-1 text-xs py-1 px-2 rounded-lg border border-slate-200 bg-white text-slate-800"
              >
                <option value="">Auto-detect from speech / all fields</option>
                {plots.map((p) => (
                  <option key={p.plot_id} value={p.plot_id}>
                    {p.plot_name} ({p.current_crop_id})
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        {/* Main Scrollable Output Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {/* Mic Controls */}
          <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-4 flex flex-col items-center space-y-3">
            <button
              type="button"
              data-testid="mic-record-btn"
              onClick={handleMicToggle}
              disabled={turnLoading}
              className={`w-16 h-16 rounded-full flex items-center justify-center shadow-lg transition transform active:scale-95 ${
                recorder.isRecording
                  ? 'bg-rose-600 hover:bg-rose-700 text-white animate-pulse'
                  : 'bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-60'
              }`}
              aria-label={recorder.isRecording ? 'Stop recording' : 'Tap to speak'}
            >
              {recorder.isRecording ? <Square className="w-6 h-6" /> : <Mic className="w-7 h-7" />}
            </button>

            <div className="text-xs font-semibold text-slate-700 text-center">
              {turnLoading
                ? 'Understanding your question...'
                : recorder.isRecording
                  ? `Listening (${recorder.elapsedSec.toFixed(1)}s / 30s) — tap to send`
                  : 'Tap mic & speak your farming question'}
            </div>

            {recorder.isRecording && (
              <div className="w-full max-w-xs h-2 bg-slate-200 rounded-full overflow-hidden">
                <div
                  className="h-full bg-emerald-500 transition-all duration-75"
                  style={{ width: `${Math.round(Math.max(8, recorder.audioLevel * 100))}%` }}
                />
              </div>
            )}

            {(recorder.error || apiError) && (
              <div
                role="alert"
                className="w-full rounded-xl bg-rose-50 border border-rose-200 px-3 py-2.5 text-xs text-rose-800 space-y-2"
              >
                <p>{recorder.error || apiError}</p>
                {apiError && /Cannot reach Voice AI backend/i.test(apiError) && (
                  <div className="flex flex-col sm:flex-row sm:items-center gap-2 pt-2 border-t border-rose-200">
                    <input
                      type="url"
                      aria-label="Backend API URL"
                      value={backendUrlInput}
                      onChange={(e) => setBackendUrlInput(e.target.value)}
                      placeholder="https://your-backend-url.a.run.app"
                      className="w-full sm:flex-1 min-w-0 px-2.5 py-2 sm:py-1.5 rounded-lg border border-rose-300 bg-white text-slate-800 text-xs font-mono"
                    />
                    <button
                      type="button"
                      onClick={() => {
                        setBackendBaseUrlOverride(backendUrlInput);
                        setApiError(null);
                      }}
                      className="w-full sm:w-auto px-3 py-2 sm:py-1.5 rounded-lg bg-rose-700 hover:bg-rose-800 text-white text-xs font-semibold whitespace-nowrap shrink-0"
                    >
                      Save URL
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Suggested Language Switch Chip */}
          {suggestedSwitch && suggestedSwitch !== selectedLang && (
            <button
              type="button"
              data-testid="language-switch-chip"
              onClick={() => setSelectedLang(suggestedSwitch)}
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-full bg-indigo-50 border border-indigo-200 text-indigo-800 text-xs font-semibold hover:bg-indigo-100 transition"
            >
              <span>
                You spoke {LANGUAGE_NAMES[suggestedSwitch] || suggestedSwitch} — switch?
              </span>
            </button>
          )}

          {/* Transcript Confirmation Bar */}
          {activeResponse?.transcript && (
            <div className="rounded-xl border border-slate-200 bg-white p-3 space-y-2">
              <div className="flex items-center justify-between text-[11px] font-semibold text-slate-500">
                <span>Heard Speech ({activeResponse.language})</span>
                {activeResponse.needs_transcript_confirmation && (
                  <span className="text-amber-700 font-bold">Did I hear that right?</span>
                )}
              </div>
              {activeResponse.needs_transcript_confirmation ? (
                <div className="flex items-center space-x-2">
                  <input
                    type="text"
                    aria-label="Edit transcript"
                    value={editableTranscript}
                    onChange={(e) => setEditableTranscript(e.target.value)}
                    className="flex-1 text-xs py-1.5 px-2.5 rounded-lg border border-slate-300"
                  />
                  <button
                    type="button"
                    onClick={() => handleSendText(editableTranscript)}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 text-white text-xs font-semibold hover:bg-slate-900"
                  >
                    Resend
                  </button>
                </div>
              ) : (
                <p className="text-xs text-slate-800 font-medium">{activeResponse.transcript}</p>
              )}
            </div>
          )}

          {/* KVK Escalation Banner */}
          {activeResponse?.escalation && (
            <div
              data-testid="kvk-escalation-banner"
              className="rounded-2xl border border-amber-300 bg-amber-50 p-3.5 flex items-start space-x-2.5 text-amber-950"
            >
              <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
              <div className="text-xs space-y-1">
                <p className="font-bold">Expert / KVK Verification Required</p>
                <p>
                  We do not prescribe pesticide chemicals or dosages directly. Call Kisan Call
                  Centre / KVK helpline <strong>1800-180-1551</strong> before spraying.
                </p>
              </div>
            </div>
          )}

          {/* Decoupled Instant Action Banner + TTS Status */}
          {activeResponse && (
            <div
              data-testid="advisor-action-banner"
              className="rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4 space-y-3"
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="inline-block text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 mb-1">
                    {activeResponse.intent}
                  </span>
                  <h3 className="text-sm font-bold text-slate-900 leading-snug">
                    {activeResponse.action_sentence}
                  </h3>
                </div>

                <div className="shrink-0 flex items-center space-x-1.5">
                  {playbackState === 'loading' && (
                    <span className="inline-flex items-center space-x-1 px-2 py-1 rounded-full bg-white border border-slate-200 text-[11px] font-medium text-slate-600">
                      <Loader2 className="w-3 h-3 animate-spin" />
                      <span>Loading voice...</span>
                    </span>
                  )}
                  {playbackState === 'playing' && (
                    <button
                      type="button"
                      onClick={stopPlayback}
                      className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-full bg-emerald-600 text-white text-[11px] font-semibold"
                    >
                      <Volume2 className="w-3.5 h-3.5" />
                      <span>Playing</span>
                    </button>
                  )}
                  {playbackState === 'needs_tap' && (
                    <button
                      type="button"
                      data-testid="tap-to-play-btn"
                      onClick={retryManualPlay}
                      className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-full bg-amber-500 hover:bg-amber-600 text-white text-xs font-bold shadow-xs"
                    >
                      <Volume2 className="w-3.5 h-3.5" />
                      <span>Tap to Play Reply</span>
                    </button>
                  )}
                </div>
              </div>

              {activeResponse.explanation_text && (
                <p className="text-xs text-slate-700 leading-relaxed">
                  {activeResponse.explanation_text}
                </p>
              )}

              {playbackState === 'text_only' && (
                <p className="text-[11px] text-slate-500">
                  Voice reply unavailable on this device — showing text advisory.
                </p>
              )}

              {/* Interactive Single-Use PendingAction Card */}
              {activePending && (
                <div
                  data-testid="pending-action-card"
                  className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2.5 shadow-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-bold text-slate-700 uppercase">
                      {activePending.action_type}
                    </span>
                    <span
                      data-testid="pending-action-countdown"
                      className={`inline-flex items-center space-x-1 text-[11px] font-semibold ${
                        isActionExpired ? 'text-rose-600' : 'text-slate-600'
                      }`}
                    >
                      <Clock className="w-3 h-3" />
                      <span>
                        {isActionExpired ? 'Expired (0:00)' : `Expires in ${formatCountdown(remainingSec)}`}
                      </span>
                    </span>
                  </div>

                  <p className="text-xs font-semibold text-slate-900">{activePending.summary}</p>

                  {confirmMessage ? (
                    <div className="flex items-center space-x-1.5 text-xs font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-2.5 py-1.5">
                      <CheckCircle2 className="w-4 h-4" />
                      <span>{confirmMessage}</span>
                    </div>
                  ) : (
                    <div className="flex items-center space-x-2">
                      <button
                        type="button"
                        data-testid="pending-confirm-btn"
                        disabled={confirmDisabled}
                        onClick={handleConfirmPending}
                        className="px-3.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 disabled:bg-slate-300 disabled:cursor-not-allowed text-white text-xs font-bold transition"
                      >
                        {confirmBusy
                          ? 'Saving...'
                          : isActionConsumed
                            ? 'Confirmed'
                            : isActionExpired
                              ? 'Expired'
                              : 'Confirm'}
                      </button>
                      <button
                        type="button"
                        disabled={confirmBusy || isActionConsumed}
                        onClick={handleCancelPending}
                        className="px-3 py-1.5 rounded-lg border border-slate-200 text-slate-600 text-xs font-semibold hover:bg-slate-50 disabled:opacity-50"
                      >
                        Cancel
                      </button>
                    </div>
                  )}
                </div>
              )}

              {/* Collapsible SMS Preview Card */}
              {activeResponse.sms_preview && (
                <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setSmsOpen((v) => !v)}
                    className="w-full px-3 py-2 flex items-center justify-between text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <span className="flex items-center space-x-1.5">
                      <MessageSquare className="w-3.5 h-3.5 text-slate-500" />
                      <span>SMS Preview</span>
                      <span
                        data-testid="sms-encoding-badge"
                        className={`text-[10px] px-1.5 py-0.5 rounded font-bold ${
                          activeResponse.sms_encoding === 'GSM-7'
                            ? 'bg-sky-100 text-sky-800'
                            : 'bg-purple-100 text-purple-800'
                        }`}
                      >
                        {activeResponse.sms_encoding === 'GSM-7'
                          ? 'GSM-7 (≤160)'
                          : 'UCS-2 (≤70)'}
                      </span>
                      <span className="text-[10px] text-slate-400">
                        {activeResponse.sms_segments} seg
                      </span>
                    </span>
                    {smsOpen ? (
                      <ChevronUp className="w-4 h-4 text-slate-400" />
                    ) : (
                      <ChevronDown className="w-4 h-4 text-slate-400" />
                    )}
                  </button>
                  {smsOpen && (
                    <div className="px-3 pb-3 pt-1 border-t border-slate-100 text-xs font-mono text-slate-700 whitespace-pre-wrap">
                      {activeResponse.sms_preview}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Footer: Typed Query + SHC Upload */}
        <div className="p-3 pb-5 sm:p-3.5 sm:pb-safe border-t border-slate-200 bg-white space-y-2 shrink-0">
          <div className="flex items-center space-x-2">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              className="hidden"
              onChange={handleShcUpload}
            />
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={turnLoading}
              title="Scan Soil Health Card"
              className="p-2.5 rounded-xl border border-slate-200 text-slate-700 hover:bg-slate-50 disabled:opacity-50 shrink-0"
              aria-label="Upload Soil Health Card photo"
            >
              <Camera className="w-4 h-4" />
            </button>
            <input
              type="text"
              value={typedQuery}
              onChange={(e) => setTypedQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  void handleSendText();
                }
              }}
              placeholder="Or type a question..."
              className="flex-1 min-w-0 py-2.5 px-3 rounded-xl border border-slate-300 text-sm sm:text-xs focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
            <button
              type="button"
              disabled={turnLoading || !typedQuery.trim()}
              onClick={() => handleSendText()}
              aria-label="Send question"
              className="px-3.5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:bg-slate-300 text-white text-xs font-bold flex items-center space-x-1 shrink-0"
            >
              <Send className="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
