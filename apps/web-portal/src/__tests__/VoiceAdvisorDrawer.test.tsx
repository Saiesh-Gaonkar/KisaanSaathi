import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { VoiceAdvisorDrawer } from '../components/VoiceAdvisorDrawer';
import * as advisorApi from '../services/advisorApi';
import type { AdvisorTurnResponse } from '../services/advisorApi';
import { canUseBrowserSpeechFallback } from '../hooks/useMobileAudioPlayer';

const BASE_RESPONSE: AdvisorTurnResponse = {
  session_id: 'sess_test_1',
  turn_id: 'turn_test_1',
  language: 'hi',
  intent: 'IRRIGATION_CHECK',
  confidence: 0.92,
  action_sentence: 'Irrigate 45 mm on 26 Nov 2026 during 06:00-11:00 IST.',
  explanation_text: 'Soil moisture is below trigger and zero rain is forecast in the next 48 hours.',
  spoken_text: 'Irrigate 45 mm tomorrow morning between 06:00 and 11:00.',
  card_summary: { title: 'Irrigation Advice', fields: { gross_mm: 45 } },
  sms_preview: 'KS: Irrigate 45 mm (06:00-11:00).',
  sms_encoding: 'GSM-7',
  sms_segments: 1,
  pending_action: {
    action_id: 'act_confirm_1',
    action_type: 'CONFIRM_IRRIGATION',
    summary: 'Log irrigation on 25 Nov 2026 (North Tomato)?',
    payload: { plot_id: 'plot_tomato', irrigated_date: '2026-11-25' },
    payload_hash: 'a'.repeat(64),
    expires_at: new Date(Date.now() + 60_000).toISOString(),
    consumed: false,
  },
  escalation: null,
  warnings: [],
  grounding_passed: true,
  transcript: 'मैंने कल पानी दिया',
  detected_language: 'mr',
  audio_confidence: 0.72,
  suggested_language_switch: 'mr',
  needs_transcript_confirmation: true,
};

describe('VoiceAdvisorDrawer', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('disables PendingAction Confirm immediately after single click and calls confirm API once', async () => {
    let resolveConfirm!: (v: advisorApi.AdvisorConfirmResponse) => void;
    const confirmSpy = vi
      .spyOn(advisorApi, 'confirmPendingAction')
      .mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveConfirm = resolve;
          })
      );

    render(
      <VoiceAdvisorDrawer
        isOpen={true}
        onClose={() => {}}
        defaultLanguage="hi"
        initialResponse={BASE_RESPONSE}
      />
    );

    const confirmBtn = screen.getByTestId('pending-confirm-btn') as HTMLButtonElement;
    expect(confirmBtn.disabled).toBe(false);

    fireEvent.click(confirmBtn);
    fireEvent.click(confirmBtn); // Rapid second click must be ignored!

    expect(confirmBtn.disabled).toBe(true);
    expect(confirmSpy).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveConfirm({
        session_id: 'sess_test_1',
        action_id: 'act_confirm_1',
        action_type: 'CONFIRM_IRRIGATION',
        status: 'CONFIRMED',
        written_paths: ['users/u1/plots/plot_tomato/irrigation_events/irr_1'],
        message: 'Confirmed for 25 Nov 2026.',
      });
    });

    expect(screen.getByText('Confirmed for 25 Nov 2026.')).toBeInTheDocument();
  });

  it('countdown disables PendingAction Confirm when timer reaches 0s', () => {
    vi.useFakeTimers();
    const now = new Date('2026-11-26T05:30:00Z');
    vi.setSystemTime(now);

    const expiringSoon: AdvisorTurnResponse = {
      ...BASE_RESPONSE,
      pending_action: {
        ...BASE_RESPONSE.pending_action!,
        action_id: 'act_expire_1',
        expires_at: new Date(now.getTime() + 2000).toISOString(),
      },
    };

    render(
      <VoiceAdvisorDrawer
        isOpen={true}
        onClose={() => {}}
        defaultLanguage="en"
        initialResponse={expiringSoon}
      />
    );

    const confirmBtn = screen.getByTestId('pending-confirm-btn') as HTMLButtonElement;
    expect(confirmBtn.disabled).toBe(false);

    act(() => {
      vi.advanceTimersByTime(2500);
    });

    expect(confirmBtn.disabled).toBe(true);
    expect(screen.getByTestId('pending-action-countdown')).toHaveTextContent('0:00');
  });

  it('renders amber KVK escalation banner and language switch chip that updates active pill', () => {
    const escalatedResp: AdvisorTurnResponse = {
      ...BASE_RESPONSE,
      escalation: 'KVK_FOR_PRODUCT_AND_DOSE',
      pending_action: null,
      sms_encoding: 'UCS-2',
    };

    render(
      <VoiceAdvisorDrawer
        isOpen={true}
        onClose={() => {}}
        defaultLanguage="hi"
        initialResponse={escalatedResp}
      />
    );

    expect(screen.getByTestId('kvk-escalation-banner')).toHaveTextContent('1800-180-1551');
    expect(screen.getByTestId('sms-encoding-badge')).toHaveTextContent('UCS-2 (≤70)');

    const switchChip = screen.getByTestId('language-switch-chip');
    expect(switchChip).toHaveTextContent('You spoke Marathi — switch?');

    const hiPill = screen.getByTestId('lang-pill-hi');
    const mrPill = screen.getByTestId('lang-pill-mr');
    expect(hiPill).toHaveAttribute('aria-pressed', 'true');
    expect(mrPill).toHaveAttribute('aria-pressed', 'false');

    fireEvent.click(switchChip);
    expect(screen.getByTestId('lang-pill-mr')).toHaveAttribute('aria-pressed', 'true');
  });

  it('surfaces "Tap to Play Reply" when audio.play() throws NotAllowedError and guards speechSynthesis by locale voices', async () => {
    vi.spyOn(advisorApi, 'sendTextTurn').mockResolvedValue({
      ...BASE_RESPONSE,
      language: 'kn',
      turn_id: 'turn_safari_1',
      pending_action: null,
      suggested_language_switch: null,
      transcript: null,
    });
    const ttsSpy = vi.spyOn(advisorApi, 'fetchTurnAudio').mockResolvedValue({
      session_id: 'sess_test_1',
      turn_id: 'turn_safari_1',
      language: 'kn',
      audio_base64: 'SUQz',
      audio_mime_type: 'audio/mpeg',
      tts_provider: 'cloud_tts_chirp3',
      tts_status: 'ok',
      latency_ms: 42,
    });

    let callIdx = 0;
    const playSpy = vi
      .spyOn(window.HTMLMediaElement.prototype, 'play')
      .mockImplementation(() => {
        callIdx += 1;
        // First call: synchronous unlockAudioOnGesture() -> ok; second call: async reply -> NotAllowedError
        if (callIdx === 1) return Promise.resolve();
        const err = new Error('Playback not allowed by user gesture policy');
        err.name = 'NotAllowedError';
        return Promise.reject(err);
      });

    render(<VoiceAdvisorDrawer isOpen={true} onClose={() => {}} defaultLanguage="kn" uid="demo_anon_farmer" />);

    const input = screen.getByPlaceholderText('Or type a question...');
    fireEvent.change(input, { target: { value: 'Should I irrigate today?' } });
    fireEvent.click(screen.getByLabelText('Send question'));

    await waitFor(() => {
      expect(screen.getByTestId('tap-to-play-btn')).toHaveTextContent('Tap to Play Reply');
    });
    expect(ttsSpy).toHaveBeenCalledWith('sess_test_1', 'turn_safari_1', { uid: 'demo_anon_farmer' });
    expect(playSpy).toHaveBeenCalled();

    // Verify browser speechSynthesis safety: returns false if matching locale voice absent
    Object.defineProperty(window, 'speechSynthesis', {
      configurable: true,
      value: {
        getVoices: () => [{ lang: 'en-US', name: 'English' }],
        cancel: vi.fn(),
        speak: vi.fn(),
      },
    });
    expect(canUseBrowserSpeechFallback('pa')).toBe(false);
    expect(canUseBrowserSpeechFallback('en')).toBe(true);
  });

  it('surfaces backend URL override control when network fetch fails on mobile/hosted mode', async () => {
    vi.spyOn(advisorApi, 'sendTextTurn').mockRejectedValue(
      new Error(
        'Cannot reach Voice AI backend at http://localhost:8000. If you are using mobile/hosted mode, set a live Cloud Run or HTTPS backend URL below.'
      )
    );

    render(<VoiceAdvisorDrawer isOpen={true} onClose={() => {}} defaultLanguage="en" uid="farmer_1" />);

    const input = screen.getByPlaceholderText('Or type a question...');
    fireEvent.change(input, { target: { value: 'Check tomato irrigation' } });
    fireEvent.click(screen.getByLabelText('Send question'));

    await waitFor(() => {
      expect(screen.getByText(/Cannot reach Voice AI backend/i)).toBeInTheDocument();
    });
    const urlInput = screen.getByLabelText('Backend API URL') as HTMLInputElement;
    fireEvent.change(urlInput, { target: { value: 'https://api.example.a.run.app/' } });
    fireEvent.click(screen.getByText('Save URL'));

    expect(localStorage.getItem('kisaansaathi_api_url')).toBe('https://api.example.a.run.app');
    localStorage.removeItem('kisaansaathi_api_url');
  });
});
