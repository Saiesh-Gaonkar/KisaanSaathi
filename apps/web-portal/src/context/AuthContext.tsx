import React, { createContext, useContext, useState, useEffect, useRef } from 'react';
import { onAuthStateChanged } from 'firebase/auth';
import {
  auth,
  isLiveFirebaseConfigured,
  getEffectiveSessionUid,
  getUserProfile,
  signInWithGoogle,
  signInDemoAnonymously,
  signUpWithEmail,
  signInWithEmail,
  switchDemoUser,
  logOut as fbLogOut,
} from '../services/firebase';
import type { UserProfile, UserRole } from '../types';

interface AuthContextType {
  user: any | null;
  profile: UserProfile | null;
  sessionUid: string | null;
  loading: boolean;
  signUp: (email: string, password: string, name?: string) => Promise<any>;
  loginWithEmail: (email: string, password: string) => Promise<any>;
  loginWithGoogle: () => Promise<void>;
  enterDemoMode: (role?: UserRole) => Promise<void>;
  switchPersona: (role: UserRole) => void;
  logout: () => Promise<void>;
  reloadProfile: () => Promise<void>;
  isDemoMode: boolean;
  isDemoActive: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<any | null>(null);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [sessionUid, setSessionUid] = useState<string | null>(() => {
    return localStorage.getItem('kisaansaathi_demo_session_uid') || null;
  });
  const [loading, setLoading] = useState(true);
  const [isDemoActive, setIsDemoActive] = useState<boolean>(() => {
    return localStorage.getItem('kisaansaathi_is_demo') === 'true';
  });
  const restoredAnonRef = useRef(false);
  const isDemoMode = !isLiveFirebaseConfigured || isDemoActive;

  const reloadProfile = async () => {
    if (user?.uid) {
      const p = await getUserProfile(user.uid);
      if (p) {
        setProfile(p);
        if (isDemoActive) {
          localStorage.setItem('kisaansaathi_demo_profile', JSON.stringify(p));
        }
      }
    }
  };

  useEffect(() => {
    const syncStoredDemoPersona = async (fbSessionUid?: string) => {
      const resolvedSessionUid = fbSessionUid || getEffectiveSessionUid();
      const rawProfile = localStorage.getItem('kisaansaathi_demo_profile');
      if (rawProfile) {
        try {
          const parsed = JSON.parse(rawProfile) as UserProfile;
          const matchesSession =
            parsed.demo_owner_uid === resolvedSessionUid ||
            parsed.uid.startsWith(`demo_${resolvedSessionUid}_`);
          if (matchesSession) {
            setSessionUid(resolvedSessionUid);
            setUser({
              uid: parsed.uid,
              displayName: parsed.name,
              isAnonymous: true,
            });
            setProfile(parsed);
            setIsDemoActive(true);
            return;
          }
          const migrated = switchDemoUser(parsed.role || 'farmer', resolvedSessionUid);
          setSessionUid(resolvedSessionUid);
          setUser({
            uid: migrated.uid,
            displayName: migrated.name,
            isAnonymous: true,
          });
          setProfile(migrated);
          setIsDemoActive(true);
          return;
        } catch {
          // Fall through to default farmer persona
        }
      }

      const defaultProfile = switchDemoUser('farmer', resolvedSessionUid);
      setSessionUid(resolvedSessionUid);
      setUser({
        uid: defaultProfile.uid,
        displayName: defaultProfile.name,
        isAnonymous: true,
      });
      setProfile(defaultProfile);
      setIsDemoActive(true);
    };

    if (isLiveFirebaseConfigured && auth) {
      const unsubscribe = onAuthStateChanged(auth, async (fbUser) => {
        if (fbUser && !fbUser.isAnonymous) {
          setIsDemoActive(false);
          setSessionUid(fbUser.uid);
          localStorage.removeItem('kisaansaathi_is_demo');
          localStorage.removeItem('kisaansaathi_demo_session_uid');
          setUser(fbUser);
          const p = await getUserProfile(fbUser.uid);
          setProfile(p);
        } else if (fbUser && fbUser.isAnonymous) {
          await syncStoredDemoPersona(fbUser.uid);
        } else if (localStorage.getItem('kisaansaathi_is_demo') === 'true') {
          if (!restoredAnonRef.current) {
            restoredAnonRef.current = true;
            const anonUser = await signInDemoAnonymously();
            await syncStoredDemoPersona(anonUser?.uid);
          } else {
            await syncStoredDemoPersona();
          }
        } else {
          setUser(null);
          setProfile(null);
          setSessionUid(null);
          setIsDemoActive(false);
        }
        setLoading(false);
      });

      const syncDemoAuth = async () => {
        if (localStorage.getItem('kisaansaathi_is_demo') === 'true') {
          await syncStoredDemoPersona(auth?.currentUser?.uid);
        }
      };

      window.addEventListener('kisaansaathi_auth_change', syncDemoAuth);
      return () => {
        unsubscribe();
        window.removeEventListener('kisaansaathi_auth_change', syncDemoAuth);
      };
    } else {
      const initLocal = async () => {
        try {
          await syncStoredDemoPersona('local_demo');
        } finally {
          setLoading(false);
        }
      };
      initLocal();
      const onSync = () => syncStoredDemoPersona('local_demo');
      window.addEventListener('kisaansaathi_auth_change', onSync);
      return () => window.removeEventListener('kisaansaathi_auth_change', onSync);
    }
  }, []);

  const signUp = async (email: string, password: string, name?: string) => {
    setLoading(true);
    try {
      const loggedUser = await signUpWithEmail(email, password, name);
      setUser(loggedUser);
      setSessionUid(loggedUser?.uid || null);
      setIsDemoActive(false);
      localStorage.removeItem('kisaansaathi_is_demo');
      localStorage.removeItem('kisaansaathi_demo_session_uid');
      if (loggedUser?.uid) {
        const p = await getUserProfile(loggedUser.uid);
        setProfile(p);
      }
      return loggedUser;
    } finally {
      setLoading(false);
    }
  };

  const loginWithEmail = async (email: string, password: string) => {
    setLoading(true);
    try {
      const loggedUser = await signInWithEmail(email, password);
      setUser(loggedUser);
      setSessionUid(loggedUser?.uid || null);
      setIsDemoActive(false);
      localStorage.removeItem('kisaansaathi_is_demo');
      localStorage.removeItem('kisaansaathi_demo_session_uid');
      if (loggedUser?.uid) {
        const p = await getUserProfile(loggedUser.uid);
        setProfile(p);
      }
      return loggedUser;
    } finally {
      setLoading(false);
    }
  };

  const loginWithGoogle = async () => {
    setLoading(true);
    try {
      const loggedUser = await signInWithGoogle();
      setUser(loggedUser);
      setSessionUid(loggedUser?.uid || null);
      setIsDemoActive(false);
      localStorage.removeItem('kisaansaathi_is_demo');
      localStorage.removeItem('kisaansaathi_demo_session_uid');
      if (loggedUser?.uid) {
        const p = await getUserProfile(loggedUser.uid);
        setProfile(p);
      }
    } finally {
      setLoading(false);
    }
  };

  const enterDemoMode = async (role: UserRole = 'farmer') => {
    // Authenticate silently FIRST so Firebase Anonymous UID owns demo_* docs in v3.0 rules
    const fbUser = await signInDemoAnonymously();
    const activeSessionUid = fbUser?.uid || auth?.currentUser?.uid || 'local_demo';
    const p = switchDemoUser(role, activeSessionUid);
    setSessionUid(activeSessionUid);
    setUser({
      uid: p.uid,
      displayName: p.name,
      isAnonymous: true,
    });
    setProfile(p);
    localStorage.setItem('kisaansaathi_is_demo', 'true');
    setIsDemoActive(true);
  };

  const switchPersona = (role: UserRole) => {
    const activeSessionUid =
      sessionUid || auth?.currentUser?.uid || getEffectiveSessionUid();
    const p = switchDemoUser(role, activeSessionUid);
    setSessionUid(activeSessionUid);
    setUser({
      uid: p.uid,
      displayName: p.name,
      isAnonymous: true,
    });
    setProfile(p);
    localStorage.setItem('kisaansaathi_is_demo', 'true');
    setIsDemoActive(true);
  };

  const logout = async () => {
    await fbLogOut();
    localStorage.removeItem('kisaansaathi_is_demo');
    localStorage.removeItem('kisaansaathi_demo_session_uid');
    setIsDemoActive(false);
    setSessionUid(null);
    setUser(null);
    setProfile(null);
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        profile,
        sessionUid,
        loading,
        signUp,
        loginWithEmail,
        loginWithGoogle,
        enterDemoMode,
        switchPersona,
        logout,
        reloadProfile,
        isDemoMode,
        isDemoActive,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
