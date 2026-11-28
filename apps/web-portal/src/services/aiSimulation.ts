/**
 * aiSimulation.ts — Typed FastAPI client for the KisaanSaathi v3.0 CrewAI Engine.
 *
 * Connects the React Web Portal to:
 *   - POST /batches/{batch_id}/publish
 *   - POST /simulate
 *   - POST /deals
 *   - POST /deals/{deal_id}/verify-pin
 *   - POST /deals/{deal_id}/confirm-payment
 *   - POST /deals/{deal_id}/cancel
 *   - POST /deals/{deal_id}/review
 *   - POST /auth/telegram-link-token
 *   - GET  /health
 */

import type { DeliveryTerm, MandiFeeMode, PaymentStatus } from '../types';

const API_OVERRIDE_STORAGE_KEY = 'kisaansaathi_api_url';

export function getBackendBaseUrl(): string {
  if (typeof window !== 'undefined') {
    try {
      const params = new URLSearchParams(window.location.search);
      const qp = params.get('api')?.trim();
      if (qp && /^https?:\/\//i.test(qp)) {
        const cleanQp = qp.replace(/\/+$/, '');
        localStorage.setItem(API_OVERRIDE_STORAGE_KEY, cleanQp);
        return cleanQp;
      }
      const saved = localStorage.getItem(API_OVERRIDE_STORAGE_KEY)?.trim();
      if (saved && /^https?:\/\//i.test(saved)) {
        return saved.replace(/\/+$/, '');
      }
    } catch {
      // Ignore storage or query access errors
    }
  }

  const configured =
    import.meta.env.VITE_API_BASE_URL || import.meta.env.VITE_CREWAI_ENGINE_URL;
  if (configured && configured.trim()) {
    return configured.trim().replace(/\/+$/, '');
  }

  if (
    typeof window !== 'undefined' &&
    window.location.protocol === 'http:' &&
    window.location.hostname &&
    window.location.hostname !== 'localhost' &&
    window.location.hostname !== '127.0.0.1'
  ) {
    return `http://${window.location.hostname}:8000`;
  }

  return 'http://localhost:8000';
}

export function setBackendBaseUrlOverride(url: string | null): string {
  if (typeof window !== 'undefined') {
    try {
      if (url && /^https?:\/\//i.test(url.trim())) {
        localStorage.setItem(API_OVERRIDE_STORAGE_KEY, url.trim().replace(/\/+$/, ''));
      } else {
        localStorage.removeItem(API_OVERRIDE_STORAGE_KEY);
      }
    } catch {
      // Ignore storage errors
    }
  }
  return getBackendBaseUrl();
}

export const CREWAI_ENGINE_URL = getBackendBaseUrl();

export interface PublishBatchApiResponse {
  batch_id: string;
  status: string;
  message: string;
}

export interface SimulateResponse {
  batch_id: string;
  status: string;
  simulation_state: string;
  recommendations_count: number;
  rejected_bids_count: number;
  message: string;
}

export interface CreateDealApiResponse {
  deal_id: string;
  batch_id: string;
  bid_id: string;
  bid_revision_locked: number;
  route_id: string | null;
  delivery_term: DeliveryTerm;
  trips_required: number;
  status: string;
  agreed_price_per_qtl: number;
  agreed_net_realization_estimate: number;
  message: string;
}

export interface VerifyPinApiResponse {
  deal_id: string;
  batch_id: string;
  stage: 'farmgate' | 'scale';
  status: string;
  farmgate_verified: boolean;
  scale_verified: boolean;
  message: string;
}

export interface ConfirmPaymentApiResponse {
  deal_id: string;
  status: string;
  payment_status: PaymentStatus;
  message: string;
}

export interface CancelDealApiResponse {
  deal_id: string;
  batch_id: string;
  route_id: string | null;
  status: string;
  message: string;
}

export interface ReviewApiResponse {
  deal_id: string;
  target_uid: string;
  target_role: string;
  rating: number;
  new_trust_score: number;
  new_user_status: string;
  completed_deals_count: number;
  rating_sum: number;
  rating_count: number;
  message: string;
}

export interface TelegramTokenApiResponse {
  deep_link: string;
  expires_in_seconds: number;
  expires_at: string;
}

export interface SimulationError {
  detail: string;
  statusCode: number;
}

let appCheckTokenProvider: (() => Promise<string | null>) | null = null;

export function registerAppCheckTokenProvider(provider: () => Promise<string | null>) {
  appCheckTokenProvider = provider;
}

export async function getAppCheckTokenHeader(): Promise<string | null> {
  if (!appCheckTokenProvider) return null;
  try {
    return await appCheckTokenProvider();
  } catch {
    return null;
  }
}

async function apiPost<T>(
  path: string,
  body: unknown,
  idToken: string,
  extraHeaders: Record<string, string> = {}
): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${idToken}`,
    ...extraHeaders,
  };
  if (appCheckTokenProvider) {
    try {
      const acToken = await appCheckTokenProvider();
      if (acToken) {
        headers['X-Firebase-AppCheck'] = acToken;
      }
    } catch {
      // Optional when App Check is not enforced locally
    }
  }

  const baseUrl = getBackendBaseUrl();
  const response = await fetch(`${baseUrl}${path}`, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });

  if (!response.ok) {
    let detail = `Request to ${path} failed (${response.status}).`;
    try {
      const errorBody = await response.json();
      detail = errorBody.detail || detail;
    } catch {
      // Response body wasn't JSON
    }
    const error: SimulationError = {
      detail,
      statusCode: response.status,
    };
    throw error;
  }

  return response.json() as Promise<T>;
}

export const publishBatchViaApi = async (
  batchId: string,
  idToken: string
): Promise<PublishBatchApiResponse> => {
  return apiPost<PublishBatchApiResponse>(
    `/batches/${encodeURIComponent(batchId)}/publish`,
    {},
    idToken,
    { 'Idempotency-Key': crypto.randomUUID() }
  );
};

export const runSimulation = async (
  batchId: string,
  idToken: string,
  trigger: 'manual' | 'auto_bid_debounce' = 'manual',
  feeMode?: MandiFeeMode
): Promise<SimulateResponse> => {
  return apiPost<SimulateResponse>(
    '/simulate',
    { batch_id: batchId, trigger, ...(feeMode ? { fee_mode: feeMode } : {}) },
    idToken
  );
};

export const bookDealViaApi = async (
  batchId: string,
  bidId: string,
  routeId: string | null,
  idToken: string,
  expectedBidRevision: number = 0
): Promise<CreateDealApiResponse> => {
  return apiPost<CreateDealApiResponse>(
    '/deals',
    {
      batch_id: batchId,
      bid_id: bidId,
      route_id: routeId,
      expected_bid_revision: expectedBidRevision,
    },
    idToken,
    { 'Idempotency-Key': crypto.randomUUID() }
  );
};

export const verifyDealPinViaApi = async (
  dealId: string,
  stage: 'farmgate' | 'scale',
  pin: string,
  idToken: string
): Promise<VerifyPinApiResponse> => {
  return apiPost<VerifyPinApiResponse>(
    `/deals/${encodeURIComponent(dealId)}/verify-pin`,
    { stage, pin },
    idToken
  );
};

export const confirmDealPaymentViaApi = async (
  dealId: string,
  status: 'FARMER_CONFIRMED_RECEIVED' | 'DISPUTED',
  idToken: string
): Promise<ConfirmPaymentApiResponse> => {
  return apiPost<ConfirmPaymentApiResponse>(
    `/deals/${encodeURIComponent(dealId)}/confirm-payment`,
    { status },
    idToken,
    { 'Idempotency-Key': crypto.randomUUID() }
  );
};

export const cancelDealViaApi = async (
  dealId: string,
  reason: string,
  idToken: string
): Promise<CancelDealApiResponse> => {
  return apiPost<CancelDealApiResponse>(
    `/deals/${encodeURIComponent(dealId)}/cancel`,
    { reason },
    idToken,
    { 'Idempotency-Key': crypto.randomUUID() }
  );
};

export const submitDealReviewViaApi = async (
  dealId: string,
  targetRole: 'buyer' | 'farmer' | 'transporter',
  rating: number,
  idToken: string,
  reviewerRole?: 'farmer' | 'buyer'
): Promise<ReviewApiResponse> => {
  return apiPost<ReviewApiResponse>(
    `/deals/${encodeURIComponent(dealId)}/review`,
    {
      target_role: targetRole,
      rating,
      ...(reviewerRole ? { reviewer_role: reviewerRole } : {}),
    },
    idToken
  );
};

export const requestTelegramLinkToken = async (
  idToken: string
): Promise<TelegramTokenApiResponse> => {
  return apiPost<TelegramTokenApiResponse>('/auth/telegram-link-token', {}, idToken);
};

export const checkEngineHealth = async (): Promise<boolean> => {
  try {
    const response = await fetch(`${getBackendBaseUrl()}/health`, {
      method: 'GET',
      signal: AbortSignal.timeout(4000),
    });
    return response.ok;
  } catch {
    return false;
  }
};
