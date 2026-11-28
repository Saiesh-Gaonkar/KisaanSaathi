import { initializeApp, getApps, getApp } from 'firebase/app';
import {
  initializeAppCheck,
  ReCaptchaEnterpriseProvider,
  getToken as getAppCheckToken,
} from 'firebase/app-check';
import { getAnalytics, isSupported } from 'firebase/analytics';
import {
  getAuth,
  connectAuthEmulator,
  GoogleAuthProvider,
  signInWithPopup,
  signInAnonymously,
  createUserWithEmailAndPassword,
  signInWithEmailAndPassword,
  updateProfile,
  signOut as fbSignOut,
} from 'firebase/auth';
import {
  getFirestore,
  connectFirestoreEmulator,
  doc,
  getDoc,
  setDoc,
  updateDoc,
  deleteDoc,
  collection,
  getDocs,
  writeBatch,
  Timestamp,
  serverTimestamp,
} from 'firebase/firestore';
import {
  KARNATAKA_LOCATION_PRESETS,
  buildDistrictCode,
  encodeGeohash,
  roundCoarseLocation,
} from '../data/cropCatalog';
import {
  computeBayesianTrustScore,
  computeEstimatedTrip1Price,
  computeNetRealization,
} from './demoFallbackMath';
import {
  bookDealViaApi,
  cancelDealViaApi,
  confirmDealPaymentViaApi,
  publishBatchViaApi,
  registerAppCheckTokenProvider,
  requestTelegramLinkToken,
  submitDealReviewViaApi,
  verifyDealPinViaApi,
} from './aiSimulation';
import {
  createPlot as createPlotViaApi,
  logIrrigationEvent as logIrrigationViaApi,
  updatePlot as updatePlotViaApi,
} from './advisorApi';
import type {
  IrrigationEventResponse,
  PlotCreatePayload,
  PlotUpdatePayload,
} from './advisorApi';
import type {
  UserProfile,
  PrivateUserProfile,
  UnifiedLocation,
  PreferredLanguage,
  FarmPlot,
  PlotAreaUnit,
  SoilLabel,
  CropId,
  IrrigationType,
  InputWeightUnit,
  InventoryBatch,
  BatchPrivateTerms,
  BatchAdvisory,
  BuyerBid,
  TransporterRoute,
  RouteSurcharges,
  DealAndReview,
  DealSecret,
  DealVerificationStatus,
  UserRole,
} from '../types';

const envApiKey = import.meta.env.VITE_FIREBASE_API_KEY;
export const isLiveFirebaseConfigured = Boolean(
  envApiKey && envApiKey.trim() !== '' && !envApiKey.includes('YOUR_')
);

export const firebaseConfig = {
  apiKey: import.meta.env.VITE_FIREBASE_API_KEY || '',
  authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN || 'kisaansaathi-28cec.firebaseapp.com',
  projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID || 'kisaansaathi-28cec',
  storageBucket: import.meta.env.VITE_FIREBASE_STORAGE_BUCKET || 'kisaansaathi-28cec.firebasestorage.app',
  messagingSenderId: import.meta.env.VITE_FIREBASE_MESSAGING_SENDER_ID || '350146630987',
  appId: import.meta.env.VITE_FIREBASE_APP_ID || '1:350146630987:web:ae00aa96e9b9ca4fda04ce',
  measurementId: import.meta.env.VITE_FIREBASE_MEASUREMENT_ID || 'G-VSDGG1H78C',
};

let app: any;
let auth: any;
let db: any;
let analytics: any = null;
let googleProvider: GoogleAuthProvider | null = null;
let appCheck: any = null;

if (isLiveFirebaseConfigured) {
  try {
    app = getApps().length > 0 ? getApp() : initializeApp(firebaseConfig);
    auth = getAuth(app);
    db = getFirestore(app);
    googleProvider = new GoogleAuthProvider();

    if (
      import.meta.env.VITE_USE_EMULATOR === 'true' &&
      !(globalThis as any).__KS_EMULATORS_CONNECTED
    ) {
      connectAuthEmulator(auth, 'http://127.0.0.1:9099', { disableWarnings: true });
      connectFirestoreEmulator(db, '127.0.0.1', 8080);
      (globalThis as any).__KS_EMULATORS_CONNECTED = true;
    }

    const debugToken = import.meta.env.VITE_FIREBASE_APPCHECK_DEBUG_TOKEN;
    if (debugToken && typeof self !== 'undefined') {
      (self as any).FIREBASE_APPCHECK_DEBUG_TOKEN =
        debugToken === 'true' ? true : debugToken;
    }

    const recaptchaSiteKey = import.meta.env.VITE_RECAPTCHA_ENTERPRISE_SITE_KEY;
    if (
      recaptchaSiteKey &&
      recaptchaSiteKey.trim() !== '' &&
      !recaptchaSiteKey.includes('YOUR_')
    ) {
      appCheck = initializeAppCheck(app, {
        provider: new ReCaptchaEnterpriseProvider(recaptchaSiteKey.trim()),
        isTokenAutoRefreshEnabled: true,
      });
      registerAppCheckTokenProvider(async () => {
        if (!appCheck) return null;
        try {
          const res = await getAppCheckToken(appCheck, false);
          return res?.token || null;
        } catch {
          return null;
        }
      });
    }

    isSupported()
      .then((supported) => {
        if (supported) {
          analytics = getAnalytics(app);
        }
      })
      .catch(() => {});
  } catch (err) {
    console.warn('Firebase init warning:', err);
  }
}

export { app, auth, db, googleProvider, analytics, appCheck };

export const formatINR = (value: number | undefined | null): string => {
  if (value === undefined || value === null || isNaN(value)) return '₹0';
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 2,
  }).format(value);
};

export const generateVerificationPin = (): string => {
  return Math.floor(1000 + Math.random() * 9000).toString();
};

export const toDateMs = (value: any): number => {
  if (!value) return 0;
  if (typeof value === 'number') return value;
  if (typeof value === 'string') {
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? 0 : parsed;
  }
  if (typeof value.toMillis === 'function') return value.toMillis();
  if (typeof value.seconds === 'number') return value.seconds * 1000;
  return 0;
};

/* -------------------------------------------------------------
 * LOCAL DEMO STATE STORE
 * ------------------------------------------------------------- */
const STORAGE_PREFIX = 'kisaansaathi_local_';
const DEMO_SESSION_KEY = 'kisaansaathi_demo_session_uid';

export const getLocalCollection = <T>(key: string): T[] => {
  try {
    const raw = localStorage.getItem(STORAGE_PREFIX + key);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
};

export const saveLocalCollection = <T>(key: string, data: T[]) => {
  try {
    localStorage.setItem(STORAGE_PREFIX + key, JSON.stringify(data));
    window.dispatchEvent(new CustomEvent(`kisaansaathi_update_${key}`));
  } catch (err) {
    console.error('Local storage write error:', err);
  }
};

export const getEffectiveSessionUid = (): string => {
  return auth?.currentUser?.uid || localStorage.getItem(DEMO_SESSION_KEY) || 'local_demo';
};

export const getDemoPersonaUid = (
  sessionUid: string,
  role: UserRole,
  variant: 1 | 2 = 1
): string => {
  const roleSlug = role === 'wholesaler' ? 'buyer' : role;
  return variant === 1 ? `demo_${sessionUid}_${roleSlug}` : `demo_${sessionUid}_${roleSlug}2`;
};

export const generateId = (prefix: string, ...collectionPath: string[]): string => {
  if (isLiveFirebaseConfigured && db && collectionPath.length > 0) {
    return doc(collection(db, ...(collectionPath as [string, ...string[]]))).id;
  }
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}_${crypto.randomUUID().replace(/-/g, '').slice(0, 12)}`;
  }
  return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
};

export const normalizeLocationForWrite = (loc: UnifiedLocation): UnifiedLocation => ({
  ...loc,
  lat: Number(loc.lat),
  lng: Number(loc.lng),
  geohash: loc.geohash || encodeGeohash(Number(loc.lat), Number(loc.lng), 5),
  district_code: loc.district_code || buildDistrictCode(loc.state_code || 'KA', loc.district),
  pincode: loc.pincode && loc.pincode.trim() ? loc.pincode.trim() : null,
  source: loc.source || 'geocode',
});

const futureExpiry = (hoursFromNow: number): any => {
  const dt = new Date(Date.now() + hoursFromNow * 3600 * 1000);
  return isLiveFirebaseConfigured && db && auth?.currentUser
    ? Timestamp.fromDate(dt)
    : dt.toISOString();
};

export const getCurrentIdToken = async (): Promise<string | null> => {
  if (isLiveFirebaseConfigured && auth?.currentUser) {
    try {
      return await auth.currentUser.getIdToken();
    } catch {
      return null;
    }
  }
  return null;
};

/* -------------------------------------------------------------
 * AUTH SERVICE (Anonymous Demo Auth + Email/Google)
 * ------------------------------------------------------------- */

export const signInDemoAnonymously = async (): Promise<any | null> => {
  if (!isLiveFirebaseConfigured || !auth) return null;
  if (auth.currentUser) return auth.currentUser;
  try {
    const res = await signInAnonymously(auth);
    return res.user;
  } catch (err: any) {
    console.warn(
      'Anonymous Firebase auth unavailable (using local demo store):',
      err?.code || err?.message
    );
    return null;
  }
};

export const signInWithGoogle = async (): Promise<any> => {
  if (isLiveFirebaseConfigured && auth && googleProvider) {
    const res = await signInWithPopup(auth, googleProvider);
    return res.user;
  }
  const demoUid = getDemoPersonaUid('local_demo', 'farmer');
  const demoUser = {
    uid: demoUid,
    displayName: 'Ramesh Patel',
    email: 'ramesh.farmer@example.com',
    isAnonymous: true,
  };
  localStorage.setItem('kisaansaathi_demo_auth', JSON.stringify(demoUser));
  window.dispatchEvent(new CustomEvent('kisaansaathi_auth_change'));
  return demoUser;
};

export const signUpWithEmail = async (
  email: string,
  password: string,
  displayName?: string
): Promise<any> => {
  if (isLiveFirebaseConfigured && auth) {
    const res = await createUserWithEmailAndPassword(auth, email, password);
    if (displayName && res.user) {
      try {
        await updateProfile(res.user, { displayName });
      } catch (err) {
        console.warn('Could not update profile displayName:', err);
      }
    }
    return res.user;
  }
  const demoUser = {
    uid: generateId('user'),
    displayName: displayName || email.split('@')[0],
    email,
  };
  localStorage.setItem('kisaansaathi_demo_auth', JSON.stringify(demoUser));
  window.dispatchEvent(new CustomEvent('kisaansaathi_auth_change'));
  return demoUser;
};

export const signInWithEmail = async (email: string, password: string): Promise<any> => {
  if (isLiveFirebaseConfigured && auth) {
    const res = await signInWithEmailAndPassword(auth, email, password);
    return res.user;
  }
  const demoUser = {
    uid: getDemoPersonaUid('local_demo', 'farmer'),
    displayName: email.split('@')[0],
    email,
  };
  localStorage.setItem('kisaansaathi_demo_auth', JSON.stringify(demoUser));
  window.dispatchEvent(new CustomEvent('kisaansaathi_auth_change'));
  return demoUser;
};

export const buildDemoPersonaProfile = (
  role: UserRole,
  sessionUid: string
): UserProfile => {
  const nowIso = new Date().toISOString();
  const base: Record<UserRole, Omit<UserProfile, 'uid' | 'demo_owner_uid'>> = {
    farmer: {
      name: 'Ramesh Patel',
      role: 'farmer',
      user_status: 'VERIFIED',
      location: normalizeLocationForWrite(KARNATAKA_LOCATION_PRESETS.hubballi),
      preferred_language: 'en',
      trust_score: 4.8,
      rating_sum: 67.2,
      rating_count: 14,
      completed_deals_count: 14,
      payment_defaults_count: 0,
      is_demo: true,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    wholesaler: {
      name: 'Pooja Agarwal (FreshMart Traders)',
      role: 'wholesaler',
      user_status: 'VERIFIED',
      location: normalizeLocationForWrite(KARNATAKA_LOCATION_PRESETS.belagavi),
      preferred_language: 'en',
      trust_score: 4.6,
      rating_sum: 128.8,
      rating_count: 28,
      completed_deals_count: 28,
      payment_defaults_count: 0,
      is_demo: true,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    transporter: {
      name: 'Raju Gounder (Express Haulage)',
      role: 'transporter',
      user_status: 'VERIFIED',
      location: normalizeLocationForWrite(KARNATAKA_LOCATION_PRESETS.dharwad),
      preferred_language: 'en',
      trust_score: 4.9,
      rating_sum: 156.8,
      rating_count: 32,
      completed_deals_count: 32,
      payment_defaults_count: 0,
      is_demo: true,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
  };

  return {
    uid: getDemoPersonaUid(sessionUid, role),
    demo_owner_uid: sessionUid,
    ...base[role],
  };
};

const ensureDemoPersonaInFirestore = async (
  profile: UserProfile,
  sessionUid: string
): Promise<void> => {
  if (!isLiveFirebaseConfigured || !db || !auth?.currentUser) return;
  try {
    const userRef = doc(db, 'users', profile.uid);
    const snap = await getDoc(userRef);
    if (!snap.exists()) {
      await setDoc(userRef, {
        ...profile,
        created_at: serverTimestamp(),
        updated_at: serverTimestamp(),
      });
    }
    const privRef = doc(db, 'users', profile.uid, 'private', 'profile');
    const privSnap = await getDoc(privRef);
    if (!privSnap.exists()) {
      const privDoc: PrivateUserProfile = {
        email: `${profile.role}.demo@kisaansaathi.local`,
        phone: null,
        soil_profile: null,
        is_demo: true,
        demo_owner_uid: sessionUid,
        schema_version: '3.0',
        created_at: serverTimestamp(),
        updated_at: serverTimestamp(),
      };
      await setDoc(privRef, privDoc);
    }
  } catch (err) {
    console.warn('Could not sync demo persona doc to Firestore:', err);
  }
};

export const switchDemoUser = (
  role: UserRole,
  sessionUidOverride?: string
): UserProfile => {
  const sessionUid = sessionUidOverride || getEffectiveSessionUid();
  const selected = buildDemoPersonaProfile(role, sessionUid);

  localStorage.setItem(DEMO_SESSION_KEY, sessionUid);
  localStorage.setItem(
    'kisaansaathi_demo_auth',
    JSON.stringify({
      uid: selected.uid,
      displayName: selected.name,
      isAnonymous: true,
      sessionUid,
    })
  );
  localStorage.setItem('kisaansaathi_demo_profile', JSON.stringify(selected));
  localStorage.setItem('kisaansaathi_is_demo', 'true');

  const users = getLocalCollection<UserProfile>('users');
  const existing = users.find((u) => u.uid === selected.uid);
  const nextProfile = existing || selected;
  if (!existing) {
    users.push(selected);
    saveLocalCollection('users', users);
  }

  void ensureDemoPersonaInFirestore(nextProfile, sessionUid);

  window.dispatchEvent(new CustomEvent('kisaansaathi_auth_change'));
  return nextProfile;
};

export const logOut = async (): Promise<void> => {
  if (isLiveFirebaseConfigured && auth) {
    await fbSignOut(auth);
  }
  localStorage.removeItem('kisaansaathi_demo_auth');
  localStorage.removeItem('kisaansaathi_demo_profile');
  localStorage.removeItem('kisaansaathi_is_demo');
  localStorage.removeItem(DEMO_SESSION_KEY);
  window.dispatchEvent(new CustomEvent('kisaansaathi_auth_change'));
};

/* -------------------------------------------------------------
 * PUBLIC PROFILE + PRIVATE SUBCOLLECTION + PLOTS CRUD (Spec §3)
 * ------------------------------------------------------------- */

export const getUserProfile = async (uid: string): Promise<UserProfile | null> => {
  if (isLiveFirebaseConfigured && db) {
    try {
      const userDoc = await getDoc(doc(db, 'users', uid));
      if (userDoc.exists()) {
        return userDoc.data() as UserProfile;
      }
    } catch (err) {
      console.warn('Error reading user profile from Firestore:', err);
    }
    if (!uid.startsWith('demo_')) {
      return null;
    }
  }

  const saved = localStorage.getItem('kisaansaathi_demo_profile');
  if (saved) {
    const p = JSON.parse(saved);
    if (p.uid === uid) return p;
  }
  const users = getLocalCollection<UserProfile>('users');
  return users.find((u) => u.uid === uid) || null;
};

export const createUserProfile = async (
  uid: string,
  name: string,
  email: string,
  role: UserRole,
  location: UnifiedLocation,
  preferredLanguage: PreferredLanguage = 'en'
): Promise<UserProfile> => {
  const nowIso = new Date().toISOString();
  const normalizedLocation = normalizeLocationForWrite(location);

  // Spec §3.3-1: Public doc MUST NOT contain email, phone, telegram_chat_id, or soil_profile
  const publicProfile: UserProfile = {
    uid,
    role,
    user_status: 'PROVISIONAL',
    name,
    location: normalizedLocation,
    preferred_language: preferredLanguage,
    trust_score: 3.5,
    rating_sum: 0,
    rating_count: 0,
    completed_deals_count: 0,
    payment_defaults_count: 0,
    is_demo: false,
    demo_owner_uid: null,
    schema_version: '3.0',
    created_at: isLiveFirebaseConfigured && db && auth?.currentUser ? serverTimestamp() : nowIso,
    updated_at: isLiveFirebaseConfigured && db && auth?.currentUser ? serverTimestamp() : nowIso,
  };

  const privateProfile: PrivateUserProfile = {
    ...(email ? { email } : {}),
    phone: null,
    soil_profile: null,
    is_demo: false,
    demo_owner_uid: null,
    schema_version: '3.0',
    created_at: isLiveFirebaseConfigured && db && auth?.currentUser ? serverTimestamp() : nowIso,
    updated_at: isLiveFirebaseConfigured && db && auth?.currentUser ? serverTimestamp() : nowIso,
  };

  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    const wb = writeBatch(db);
    wb.set(doc(db, 'users', uid), publicProfile);
    wb.set(doc(db, 'users', uid, 'private', 'profile'), privateProfile);
    await wb.commit();
  } else {
    const users = getLocalCollection<UserProfile>('users').filter((u) => u.uid !== uid);
    users.push(publicProfile);
    saveLocalCollection('users', users);
    localStorage.setItem('kisaansaathi_demo_profile', JSON.stringify(publicProfile));
    localStorage.setItem(`kisaansaathi_private_${uid}`, JSON.stringify(privateProfile));
  }
  return publicProfile;
};

export const updatePreferredLanguage = async (
  uid: string,
  preferredLanguage: PreferredLanguage
): Promise<void> => {
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    try {
      await updateDoc(doc(db, 'users', uid), {
        preferred_language: preferredLanguage,
        updated_at: serverTimestamp(),
      });
    } catch (err) {
      if (!uid.startsWith('demo_')) throw err;
    }
  }

  const saved = localStorage.getItem('kisaansaathi_demo_profile');
  if (saved) {
    const p = JSON.parse(saved) as UserProfile;
    if (p.uid === uid) {
      p.preferred_language = preferredLanguage;
      localStorage.setItem('kisaansaathi_demo_profile', JSON.stringify(p));
    }
  }
  const users = getLocalCollection<UserProfile>('users');
  saveLocalCollection(
    'users',
    users.map((u) => (u.uid === uid ? { ...u, preferred_language: preferredLanguage } : u))
  );
  window.dispatchEvent(new CustomEvent('kisaansaathi_auth_change'));
};

export const getPrivateUserProfile = async (uid: string): Promise<PrivateUserProfile | null> => {
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    try {
      const snap = await getDoc(doc(db, 'users', uid, 'private', 'profile'));
      if (snap.exists()) return snap.data() as PrivateUserProfile;
    } catch (err) {
      console.warn('Could not read private profile:', err);
    }
  }
  try {
    const raw = localStorage.getItem(`kisaansaathi_private_${uid}`);
    return raw ? (JSON.parse(raw) as PrivateUserProfile) : null;
  } catch {
    return null;
  }
};

export const requestUserTelegramDeepLink = async (): Promise<{
  deep_link: string;
  expires_at: string;
}> => {
  const token = await getCurrentIdToken();
  if (!token) {
    throw new Error('Sign in with Firebase Auth to generate a Telegram link token.');
  }
  return requestTelegramLinkToken(token);
};

export const getUserPlots = async (userId: string): Promise<FarmPlot[]> => {
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    try {
      const snap = await getDocs(collection(db, 'users', userId, 'plots'));
      return snap.docs.map((d) => d.data() as FarmPlot);
    } catch (err) {
      console.warn('Error fetching plots:', err);
    }
  }
  return getLocalCollection<FarmPlot>(`plots_${userId}`);
};

const FALLBACK_SOIL_MAP: Record<SoilLabel, { soil_type: 'black_cotton' | 'alluvial' | 'red_loamy'; texture_class: 'sandy' | 'sandy_loam' | 'loam' | 'clay_loam' }> = {
  black_soil: { soil_type: 'black_cotton', texture_class: 'clay_loam' },
  red_soil: { soil_type: 'red_loamy', texture_class: 'sandy_loam' },
  alluvial: { soil_type: 'alluvial', texture_class: 'loam' },
  sandy: { soil_type: 'red_loamy', texture_class: 'sandy' },
  district_default: { soil_type: 'alluvial', texture_class: 'loam' },
};

function convertLocalAreaToAcres(value: number, unit: PlotAreaUnit, stateCode: string): number {
  switch (unit) {
    case 'hectare':
      return Number((value * 2.47105).toFixed(4));
    case 'guntha':
      return Number((value / 40).toFixed(4));
    case 'bigha':
      return Number((value * (stateCode === 'PB' || stateCode === 'HR' ? 0.625 : 0.619)).toFixed(4));
    case 'killa':
    case 'acre':
    default:
      return Number(value.toFixed(4));
  }
}

export interface SavePlotFarmerInput {
  plot_name: string;
  crop_id: CropId;
  sowing_date: string;
  soil_label: SoilLabel;
  area_value: number;
  input_unit: PlotAreaUnit;
  irrigation_type: IrrigationType;
  pump_discharge_lph?: number | null;
  establishment_method?: 'transplanted' | 'dsr' | null;
  location: UnifiedLocation;
}

export const saveServerValidatedPlot = async (
  userId: string,
  input: SavePlotFarmerInput,
  existingPlotId?: string,
  isDemo = false,
  demoOwnerUid?: string | null
): Promise<FarmPlot> => {
  const token = await getCurrentIdToken();
  const payloadBase: PlotCreatePayload = {
    plot_name: input.plot_name,
    crop_id: input.crop_id,
    sowing_date: input.sowing_date,
    soil_label: input.soil_label,
    area_value: Number(input.area_value),
    input_unit: input.input_unit,
    irrigation_type: input.irrigation_type,
    pump_discharge_lph: input.pump_discharge_lph ?? null,
    establishment_method: input.establishment_method ?? null,
    lat: Number(input.location.lat),
    lng: Number(input.location.lng),
    state_code: input.location.state_code,
    district_code: input.location.district_code,
    district: input.location.district,
    village: input.location.village,
    uid: userId,
  };

  if (token) {
    const saved = existingPlotId
      ? await updatePlotViaApi(existingPlotId, payloadBase as PlotUpdatePayload)
      : await createPlotViaApi(payloadBase);
    window.dispatchEvent(new CustomEvent(`kisaansaathi_update_plots_${userId}`));
    return saved as unknown as FarmPlot;
  }

  // Strictly offline localStorage demo sandbox fallback (no Firebase session / API)
  const plotId = existingPlotId || generateId('plot');
  const nowIso = new Date().toISOString();
  const ownerUid = isDemo ? (demoOwnerUid ?? getEffectiveSessionUid()) : null;
  const loc = normalizeLocationForWrite(input.location);
  const soilMeta = FALLBACK_SOIL_MAP[input.soil_label] ?? FALLBACK_SOIL_MAP.district_default;
  const existingList = getLocalCollection<FarmPlot>(`plots_${userId}`);
  const prev = existingList.find((p) => p.plot_id === plotId);

  const plotData: FarmPlot = {
    plot_id: plotId,
    user_id: userId,
    plot_name: input.plot_name,
    location: loc,
    area_acres: convertLocalAreaToAcres(Number(input.area_value), input.input_unit, loc.state_code),
    area_value: Number(input.area_value),
    input_unit: input.input_unit,
    irrigation_type: input.irrigation_type,
    pump_discharge_lph: input.pump_discharge_lph ?? null,
    soil_label: input.soil_label,
    soil_type: soilMeta.soil_type,
    texture_class: soilMeta.texture_class,
    current_crop_id: input.crop_id,
    sowing_date: input.sowing_date,
    establishment_method: input.establishment_method ?? null,
    last_irrigated_at: prev?.last_irrigated_at ?? null,
    soil_profile: prev?.soil_profile ?? null,
    is_demo: isDemo,
    demo_owner_uid: ownerUid,
    schema_version: '3.0',
    created_at: prev?.created_at ?? nowIso,
    updated_at: nowIso,
  };

  const next = existingList.filter((p) => p.plot_id !== plotId);
  next.unshift(plotData);
  saveLocalCollection(`plots_${userId}`, next);
  return plotData;
};

export const recordPlotIrrigation = async (
  userId: string,
  plotId: string
): Promise<IrrigationEventResponse> => {
  const token = await getCurrentIdToken();
  if (token) {
    const res = await logIrrigationViaApi(plotId, { uid: userId });
    window.dispatchEvent(new CustomEvent(`kisaansaathi_update_plots_${userId}`));
    return res;
  }

  const now = new Date();
  const nowIso = now.toISOString();
  const istLabel =
    new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata',
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: true,
    }).format(now) + ' IST';

  const existing = getLocalCollection<FarmPlot>(`plots_${userId}`);
  const updated = existing.map((p) =>
    p.plot_id === plotId ? { ...p, last_irrigated_at: nowIso, updated_at: nowIso } : p
  );
  saveLocalCollection(`plots_${userId}`, updated);

  return {
    event_id: generateId('irr'),
    plot_id: plotId,
    irrigated_at: nowIso,
    irrigated_date: nowIso.slice(0, 10),
    irrigated_at_ist: istLabel,
    last_irrigated_at: nowIso,
    written_paths: [`local:users/${userId}/plots/${plotId}`],
  };
};

export const saveUserPlot = async (
  userId: string,
  input: {
    plot_name: string;
    location: UnifiedLocation;
    area_acres: number;
    input_unit?: PlotAreaUnit;
    irrigation_type: IrrigationType;
    current_crop_id: CropId;
    sowing_date: string;
    soil_label?: SoilLabel;
  },
  existingPlotId?: string,
  isDemo = false,
  demoOwnerUid?: string | null
): Promise<string> => {
  const saved = await saveServerValidatedPlot(
    userId,
    {
      plot_name: input.plot_name,
      crop_id: input.current_crop_id,
      sowing_date: input.sowing_date,
      soil_label: input.soil_label || 'district_default',
      area_value: Number(input.area_acres),
      input_unit: input.input_unit || 'acre',
      irrigation_type: input.irrigation_type,
      location: input.location,
    },
    existingPlotId,
    isDemo,
    demoOwnerUid
  );
  return saved.plot_id;
};

export const deleteUserPlot = async (userId: string, plotId: string): Promise<void> => {
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    await deleteDoc(doc(db, 'users', userId, 'plots', plotId));
    window.dispatchEvent(new CustomEvent(`kisaansaathi_update_plots_${userId}`));
  } else {
    const filtered = getLocalCollection<FarmPlot>(`plots_${userId}`).filter(
      (p) => p.plot_id !== plotId
    );
    saveLocalCollection(`plots_${userId}`, filtered);
  }
};

/* -------------------------------------------------------------
 * INVENTORY BATCHES & SEALED PRIVATE/TERMS SERVICE (Spec v3.0)
 * ------------------------------------------------------------- */

export const registerHarvestBatch = async (
  farmerId: string,
  _farmerName: string,
  cropId: CropId,
  variety: string,
  quantityQtl: number,
  floorPricePerQtl: number,
  harvestDateStr: string,
  location: UnifiedLocation,
  plotId: string | null = null,
  isDemo = false,
  options?: {
    customVariety?: string | null;
    inputUnit?: InputWeightUnit;
    initialStatus?: 'DRAFT' | 'PENDING_SIMULATION';
    demoOwnerUid?: string | null;
  }
): Promise<string> => {
  const batchId = generateId('batch', 'inventory_batches');
  const nowIso = new Date().toISOString();
  const tsOrIso = isLiveFirebaseConfigured && db && auth?.currentUser ? serverTimestamp() : nowIso;
  const ownerUid = isDemo ? (options?.demoOwnerUid ?? getEffectiveSessionUid()) : null;
  const normalizedExact = normalizeLocationForWrite(location);
  const coarseLocation = roundCoarseLocation(normalizedExact);

  const batchData: InventoryBatch = {
    batch_id: batchId,
    farmer_id: farmerId,
    plot_id: plotId,
    crop_id: cropId,
    variety,
    custom_variety: options?.customVariety ?? null,
    quantity_qtl: Number(quantityQtl),
    input_unit: options?.inputUnit ?? 'qtl',
    harvest_date: harvestDateStr,
    location: coarseLocation,
    lot_policy: 'WHOLE_LOT',
    bid_count: 0,
    status: options?.initialStatus ?? 'DRAFT',
    simulation_state: 'IDLE',
    is_demo: isDemo,
    demo_owner_uid: ownerUid,
    schema_version: '3.0',
    created_at: tsOrIso,
    updated_at: tsOrIso,
  };

  const privateTerms: BatchPrivateTerms = {
    batch_id: batchId,
    farmer_id: farmerId,
    floor_price_per_qtl: Number(floorPricePerQtl),
    exact_pickup_location: normalizedExact,
    is_demo: isDemo,
    demo_owner_uid: ownerUid,
    schema_version: '3.0',
    created_at: tsOrIso,
    updated_at: tsOrIso,
  };

  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    const wb = writeBatch(db);
    wb.set(doc(db, 'inventory_batches', batchId), batchData);
    wb.set(doc(db, 'inventory_batches', batchId, 'private', 'terms'), privateTerms);
    await wb.commit();
  } else {
    const batches = getLocalCollection<InventoryBatch>('inventory_batches');
    batches.unshift(batchData);
    saveLocalCollection('inventory_batches', batches);
    localStorage.setItem(`${STORAGE_PREFIX}batch_terms_${batchId}`, JSON.stringify(privateTerms));
    window.dispatchEvent(new CustomEvent(`kisaansaathi_update_batch_terms_${batchId}`));
  }
  return batchId;
};

export const updateBatchPrivateTerms = async (
  batchId: string,
  floorPricePerQtl: number
): Promise<void> => {
  const numericFloor = Number(floorPricePerQtl);
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    await updateDoc(doc(db, 'inventory_batches', batchId, 'private', 'terms'), {
      floor_price_per_qtl: numericFloor,
      updated_at: serverTimestamp(),
    });
    return;
  }

  try {
    const key = `${STORAGE_PREFIX}batch_terms_${batchId}`;
    const raw = localStorage.getItem(key);
    const existing: Partial<BatchPrivateTerms> = raw ? JSON.parse(raw) : {};
    const updated = {
      ...existing,
      floor_price_per_qtl: numericFloor,
      updated_at: new Date().toISOString(),
    };
    localStorage.setItem(key, JSON.stringify(updated));
    window.dispatchEvent(new CustomEvent(`kisaansaathi_update_batch_terms_${batchId}`));
  } catch (err) {
    console.warn('Could not update local batch terms:', err);
  }
};

export const getBatchPrivateTerms = async (
  batchId: string
): Promise<BatchPrivateTerms | null> => {
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    try {
      const snap = await getDoc(doc(db, 'inventory_batches', batchId, 'private', 'terms'));
      if (snap.exists()) return snap.data() as BatchPrivateTerms;
    } catch {
      return null;
    }
  }
  try {
    const raw = localStorage.getItem(`${STORAGE_PREFIX}batch_terms_${batchId}`);
    return raw ? (JSON.parse(raw) as BatchPrivateTerms) : null;
  } catch {
    return null;
  }
};

export const getBatchAdvisory = async (batchId: string): Promise<BatchAdvisory | null> => {
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    try {
      const snap = await getDoc(doc(db, 'inventory_batches', batchId, 'advisory', 'latest'));
      if (snap.exists()) return snap.data() as BatchAdvisory;
    } catch {
      return null;
    }
  }
  try {
    const raw = localStorage.getItem(`${STORAGE_PREFIX}batch_advisory_${batchId}`);
    return raw ? (JSON.parse(raw) as BatchAdvisory) : null;
  } catch {
    return null;
  }
};

export const publishBatchToMarketplace = async (batchId: string): Promise<void> => {
  const token = await getCurrentIdToken();
  if (token) {
    await publishBatchViaApi(batchId, token);
    return;
  }

  // Offline / LocalStorage demo sandbox fallback only
  const batches = getLocalCollection<InventoryBatch>('inventory_batches');
  const updated = batches.map((b) =>
    b.batch_id === batchId
      ? { ...b, status: 'LISTED_ACTIVE' as const, updated_at: new Date().toISOString() }
      : b
  );
  saveLocalCollection('inventory_batches', updated);
};

/* -------------------------------------------------------------
 * BUYER BIDS SERVICE (Sealed Bids + Bounded Revisions)
 * ------------------------------------------------------------- */

export const placeBuyerBid = async (
  batchId: string,
  farmerId: string,
  buyerId: string,
  _buyerTrust: number,
  _buyerStatus: 'PROVISIONAL' | 'VERIFIED',
  pricePerQtl: number,
  deliveryTerm: 'EX_FARM' | 'FOR_MANDI',
  deliveryLocation: UnifiedLocation | null = null,
  isDemo = false,
  demoOwnerUid?: string | null
): Promise<string> => {
  if (deliveryTerm === 'FOR_MANDI' && !deliveryLocation) {
    throw new Error('delivery_location is required for FOR_MANDI bids.');
  }
  const bidId = generateId('bid', 'buyer_bids');
  const nowIso = new Date().toISOString();
  const tsOrIso = isLiveFirebaseConfigured && db && auth?.currentUser ? serverTimestamp() : nowIso;
  const ownerUid = isDemo ? (demoOwnerUid ?? getEffectiveSessionUid()) : null;

  const bidData: BuyerBid = {
    bid_id: bidId,
    batch_id: batchId,
    farmer_id: farmerId,
    buyer_id: buyerId,
    offered_price_per_qtl: Number(pricePerQtl),
    delivery_term: deliveryTerm,
    delivery_location:
      deliveryTerm === 'EX_FARM' || !deliveryLocation
        ? null
        : normalizeLocationForWrite(deliveryLocation),
    bid_revision: 0,
    expires_at: futureExpiry(72),
    status: 'OPEN',
    is_demo: isDemo,
    demo_owner_uid: ownerUid,
    schema_version: '3.0',
    created_at: tsOrIso,
    updated_at: tsOrIso,
  };

  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    await setDoc(doc(db, 'buyer_bids', bidId), bidData);
  } else {
    const bids = getLocalCollection<BuyerBid>('buyer_bids');
    bids.unshift(bidData);
    saveLocalCollection('buyer_bids', bids);
    const batches = getLocalCollection<InventoryBatch>('inventory_batches');
    saveLocalCollection(
      'inventory_batches',
      batches.map((b) =>
        b.batch_id === batchId ? { ...b, bid_count: (b.bid_count || 0) + 1 } : b
      )
    );
  }
  return bidId;
};

export const reviseBuyerBid = async (
  bidId: string,
  newPricePerQtl: number,
  currentRevision: number,
  deliveryTerm?: 'EX_FARM' | 'FOR_MANDI',
  deliveryLocation?: UnifiedLocation | null
): Promise<void> => {
  if (currentRevision >= 3) {
    throw new Error('Maximum 3 bid revisions allowed per bid.');
  }
  if (deliveryTerm === 'FOR_MANDI' && !deliveryLocation) {
    throw new Error('delivery_location is required for FOR_MANDI bids.');
  }

  const nextRevision = currentRevision + 1;
  const patch: Record<string, any> = {
    offered_price_per_qtl: Number(newPricePerQtl),
    bid_revision: nextRevision,
    updated_at:
      isLiveFirebaseConfigured && db && auth?.currentUser
        ? serverTimestamp()
        : new Date().toISOString(),
  };
  if (deliveryTerm) {
    patch.delivery_term = deliveryTerm;
    patch.delivery_location =
      deliveryTerm === 'EX_FARM' || !deliveryLocation
        ? null
        : normalizeLocationForWrite(deliveryLocation);
  }

  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    await updateDoc(doc(db, 'buyer_bids', bidId), patch);
  } else {
    const bids = getLocalCollection<BuyerBid>('buyer_bids');
    saveLocalCollection(
      'buyer_bids',
      bids.map((b) => (b.bid_id === bidId ? { ...b, ...patch } : b))
    );
  }
};

export const withdrawBuyerBid = async (bidId: string): Promise<void> => {
  const updatedAt =
    isLiveFirebaseConfigured && db && auth?.currentUser
      ? serverTimestamp()
      : new Date().toISOString();
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    await updateDoc(doc(db, 'buyer_bids', bidId), {
      status: 'WITHDRAWN',
      updated_at: updatedAt,
    });
  } else {
    const bids = getLocalCollection<BuyerBid>('buyer_bids');
    saveLocalCollection(
      'buyer_bids',
      bids.map((b) =>
        b.bid_id === bidId ? { ...b, status: 'WITHDRAWN' as const, updated_at: updatedAt } : b
      )
    );
  }
};

/* -------------------------------------------------------------
 * TRANSPORTER ROUTES SERVICE (Backhaul-Adjusted Trip 1 Price)
 * ------------------------------------------------------------- */

export const declareTransporterRoute = async (
  transporterId: string,
  _transporterName: string,
  _transporterTrust: number,
  vehicleType: string,
  capacityQtl: number,
  originLocation: UnifiedLocation,
  destinationLocation: UnifiedLocation,
  declaredDistanceKm: number,
  isBackhaul: boolean,
  tariffPerKm: number,
  surcharges: RouteSurcharges = { cleaning_charge: 300, labour_charge: 600, maintenance_charge: 400 },
  isDemo = false,
  options?: {
    availableFrom?: string;
    availableUntil?: string;
    demoOwnerUid?: string | null;
  }
): Promise<string> => {
  const routeId = generateId('route', 'transporter_routes');
  const nowIso = new Date().toISOString();
  const tsOrIso = isLiveFirebaseConfigured && db && auth?.currentUser ? serverTimestamp() : nowIso;
  const ownerUid = isDemo ? (options?.demoOwnerUid ?? getEffectiveSessionUid()) : null;

  const availableFromDt = options?.availableFrom ? new Date(options.availableFrom) : new Date();
  const availableUntilDt = options?.availableUntil
    ? new Date(options.availableUntil)
    : new Date(Date.now() + 7 * 24 * 3600 * 1000);
  const toStoreDate = (dt: Date) =>
    isLiveFirebaseConfigured && db && auth?.currentUser ? Timestamp.fromDate(dt) : dt.toISOString();

  const estimatedTrip1Price = computeEstimatedTrip1Price(
    declaredDistanceKm,
    tariffPerKm,
    isBackhaul,
    surcharges
  );

  const untilStored = toStoreDate(availableUntilDt);

  const routeData: TransporterRoute = {
    route_id: routeId,
    transporter_id: transporterId,
    vehicle_type: vehicleType,
    capacity_qtl: Number(capacityQtl),
    origin_location: normalizeLocationForWrite(originLocation),
    destination_location: normalizeLocationForWrite(destinationLocation),
    declared_distance_km: Number(declaredDistanceKm),
    tariff_per_km: Number(tariffPerKm),
    is_backhaul: isBackhaul,
    surcharges,
    estimated_trip1_price: estimatedTrip1Price,
    available_from: toStoreDate(availableFromDt),
    available_until: untilStored,
    status: 'AVAILABLE',
    claimed_batch_id: null,
    is_demo: isDemo,
    demo_owner_uid: ownerUid,
    schema_version: '3.0',
    created_at: tsOrIso,
    updated_at: tsOrIso,
  };

  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    await setDoc(doc(db, 'transporter_routes', routeId), {
      ...routeData,
      expires_at: untilStored,
    });
  } else {
    const routes = getLocalCollection<TransporterRoute>('transporter_routes');
    routes.unshift(routeData);
    saveLocalCollection('transporter_routes', routes);
  }
  return routeId;
};

/* -------------------------------------------------------------
 * SERVER-AUTHORITATIVE BOOKING, ISOLATED PIN, PAYMENT, CANCEL & REVIEW
 * ------------------------------------------------------------- */

interface LocalDealVerifier {
  farmgate_otp: string;
  scale_otp: string | null;
  farmgate_attempts: number;
  scale_attempts: number;
  locked_out: boolean;
}

export const getDealSecret = async (
  dealId: string,
  roleDoc: 'farmer' | 'buyer'
): Promise<DealSecret | null> => {
  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    try {
      const snap = await getDoc(doc(db, 'deals_and_reviews', dealId, 'secrets', roleDoc));
      if (snap.exists()) return snap.data() as DealSecret;
    } catch {
      return null;
    }
  }
  try {
    const raw = localStorage.getItem(`${STORAGE_PREFIX}deal_secret_${dealId}_${roleDoc}`);
    return raw ? (JSON.parse(raw) as DealSecret) : null;
  } catch {
    return null;
  }
};

export const acceptDeal = async (
  batch: InventoryBatch,
  chosenBid: BuyerBid,
  chosenRoute: TransporterRoute | null
): Promise<string> => {
  const token = await getCurrentIdToken();
  if (token) {
    const res = await bookDealViaApi(
      batch.batch_id,
      chosenBid.bid_id,
      chosenBid.delivery_term === 'FOR_MANDI' ? chosenRoute?.route_id ?? null : null,
      token,
      chosenBid.bid_revision ?? 0
    );
    return res.deal_id;
  }

  // Offline / LocalStorage demo sandbox fallback (matching FastAPI v3.0 contract)
  const dealId = generateId('deal');
  const farmgateOtp = generateVerificationPin();
  const scaleOtp = chosenBid.delivery_term === 'FOR_MANDI' ? generateVerificationPin() : null;
  const sigma = 1.5;

  const localUsers = getLocalCollection<UserProfile>('users');
  const buyerProfile = localUsers.find((u) => u.uid === chosenBid.buyer_id);
  const transProfile = chosenRoute
    ? localUsers.find((u) => u.uid === chosenRoute.transporter_id)
    : undefined;

  const breakdown = computeNetRealization({
    quantityQtl: batch.quantity_qtl,
    pricePerQtl: chosenBid.offered_price_per_qtl,
    distanceKm:
      chosenBid.delivery_term === 'FOR_MANDI' ? chosenRoute?.declared_distance_km || 50 : 0,
    tariffPerKm: chosenRoute?.tariff_per_km || 0,
    isBackhaul: Boolean(chosenRoute?.is_backhaul),
    deliveryTerm: chosenBid.delivery_term,
    shrinkageRatePct: sigma,
    buyerTrustScore: buyerProfile?.trust_score ?? 3.5,
    transporterTrustScore: transProfile?.trust_score ?? 5.0,
    capacityQtl: chosenRoute?.capacity_qtl || batch.quantity_qtl,
    surcharges: chosenRoute?.surcharges || null,
    buyerStatus: buyerProfile?.user_status ?? 'VERIFIED',
  });

  const nowIso = new Date().toISOString();
  const pickupDeadline = new Date(Date.now() + 72 * 3600 * 1000).toISOString();
  const terms = await getBatchPrivateTerms(batch.batch_id);

  const verificationStatus: DealVerificationStatus = {
    farmgate_verified: false,
    scale_verified: false,
    farmgate_verified_at: null,
    scale_verified_at: null,
  };

  const dealData: DealAndReview = {
    deal_id: dealId,
    batch_id: batch.batch_id,
    bid_id: chosenBid.bid_id,
    bid_revision_locked: chosenBid.bid_revision ?? 0,
    route_id: chosenBid.delivery_term === 'FOR_MANDI' ? chosenRoute?.route_id || null : null,
    crop_id: batch.crop_id,
    quantity_qtl: batch.quantity_qtl,
    farmer_id: batch.farmer_id,
    buyer_id: chosenBid.buyer_id,
    transporter_id:
      chosenBid.delivery_term === 'FOR_MANDI' ? chosenRoute?.transporter_id || null : null,
    delivery_term: chosenBid.delivery_term,
    exact_pickup_location: terms?.exact_pickup_location ?? batch.location,
    trips_required: breakdown.trips_required,
    agreed_price_per_qtl: chosenBid.offered_price_per_qtl,
    agreed_net_realization_estimate: breakdown.net_realization,
    pickup_deadline: pickupDeadline,
    status: 'MATCHED',
    verification_status: verificationStatus,
    payment_status: 'PENDING',
    ratings: {
      farmer_to_buyer: null,
      buyer_to_farmer: null,
      farmer_to_transporter: null,
      buyer_to_transporter: null,
    },
    is_demo: Boolean(batch.is_demo),
    demo_owner_uid: batch.demo_owner_uid ?? getEffectiveSessionUid(),
    schema_version: '3.0',
    created_at: nowIso,
    updated_at: nowIso,
  };

  localStorage.setItem(
    `${STORAGE_PREFIX}deal_secret_${dealId}_farmer`,
    JSON.stringify({ farmgate_otp: farmgateOtp, created_at: nowIso })
  );
  if (scaleOtp) {
    localStorage.setItem(
      `${STORAGE_PREFIX}deal_secret_${dealId}_buyer`,
      JSON.stringify({ scale_otp: scaleOtp, created_at: nowIso })
    );
  }
  const verifierState: LocalDealVerifier = {
    farmgate_otp: farmgateOtp,
    scale_otp: scaleOtp,
    farmgate_attempts: 0,
    scale_attempts: 0,
    locked_out: false,
  };
  localStorage.setItem(
    `${STORAGE_PREFIX}deal_secret_${dealId}_verifier`,
    JSON.stringify(verifierState)
  );

  const deals = getLocalCollection<DealAndReview>('deals_and_reviews');
  deals.unshift(dealData);
  saveLocalCollection('deals_and_reviews', deals);

  saveLocalCollection(
    'inventory_batches',
    getLocalCollection<InventoryBatch>('inventory_batches').map((b) =>
      b.batch_id === batch.batch_id ? { ...b, status: 'MATCHED_IN_TRANSIT' as const } : b
    )
  );
  saveLocalCollection(
    'buyer_bids',
    getLocalCollection<BuyerBid>('buyer_bids').map((bid) => {
      if (bid.bid_id === chosenBid.bid_id) return { ...bid, status: 'ACCEPTED' as const };
      if (bid.batch_id === batch.batch_id && bid.status === 'OPEN') {
        return { ...bid, status: 'NOT_SELECTED' as const };
      }
      return bid;
    })
  );
  if (chosenRoute && chosenBid.delivery_term === 'FOR_MANDI') {
    saveLocalCollection(
      'transporter_routes',
      getLocalCollection<TransporterRoute>('transporter_routes').map((r) =>
        r.route_id === chosenRoute.route_id
          ? { ...r, status: 'CLAIMED' as const, claimed_batch_id: batch.batch_id }
          : r
      )
    );
  }

  return dealId;
};

export const verifyDealPin = async (
  dealId: string,
  stage: 'farmgate' | 'scale',
  enteredPin: string
): Promise<{ ok: boolean; error?: string }> => {
  const token = await getCurrentIdToken();
  if (token) {
    try {
      await verifyDealPinViaApi(dealId, stage, enteredPin.trim(), token);
      return { ok: true };
    } catch (err: any) {
      return { ok: false, error: err?.detail || 'PIN verification failed.' };
    }
  }

  // LocalStorage demo fallback matching v3.0 secrets/verifier & state machine
  const deals = getLocalCollection<DealAndReview>('deals_and_reviews');
  const deal = deals.find((d) => d.deal_id === dealId);
  if (!deal) return { ok: false, error: 'Deal not found.' };

  const verifierKey = `${STORAGE_PREFIX}deal_secret_${dealId}_verifier`;
  let verifier: LocalDealVerifier;
  try {
    const rawVer = localStorage.getItem(verifierKey);
    verifier = rawVer
      ? (JSON.parse(rawVer) as LocalDealVerifier)
      : {
          farmgate_otp: (await getDealSecret(dealId, 'farmer'))?.farmgate_otp || '',
          scale_otp: (await getDealSecret(dealId, 'buyer'))?.scale_otp || null,
          farmgate_attempts: 0,
          scale_attempts: 0,
          locked_out: false,
        };
  } catch {
    verifier = {
      farmgate_otp: '',
      scale_otp: null,
      farmgate_attempts: 0,
      scale_attempts: 0,
      locked_out: false,
    };
  }

  if (verifier.locked_out || deal.status === 'DISPUTED') {
    return { ok: false, error: 'PIN verification locked due to too many failed attempts.' };
  }

  const ver: DealVerificationStatus = deal.verification_status ?? {
    farmgate_verified: false,
    scale_verified: false,
    farmgate_verified_at: null,
    scale_verified_at: null,
  };
  deal.verification_status = ver;

  const trimmed = enteredPin.trim();
  const nowIso = new Date().toISOString();

  const recordFailure = (label: 'farmgate' | 'scale') => {
    const next =
      label === 'farmgate'
        ? ++verifier.farmgate_attempts
        : ++verifier.scale_attempts;
    if (next >= 5) {
      verifier.locked_out = true;
      deal.status = 'DISPUTED';
      saveLocalCollection('deals_and_reviews', deals);
    }
    localStorage.setItem(verifierKey, JSON.stringify(verifier));
    return next >= 5
      ? 'PIN locked after 5 failed attempts. Deal marked DISPUTED.'
      : `Invalid ${label === 'farmgate' ? 'Farmgate' : 'Scale'} PIN (${next}/5).`;
  };

  if (deal.delivery_term === 'EX_FARM') {
    if (stage !== 'farmgate') return { ok: false, error: 'EX_FARM completes at farmgate.' };
    if (!verifier.farmgate_otp || verifier.farmgate_otp !== trimmed) {
      return { ok: false, error: recordFailure('farmgate') };
    }

    ver.farmgate_verified = true;
    ver.scale_verified = true;
    ver.farmgate_verified_at = nowIso;
    ver.scale_verified_at = nowIso;
    deal.status = 'FULFILLED';
    saveLocalCollection('deals_and_reviews', deals);
    saveLocalCollection(
      'inventory_batches',
      getLocalCollection<InventoryBatch>('inventory_batches').map((b) =>
        b.batch_id === deal.batch_id ? { ...b, status: 'FULFILLED' as const } : b
      )
    );
    return { ok: true };
  }

  if (stage === 'farmgate') {
    if (!verifier.farmgate_otp || verifier.farmgate_otp !== trimmed) {
      return { ok: false, error: recordFailure('farmgate') };
    }

    ver.farmgate_verified = true;
    ver.farmgate_verified_at = nowIso;
    deal.status = 'PICKUP_VERIFIED';
    saveLocalCollection('deals_and_reviews', deals);
    return { ok: true };
  }

  if (!ver.farmgate_verified) {
    return { ok: false, error: 'Verify Farmgate PIN before Scale PIN.' };
  }
  if (!verifier.scale_otp || verifier.scale_otp !== trimmed) {
    return { ok: false, error: recordFailure('scale') };
  }

  ver.scale_verified = true;
  ver.scale_verified_at = nowIso;
  deal.status = 'FULFILLED';
  saveLocalCollection('deals_and_reviews', deals);
  saveLocalCollection(
    'inventory_batches',
    getLocalCollection<InventoryBatch>('inventory_batches').map((b) =>
      b.batch_id === deal.batch_id ? { ...b, status: 'FULFILLED' as const } : b
    )
  );
  return { ok: true };
};

export const confirmDealPayment = async (
  dealId: string,
  status: 'FARMER_CONFIRMED_RECEIVED' | 'DISPUTED'
): Promise<void> => {
  const token = await getCurrentIdToken();
  if (token) {
    await confirmDealPaymentViaApi(dealId, status, token);
    return;
  }

  const deals = getLocalCollection<DealAndReview>('deals_and_reviews');
  const next = deals.map((d) => {
    if (d.deal_id !== dealId) return d;
    return {
      ...d,
      payment_status: status,
      status: status === 'DISPUTED' ? ('DISPUTED' as const) : d.status,
      updated_at: new Date().toISOString(),
    };
  });
  saveLocalCollection('deals_and_reviews', next);
};

export const cancelDeal = async (dealId: string, reason: string): Promise<void> => {
  const token = await getCurrentIdToken();
  if (token) {
    await cancelDealViaApi(dealId, reason, token);
    return;
  }

  const deals = getLocalCollection<DealAndReview>('deals_and_reviews');
  const target = deals.find((d) => d.deal_id === dealId);
  if (!target) return;
  saveLocalCollection(
    'deals_and_reviews',
    deals.map((d) =>
      d.deal_id === dealId
        ? { ...d, status: 'CANCELLED' as const, updated_at: new Date().toISOString() }
        : d
    )
  );
  saveLocalCollection(
    'inventory_batches',
    getLocalCollection<InventoryBatch>('inventory_batches').map((b) =>
      b.batch_id === target.batch_id ? { ...b, status: 'LISTED_ACTIVE' as const } : b
    )
  );
};

export const submitDealReview = async (
  dealId: string,
  targetRole: 'buyer' | 'farmer' | 'transporter',
  rating: number,
  targetUserId: string,
  reviewerRole?: UserRole
): Promise<void> => {
  const token = await getCurrentIdToken();
  if (token) {
    const apiReviewerRole =
      reviewerRole === 'wholesaler'
        ? 'buyer'
        : reviewerRole === 'farmer'
        ? 'farmer'
        : undefined;
    await submitDealReviewViaApi(dealId, targetRole, rating, token, apiReviewerRole);
    return;
  }

  const slot =
    targetRole === 'buyer'
      ? 'farmer_to_buyer'
      : targetRole === 'transporter'
      ? reviewerRole === 'wholesaler'
        ? 'buyer_to_transporter'
        : 'farmer_to_transporter'
      : 'buyer_to_farmer';

  const deals = getLocalCollection<DealAndReview>('deals_and_reviews');
  const deal = deals.find((d) => d.deal_id === dealId);
  if (deal) {
    if (deal.status !== 'FULFILLED') {
      throw new Error('Deal must be FULFILLED before submitting a review.');
    }
    if (targetRole === 'transporter' && deal.delivery_term === 'EX_FARM') {
      throw new Error('Transporter ratings are only applicable on FOR_MANDI deals.');
    }
    if (deal.ratings[slot] !== null && deal.ratings[slot] !== undefined) {
      throw new Error('This party has already been rated for this deal.');
    }
    deal.ratings[slot] = rating;
    saveLocalCollection('deals_and_reviews', deals);
  }

  const users = getLocalCollection<UserProfile>('users');
  const u = users.find((x) => x.uid === targetUserId);
  if (u) {
    const ratingSum = (u.rating_sum || 0) + rating;
    const ratingCount = (u.rating_count || 0) + 1;
    const dealsCount = (u.completed_deals_count || 0) + 1;
    u.rating_sum = ratingSum;
    u.rating_count = ratingCount;
    u.completed_deals_count = dealsCount;
    u.trust_score = computeBayesianTrustScore(ratingSum, ratingCount);
    if (dealsCount >= 3) {
      u.user_status = 'VERIFIED';
    }
    saveLocalCollection('users', users);
  }
};
