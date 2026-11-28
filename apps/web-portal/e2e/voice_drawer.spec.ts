import { test, expect } from '@playwright/test';

// Valid tiny silent WAV header + minimal PCM bytes for mocked TTS response playback
const TINY_WAV_BASE64 =
  'UklGRkQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YSAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=';

test('VoiceAdvisorDrawer fake-mic flow: records 1.5s, renders Action Banner, fetches TTS, zero console errors', async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  let voiceTurnRequests = 0;
  let ttsRequests = 0;

  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      consoleErrors.push(msg.text());
    }
  });
  page.on('pageerror', (err) => {
    pageErrors.push(String(err));
  });

  await page.route('**/advisor/voice-turn', async (route) => {
    voiceTurnRequests += 1;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        session_id: 'sess_e2e_1',
        turn_id: 'turn_e2e_1',
        language: 'kn',
        intent: 'IRRIGATION_CHECK',
        confidence: 0.94,
        action_sentence: 'Irrigate 38 mm on Hubballi Tomato between 06:00 and 11:00.',
        explanation_text: 'Root depletion crossed MAD threshold with dry 48-hour forecast.',
        spoken_text: 'Irrigate 38 mm between 06:00 and 11:00 tomorrow morning.',
        card_summary: { title: 'Irrigation Advice', fields: { gross_mm: 38 } },
        sms_preview: 'KS: Irrigate 38 mm tomorrow morning.',
        sms_encoding: 'GSM-7',
        sms_segments: 1,
        pending_action: null,
        escalation: null,
        warnings: [],
        grounding_passed: true,
        transcript: 'ನನ್ನ ಟೊಮೆಟೊ ಬೆಳೆಗೆ ನೀರು ಹಾಯಿಸಬೇಕೆ?',
        detected_language: 'kn',
        audio_confidence: 0.94,
        suggested_language_switch: null,
        needs_transcript_confirmation: false,
        include_audio: false,
      }),
    });
  });

  await page.route('**/advisor/tts', async (route) => {
    ttsRequests += 1;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        session_id: 'sess_e2e_1',
        turn_id: 'turn_e2e_1',
        language: 'kn',
        audio_base64: TINY_WAV_BASE64,
        audio_mime_type: 'audio/wav',
        tts_provider: 'cloud_tts_chirp3',
        tts_status: 'ok',
        voice_name: 'kn-IN-Chirp3-HD-Aoede',
        latency_ms: 85.0,
        warning: null,
      }),
    });
  });

  await page.goto('/login');
  await page.getByRole('button', { name: /Enter Demo Mode/i }).click();
  await page.waitForURL('**/farmer', { timeout: 15_000 });

  await page.getByTestId('open-voice-drawer-btn').click();
  await expect(page.getByTestId('voice-advisor-drawer')).toBeVisible();

  await page.getByTestId('lang-pill-kn').click();

  const micBtn = page.getByTestId('mic-record-btn');
  await micBtn.click();
  await expect(page.getByText(/Listening \(/)).toBeVisible({ timeout: 5_000 });
  await page.waitForTimeout(1600);
  await micBtn.click();

  await expect(page.getByTestId('advisor-action-banner')).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId('advisor-action-banner')).toContainText(
    'Irrigate 38 mm on Hubballi Tomato'
  );

  await expect.poll(() => voiceTurnRequests).toBe(1);
  await expect.poll(() => ttsRequests).toBe(1);
  expect(pageErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});

test('VoiceAdvisorDrawer mobile viewport (375x812): zero horizontal overflow across pages, bottom nav & drawer work cleanly', async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  await page.setViewportSize({ width: 375, height: 812 });
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => pageErrors.push(String(err)));

  await page.route('**/advisor/turn', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        session_id: 'sess_mob_1',
        turn_id: 'turn_mob_1',
        language: 'hi',
        intent: 'IRRIGATION_CHECK',
        confidence: 0.92,
        action_sentence: 'गेहूं में सिंचाई करें (35 मिमी)।',
        explanation_text: 'CRI stage moisture check.',
        spoken_text: 'गेहूं में सिंचाई करें।',
        card_summary: { title: 'Irrigation Advice', fields: { net_mm: 35 } },
        sms_preview: 'KS: Irrigate 35 mm',
        sms_encoding: 'UCS-2',
        sms_segments: 1,
        pending_action: null,
        escalation: null,
        warnings: [],
        grounding_passed: true,
      }),
    });
  });

  await page.route('**/advisor/tts', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        session_id: 'sess_mob_1',
        turn_id: 'turn_mob_1',
        language: 'hi',
        audio_base64: TINY_WAV_BASE64,
        audio_mime_type: 'audio/wav',
        tts_provider: 'cloud_tts_chirp3',
        tts_status: 'ok',
        voice_name: 'hi-IN-Chirp3-HD-Aoede',
        latency_ms: 50.0,
      }),
    });
  });

  const assertNoHorizontalOverflow = async () => {
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(overflow).toBe(false);
  };

  await page.goto('/login');
  await assertNoHorizontalOverflow();

  await page.getByRole('button', { name: /Enter Demo Mode/i }).click();
  await page.waitForURL('**/farmer', { timeout: 15_000 });
  await assertNoHorizontalOverflow();

  // Verify mobile bottom navigation bar switches cleanly between Inventory & Plots
  const mobileNav = page.getByLabel('Farmer mobile navigation');
  await expect(mobileNav).toBeVisible();
  await mobileNav.getByRole('button', { name: 'Inventory' }).click();
  await assertNoHorizontalOverflow();
  await mobileNav.getByRole('button', { name: 'Plots' }).click();
  await assertNoHorizontalOverflow();

  // Open Voice Drawer on mobile, verify bottom-sheet ergonomics & typed query
  await page.getByTestId('open-voice-drawer-btn').click();
  await expect(page.getByTestId('voice-advisor-drawer')).toBeVisible();
  await assertNoHorizontalOverflow();

  await page.getByPlaceholder('Or type a question...').fill('क्या आज पानी देना है?');
  await page.getByLabel('Send question').click();
  await expect(page.getByTestId('advisor-action-banner')).toBeVisible({ timeout: 10_000 });
  expect(pageErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});
