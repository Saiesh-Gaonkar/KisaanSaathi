import { getAppCheckTokenHeader, getBackendBaseUrl } from './aiSimulation';
import { getCurrentIdToken } from './firebase';
import type {
  CropId,
  IrrigationType,
  PlotAreaUnit,
  PreferredLanguage,
  SoilLabel,
} from '../types';

export const ADVISOR_API_BASE_URL: string = getBackendBaseUrl();

function formatNetworkFetchError(err: any, targetBaseUrl: string): Error {
  const raw = String(err?.message || err || '');
  if (
    /failed to fetch|load failed|networkerror|network request failed/i.test(raw)
  ) {
    return new Error(
      `Cannot reach Voice AI backend at ${targetBaseUrl}. If you are using mobile/hosted mode, set a live Cloud Run or HTTPS backend URL below.`
    );
  }
  return err instanceof Error ? err : new Error(raw || 'Network request failed.');
}

export interface PendingAction {
  action_id: string;
  action_type: 'SAVE_SOIL_PROFILE' | 'CONFIRM_IRRIGATION' | 'CONFIRM_SPRAY' | 'SAVE_PLOT';
  summary: string;
  payload: Record<string, unknown>;
  payload_hash: string;
  expires_at: string;
  consumed: boolean;
}

export interface CardSummary {
  title: string;
  subtitle?: string;
  fields: Record<string, unknown>;
}

export interface AdvisorTurnResponse {
  session_id: string;
  turn_id?: string | null;
  language: PreferredLanguage | string;
  intent: string;
  confidence: number;
  action_sentence: string;
  explanation_text: string;
  spoken_text: string;
  card_summary: CardSummary;
  sms_preview: string;
  sms_encoding: 'GSM-7' | 'UCS-2';
  sms_segments: number;
  pending_action?: PendingAction | null;
  escalation?: string | null;
  warnings: string[];
  grounding_passed: boolean;
  used_fallback_template?: boolean;
  transcript?: string | null;
  detected_language?: string | null;
  audio_confidence?: number | null;
  suggested_language_switch?: PreferredLanguage | null;
  needs_transcript_confirmation?: boolean;
  include_audio?: boolean;
  audio_base64?: string | null;
  audio_mime_type?: string | null;
  tts_status?: 'ok' | 'text_only' | null;
}

export interface VoiceTtsResponse {
  session_id: string;
  turn_id: string;
  language: string;
  audio_base64: string | null;
  audio_mime_type: string | null;
  tts_provider: string;
  tts_status: 'ok' | 'text_only';
  voice_name?: string | null;
  latency_ms: number;
  warning?: string | null;
}

export interface AdvisorConfirmResponse {
  session_id: string;
  action_id: string;
  action_type: string;
  status: 'CONFIRMED';
  written_paths: string[];
  message: string;
}

export interface AdvisorApiError {
  statusCode: number;
  detail: string;
}

export interface ApiRequestOptions {
  idToken?: string | null;
  appCheckToken?: string | null;
  idempotencyKey?: string;
  signal?: AbortSignal;
}

export interface SendVoiceTurnParams {
  audioBlob: Blob;
  language: PreferredLanguage;
  sessionId?: string | null;
  plotId?: string | null;
  batchId?: string | null;
  standingWaterObserved?: boolean;
  includeAudio?: boolean;
  uid?: string | null;
}

export interface SendTextTurnParams {
  text: string;
  language: PreferredLanguage;
  sessionId?: string | null;
  plotId?: string | null;
  batchId?: string | null;
  standingWaterObserved?: boolean;
  uid?: string | null;
}

export interface ConfirmPendingActionParams {
  sessionId: string;
  actionId: string;
  payloadHash: string;
  uid?: string | null;
}

export interface UploadShcPhotoParams {
  imageFile: File | Blob;
  plotId?: string | null;
  sessionId?: string | null;
  language: PreferredLanguage;
  uid?: string | null;
}

export interface PlotCreatePayload {
  plot_name: string;
  crop_id: CropId;
  sowing_date: string;
  soil_label: SoilLabel;
  area_value: number;
  input_unit: PlotAreaUnit;
  irrigation_type: IrrigationType;
  pump_discharge_lph?: number | null;
  establishment_method?: 'transplanted' | 'dsr' | null;
  lat?: number | null;
  lng?: number | null;
  state_code?: string | null;
  district_code?: string | null;
  district?: string | null;
  village?: string | null;
  uid?: string | null;
}

export interface PlotUpdatePayload {
  plot_name?: string;
  crop_id?: CropId;
  sowing_date?: string;
  soil_label?: SoilLabel;
  area_value?: number;
  input_unit?: PlotAreaUnit;
  irrigation_type?: IrrigationType;
  pump_discharge_lph?: number | null;
  establishment_method?: 'transplanted' | 'dsr' | null;
  lat?: number | null;
  lng?: number | null;
  state_code?: string | null;
  district_code?: string | null;
  district?: string | null;
  village?: string | null;
  uid?: string | null;
}

export interface IrrigationEventPayload {
  irrigated_at?: string;
  net_mm?: number;
  gross_mm?: number;
  total_liters?: number;
  notes?: string;
  uid?: string | null;
}

export interface IrrigationEventResponse {
  event_id: string;
  plot_id: string;
  irrigated_at: string;
  irrigated_date: string;
  irrigated_at_ist: string;
  last_irrigated_at: string;
  written_paths: string[];
}

export function createIdempotencyKey(prefix = 'idem'): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}_${crypto.randomUUID()}`;
  }
  return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
}

async function resolveAuthHeaders(
  options: ApiRequestOptions = {},
  requireIdempotency = false
): Promise<Record<string, string>> {
  const headers: Record<string, string> = {};
  const idToken =
    options.idToken !== undefined ? options.idToken : await getCurrentIdToken();
  if (idToken) {
    headers.Authorization = `Bearer ${idToken}`;
  }
  const appCheckToken =
    options.appCheckToken !== undefined
      ? options.appCheckToken
      : await getAppCheckTokenHeader();
  if (appCheckToken) {
    headers['X-Firebase-AppCheck'] = appCheckToken;
  }
  if (requireIdempotency) {
    headers['Idempotency-Key'] = options.idempotencyKey || createIdempotencyKey();
  } else if (options.idempotencyKey) {
    headers['Idempotency-Key'] = options.idempotencyKey;
  }
  return headers;
}

async function parseApiResponse<T>(response: Response, path: string): Promise<T> {
  if (!response.ok) {
    let detail = `Request to ${path} failed (${response.status}).`;
    try {
      const errBody = await response.json();
      if (typeof errBody?.detail === 'string') {
        detail = errBody.detail;
      }
    } catch {
      // Ignore non-JSON error responses
    }
    const err: AdvisorApiError = { statusCode: response.status, detail };
    throw err;
  }
  return (await response.json()) as T;
}

/**
 * Execute an idempotent request once using a caller-supplied or fixed per-attempt
 * Idempotency-Key, reusing the EXACT same key if transient network retry runs.
 */
async function fetchWithIdempotentRetry(
  path: string,
  buildInit: (headers: Record<string, string>) => RequestInit,
  options: ApiRequestOptions,
  requireIdempotency: boolean
): Promise<Response> {
  const baseUrl = getBackendBaseUrl();
  const url = `${baseUrl}${path}`;
  const stableKey =
    options.idempotencyKey || (requireIdempotency ? createIdempotencyKey() : undefined);
  const headers = await resolveAuthHeaders(
    { ...options, idempotencyKey: stableKey },
    requireIdempotency
  );

  try {
    return await fetch(url, { ...buildInit(headers), signal: options.signal });
  } catch (networkErr: any) {
    if (networkErr?.name === 'AbortError') {
      throw networkErr;
    }
    if (stableKey) {
      try {
        // Transient network error: retry ONCE reusing exact same Idempotency-Key
        return await fetch(url, { ...buildInit(headers), signal: options.signal });
      } catch (retryErr: any) {
        if (retryErr?.name === 'AbortError') throw retryErr;
        throw formatNetworkFetchError(retryErr, baseUrl);
      }
    }
    throw formatNetworkFetchError(networkErr, baseUrl);
  }
}

export async function sendVoiceTurn(
  params: SendVoiceTurnParams,
  options: ApiRequestOptions = {}
): Promise<AdvisorTurnResponse> {
  const form = new FormData();
  const mime = params.audioBlob.type || 'audio/webm';
  const ext = mime.includes('ogg')
    ? 'ogg'
    : mime.includes('mp4')
      ? 'm4a'
      : mime.includes('wav')
        ? 'wav'
        : mime.includes('mpeg')
          ? 'mp3'
          : 'webm';
  form.append('audio', params.audioBlob, `farmer_voice.${ext}`);
  form.append('language', params.language);
  form.append('include_audio', String(Boolean(params.includeAudio)));
  if (params.sessionId) form.append('session_id', params.sessionId);
  if (params.plotId) form.append('plot_id', params.plotId);
  if (params.batchId) form.append('batch_id', params.batchId);
  if (params.standingWaterObserved !== undefined) {
    form.append('standing_water_observed', String(params.standingWaterObserved));
  }
  if (params.uid) form.append('uid', params.uid);

  const response = await fetchWithIdempotentRetry(
    '/advisor/voice-turn',
    (headers) => ({
      method: 'POST',
      headers,
      body: form,
    }),
    options,
    true
  );
  return parseApiResponse<AdvisorTurnResponse>(response, '/advisor/voice-turn');
}

export async function sendTextTurn(
  params: SendTextTurnParams,
  options: ApiRequestOptions = {}
): Promise<AdvisorTurnResponse> {
  const payload: Record<string, unknown> = {
    text: params.text,
    language: params.language,
  };
  if (params.sessionId) payload.session_id = params.sessionId;
  if (params.plotId) payload.plot_id = params.plotId;
  if (params.batchId) payload.batch_id = params.batchId;
  if (params.standingWaterObserved !== undefined) {
    payload.standing_water_observed = params.standingWaterObserved;
  }
  if (params.uid) payload.uid = params.uid;

  const response = await fetchWithIdempotentRetry(
    '/advisor/turn',
    (headers) => ({
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
    options,
    true
  );
  return parseApiResponse<AdvisorTurnResponse>(response, '/advisor/turn');
}

export interface FetchTurnAudioOptions extends ApiRequestOptions {
  uid?: string | null;
}

/** Execute a non-idempotent API call against the active backend base URL with readable network errors. */
async function advisorFetch<T>(
  path: string,
  init: RequestInit
): Promise<T> {
  const baseUrl = getBackendBaseUrl();
  try {
    const response = await fetch(`${baseUrl}${path}`, init);
    return parseApiResponse<T>(response, path);
  } catch (err: any) {
    if (err?.statusCode || err?.name === 'AbortError') throw err;
    throw formatNetworkFetchError(err, baseUrl);
  }
}

export async function fetchTurnAudio(
  sessionId: string,
  turnId: string,
  options: FetchTurnAudioOptions = {}
): Promise<VoiceTtsResponse> {
  const headers = await resolveAuthHeaders(options, false);
  const body: Record<string, string> = { session_id: sessionId, turn_id: turnId };
  if (options.uid) {
    body.uid = options.uid;
  }
  return advisorFetch<VoiceTtsResponse>('/advisor/tts', {
    method: 'POST',
    headers: { ...headers, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: options.signal,
  });
}

export async function confirmPendingAction(
  params: ConfirmPendingActionParams,
  options: ApiRequestOptions = {}
): Promise<AdvisorConfirmResponse> {
  const body: Record<string, unknown> = {
    session_id: params.sessionId,
    action_id: params.actionId,
    payload_hash: params.payloadHash,
  };
  if (params.uid) body.uid = params.uid;

  const response = await fetchWithIdempotentRetry(
    '/advisor/confirm',
    (headers) => ({
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
    options,
    true
  );
  return parseApiResponse<AdvisorConfirmResponse>(response, '/advisor/confirm');
}

export async function uploadShcPhoto(
  params: UploadShcPhotoParams,
  options: ApiRequestOptions = {}
): Promise<AdvisorTurnResponse> {
  const form = new FormData();
  form.append('image', params.imageFile, 'soil_health_card.jpg');
  form.append('language', params.language);
  if (params.plotId) form.append('plot_id', params.plotId);
  if (params.sessionId) form.append('session_id', params.sessionId);
  if (params.uid) form.append('uid', params.uid);

  const headers = await resolveAuthHeaders(options, false);
  return advisorFetch<AdvisorTurnResponse>('/advisor/shc-upload', {
    method: 'POST',
    headers,
    body: form,
    signal: options.signal,
  });
}

export async function createPlot(
  payload: PlotCreatePayload,
  options: ApiRequestOptions = {}
): Promise<Record<string, unknown>> {
  const headers = await resolveAuthHeaders(options, false);
  return advisorFetch<Record<string, unknown>>('/plots', {
    method: 'POST',
    headers: { ...headers, 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal: options.signal,
  });
}

export async function updatePlot(
  plotId: string,
  payload: PlotUpdatePayload,
  options: ApiRequestOptions = {}
): Promise<Record<string, unknown>> {
  const headers = await resolveAuthHeaders(options, false);
  return advisorFetch<Record<string, unknown>>(
    `/plots/${encodeURIComponent(plotId)}`,
    {
      method: 'PATCH',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: options.signal,
    }
  );
}

export async function logIrrigationEvent(
  plotId: string,
  payload: IrrigationEventPayload = {},
  options: ApiRequestOptions = {}
): Promise<IrrigationEventResponse> {
  const headers = await resolveAuthHeaders(options, false);
  return advisorFetch<IrrigationEventResponse>(
    `/plots/${encodeURIComponent(plotId)}/irrigation-events`,
    {
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: options.signal,
    }
  );
}
