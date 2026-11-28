import { useState, useEffect, useMemo } from 'react';
import {
  collection,
  doc,
  getDoc,
  onSnapshot,
  query,
  orderBy,
  where,
} from 'firebase/firestore';
import { useAuth } from '../context/AuthContext';
import {
  auth,
  db,
  getEffectiveSessionUid,
  isLiveFirebaseConfigured,
  toDateMs,
} from '../services/firebase';
import type {
  InventoryBatch,
  BatchPrivateTerms,
  BatchAdvisory,
  BuyerBid,
  TransporterRoute,
  DealAndReview,
  DealSecret,
  FarmPlot,
  PrivateUserProfile,
  UserProfile,
  UserNotification,
  UserRole,
} from '../types';

const STORAGE_PREFIX = 'kisaansaathi_local_';

const getLocal = <T>(key: string): T[] => {
  try {
    const raw = localStorage.getItem(STORAGE_PREFIX + key);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
};

const sortByCreatedDesc = <T extends { created_at?: any }>(items: T[]): T[] => {
  return [...items].sort((a, b) => toDateMs(b.created_at) - toDateMs(a.created_at));
};

export const useBatches = () => {
  const { user, profile, sessionUid, isDemoActive } = useAuth();
  const activeProfileUid = profile?.uid ?? user?.uid ?? auth?.currentUser?.uid ?? null;
  const isDemoSession = Boolean(isDemoActive || profile?.is_demo || user?.isAnonymous);
  const demoOwnerUid = sessionUid || auth?.currentUser?.uid || getEffectiveSessionUid();
  const [batches, setBatches] = useState<InventoryBatch[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const loadLocal = () => {
      setBatches(sortByCreatedDesc(getLocal<InventoryBatch>('inventory_batches')));
      setLoading(false);
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      if (isDemoSession) {
        const q = query(
          collection(db, 'inventory_batches'),
          where('is_demo', '==', true),
          where('demo_owner_uid', '==', demoOwnerUid),
          orderBy('created_at', 'desc')
        );
        const unsubscribe = onSnapshot(
          q,
          (snapshot) => {
            setBatches(
              snapshot.docs.map((d) => {
                const raw = d.data() as InventoryBatch;
                return { ...raw, batch_id: raw.batch_id || d.id };
              })
            );
            setLoading(false);
          },
          () => loadLocal()
        );
        window.addEventListener('kisaansaathi_update_inventory_batches', loadLocal);
        return () => {
          unsubscribe();
          window.removeEventListener('kisaansaathi_update_inventory_batches', loadLocal);
        };
      }

      // Real authenticated user: merge public LISTED_ACTIVE batches + caller's own batches (incl. DRAFT)
      const byId = new Map<string, InventoryBatch>();
      const flush = () => {
        setBatches(sortByCreatedDesc(Array.from(byId.values())));
        setLoading(false);
      };

      const qListed = query(
        collection(db, 'inventory_batches'),
        where('is_demo', '==', false),
        where('status', '==', 'LISTED_ACTIVE')
      );
      const unsubListed = onSnapshot(
        qListed,
        (snap) => {
          for (const [id, b] of byId.entries()) {
            if (b.status === 'LISTED_ACTIVE' && b.farmer_id !== activeProfileUid) {
              byId.delete(id);
            }
          }
          snap.docs.forEach((d) => {
            const raw = d.data() as InventoryBatch;
            const id = raw.batch_id || d.id;
            byId.set(id, { ...raw, batch_id: id });
          });
          flush();
        },
        () => loadLocal()
      );

      let unsubMine: (() => void) | null = null;
      if (activeProfileUid) {
        const qMine = query(
          collection(db, 'inventory_batches'),
          where('farmer_id', '==', activeProfileUid)
        );
        unsubMine = onSnapshot(
          qMine,
          (snap) => {
            snap.docs.forEach((d) => {
              const raw = d.data() as InventoryBatch;
              const id = raw.batch_id || d.id;
              byId.set(id, { ...raw, batch_id: id });
            });
            flush();
          },
          () => flush()
        );
      }

      window.addEventListener('kisaansaathi_update_inventory_batches', loadLocal);
      return () => {
        unsubListed();
        if (unsubMine) unsubMine();
        window.removeEventListener('kisaansaathi_update_inventory_batches', loadLocal);
      };
    }

    loadLocal();
    window.addEventListener('kisaansaathi_update_inventory_batches', loadLocal);
    return () => window.removeEventListener('kisaansaathi_update_inventory_batches', loadLocal);
  }, [activeProfileUid, isDemoSession, demoOwnerUid]);

  return { batches, loading };
};

export const useBatchPrivateTerms = (batchId?: string) => {
  const { user, profile } = useAuth();
  const authUid = profile?.uid ?? user?.uid ?? auth?.currentUser?.uid ?? null;
  const [terms, setTerms] = useState<BatchPrivateTerms | null>(null);

  useEffect(() => {
    if (!batchId) {
      setTerms(null);
      return;
    }

    const loadLocal = () => {
      try {
        const raw = localStorage.getItem(`${STORAGE_PREFIX}batch_terms_${batchId}`);
        setTerms(raw ? (JSON.parse(raw) as BatchPrivateTerms) : null);
      } catch {
        setTerms(null);
      }
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      const unsub = onSnapshot(
        doc(db, 'inventory_batches', batchId, 'private', 'terms'),
        (snap) => {
          if (snap.exists()) {
            setTerms(snap.data() as BatchPrivateTerms);
          } else {
            loadLocal();
          }
        },
        () => {
          // Expected PERMISSION_DENIED for wholesalers viewing another farmer's batch
          setTerms(null);
        }
      );
      window.addEventListener(`kisaansaathi_update_batch_terms_${batchId}`, loadLocal);
      return () => {
        unsub();
        window.removeEventListener(`kisaansaathi_update_batch_terms_${batchId}`, loadLocal);
      };
    }

    loadLocal();
    window.addEventListener(`kisaansaathi_update_batch_terms_${batchId}`, loadLocal);
    return () =>
      window.removeEventListener(`kisaansaathi_update_batch_terms_${batchId}`, loadLocal);
  }, [batchId, authUid]);

  return terms;
};

export const useBatchAdvisory = (batchId?: string) => {
  const { user, profile } = useAuth();
  const authUid = profile?.uid ?? user?.uid ?? auth?.currentUser?.uid ?? null;
  const [advisory, setAdvisory] = useState<BatchAdvisory | null>(null);

  useEffect(() => {
    if (!batchId) {
      setAdvisory(null);
      return;
    }

    const loadLocal = () => {
      try {
        const raw = localStorage.getItem(`${STORAGE_PREFIX}batch_advisory_${batchId}`);
        setAdvisory(raw ? (JSON.parse(raw) as BatchAdvisory) : null);
      } catch {
        setAdvisory(null);
      }
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      const unsub = onSnapshot(
        doc(db, 'inventory_batches', batchId, 'advisory', 'latest'),
        (snap) => {
          if (snap.exists()) {
            setAdvisory(snap.data() as BatchAdvisory);
          } else {
            loadLocal();
          }
        },
        () => setAdvisory(null)
      );
      window.addEventListener(`kisaansaathi_update_batch_advisory_${batchId}`, loadLocal);
      return () => {
        unsub();
        window.removeEventListener(`kisaansaathi_update_batch_advisory_${batchId}`, loadLocal);
      };
    }

    loadLocal();
    window.addEventListener(`kisaansaathi_update_batch_advisory_${batchId}`, loadLocal);
    return () =>
      window.removeEventListener(`kisaansaathi_update_batch_advisory_${batchId}`, loadLocal);
  }, [batchId, authUid]);

  return advisory;
};

export const useBids = (batchId?: string, mode: 'farmer' | 'buyer' | 'all' = 'farmer') => {
  const { user, profile, sessionUid, isDemoActive } = useAuth();
  const activeProfileUid = profile?.uid ?? user?.uid ?? auth?.currentUser?.uid ?? null;
  const isDemoSession = Boolean(isDemoActive || profile?.is_demo || user?.isAnonymous);
  const demoOwnerUid = sessionUid || auth?.currentUser?.uid || getEffectiveSessionUid();
  const [bids, setBids] = useState<BuyerBid[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const filterBids = (all: BuyerBid[]) => {
      let result = all;
      if (batchId) {
        result = result.filter((b) => b.batch_id === batchId);
      }
      if (mode === 'buyer' && activeProfileUid) {
        result = result.filter((b) => b.buyer_id === activeProfileUid);
      } else if (mode === 'farmer' && activeProfileUid) {
        result = result.filter((b) => !b.farmer_id || b.farmer_id === activeProfileUid);
      }
      return sortByCreatedDesc(result);
    };

    const loadLocal = () => {
      setBids(filterBids(getLocal<BuyerBid>('buyer_bids')));
      setLoading(false);
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      if (isDemoSession) {
        const q = query(
          collection(db, 'buyer_bids'),
          where('is_demo', '==', true),
          where('demo_owner_uid', '==', demoOwnerUid),
          orderBy('created_at', 'desc')
        );
        const unsubscribe = onSnapshot(
          q,
          (snapshot) => {
            const list = snapshot.docs.map((d) => {
              const raw = d.data() as BuyerBid;
              return { ...raw, bid_id: raw.bid_id || d.id };
            });
            setBids(filterBids(list));
            setLoading(false);
          },
          () => loadLocal()
        );
        window.addEventListener('kisaansaathi_update_buyer_bids', loadLocal);
        return () => {
          unsubscribe();
          window.removeEventListener('kisaansaathi_update_buyer_bids', loadLocal);
        };
      }

      if (!activeProfileUid) {
        setBids([]);
        setLoading(false);
        return;
      }

      // Sealed-bid Firestore query strictly matching security rules (never reads rival bids)
      const q =
        mode === 'buyer'
          ? query(collection(db, 'buyer_bids'), where('buyer_id', '==', activeProfileUid))
          : batchId
          ? query(
              collection(db, 'buyer_bids'),
              where('farmer_id', '==', activeProfileUid),
              where('batch_id', '==', batchId)
            )
          : query(collection(db, 'buyer_bids'), where('farmer_id', '==', activeProfileUid));

      const unsubscribe = onSnapshot(
        q,
        (snapshot) => {
          const list = snapshot.docs.map((d) => {
            const raw = d.data() as BuyerBid;
            return { ...raw, bid_id: raw.bid_id || d.id };
          });
          setBids(filterBids(list));
          setLoading(false);
        },
        () => loadLocal()
      );
      window.addEventListener('kisaansaathi_update_buyer_bids', loadLocal);
      return () => {
        unsubscribe();
        window.removeEventListener('kisaansaathi_update_buyer_bids', loadLocal);
      };
    }

    loadLocal();
    window.addEventListener('kisaansaathi_update_buyer_bids', loadLocal);
    return () => window.removeEventListener('kisaansaathi_update_buyer_bids', loadLocal);
  }, [batchId, mode, activeProfileUid, isDemoSession, demoOwnerUid]);

  return { bids, loading };
};

export const useRoutes = () => {
  const { user, profile, sessionUid, isDemoActive } = useAuth();
  const activeProfileUid = profile?.uid ?? user?.uid ?? auth?.currentUser?.uid ?? null;
  const isDemoSession = Boolean(isDemoActive || profile?.is_demo || user?.isAnonymous);
  const demoOwnerUid = sessionUid || auth?.currentUser?.uid || getEffectiveSessionUid();
  const [routes, setRoutes] = useState<TransporterRoute[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const loadLocal = () => {
      setRoutes(sortByCreatedDesc(getLocal<TransporterRoute>('transporter_routes')));
      setLoading(false);
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      if (isDemoSession) {
        const q = query(
          collection(db, 'transporter_routes'),
          where('is_demo', '==', true),
          where('demo_owner_uid', '==', demoOwnerUid),
          orderBy('created_at', 'desc')
        );
        const unsubscribe = onSnapshot(
          q,
          (snapshot) => {
            setRoutes(
              snapshot.docs.map((d) => {
                const raw = d.data() as TransporterRoute;
                return { ...raw, route_id: raw.route_id || d.id };
              })
            );
            setLoading(false);
          },
          () => loadLocal()
        );
        window.addEventListener('kisaansaathi_update_transporter_routes', loadLocal);
        return () => {
          unsubscribe();
          window.removeEventListener('kisaansaathi_update_transporter_routes', loadLocal);
        };
      }

      const byId = new Map<string, TransporterRoute>();
      const flush = () => {
        setRoutes(sortByCreatedDesc(Array.from(byId.values())));
        setLoading(false);
      };

      const qAvail = query(
        collection(db, 'transporter_routes'),
        where('is_demo', '==', false),
        where('status', '==', 'AVAILABLE')
      );
      const unsubAvail = onSnapshot(
        qAvail,
        (snap) => {
          snap.docs.forEach((d) => {
            const raw = d.data() as TransporterRoute;
            const id = raw.route_id || d.id;
            byId.set(id, { ...raw, route_id: id });
          });
          flush();
        },
        () => loadLocal()
      );

      let unsubMine: (() => void) | null = null;
      if (activeProfileUid) {
        const qMine = query(
          collection(db, 'transporter_routes'),
          where('transporter_id', '==', activeProfileUid)
        );
        unsubMine = onSnapshot(
          qMine,
          (snap) => {
            snap.docs.forEach((d) => {
              const raw = d.data() as TransporterRoute;
              const id = raw.route_id || d.id;
              byId.set(id, { ...raw, route_id: id });
            });
            flush();
          },
          () => flush()
        );
      }

      window.addEventListener('kisaansaathi_update_transporter_routes', loadLocal);
      return () => {
        unsubAvail();
        if (unsubMine) unsubMine();
        window.removeEventListener('kisaansaathi_update_transporter_routes', loadLocal);
      };
    }

    loadLocal();
    window.addEventListener('kisaansaathi_update_transporter_routes', loadLocal);
    return () => window.removeEventListener('kisaansaathi_update_transporter_routes', loadLocal);
  }, [activeProfileUid, isDemoSession, demoOwnerUid]);

  return { routes, loading };
};

export const useDeals = (roleFilter?: UserRole) => {
  const { user, profile, sessionUid, isDemoActive } = useAuth();
  const activeProfileUid = profile?.uid ?? user?.uid ?? auth?.currentUser?.uid ?? null;
  const effectiveRole = roleFilter ?? profile?.role ?? 'farmer';
  const isDemoSession = Boolean(isDemoActive || profile?.is_demo || user?.isAnonymous);
  const demoOwnerUid = sessionUid || auth?.currentUser?.uid || getEffectiveSessionUid();
  const [deals, setDeals] = useState<DealAndReview[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const loadLocal = () => {
      setDeals(sortByCreatedDesc(getLocal<DealAndReview>('deals_and_reviews')));
      setLoading(false);
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      if (isDemoSession) {
        const q = query(
          collection(db, 'deals_and_reviews'),
          where('is_demo', '==', true),
          where('demo_owner_uid', '==', demoOwnerUid),
          orderBy('created_at', 'desc')
        );
        const unsubscribe = onSnapshot(
          q,
          (snapshot) => {
            setDeals(
              snapshot.docs.map((d) => {
                const raw = d.data() as DealAndReview;
                return { ...raw, deal_id: raw.deal_id || d.id };
              })
            );
            setLoading(false);
          },
          () => loadLocal()
        );
        window.addEventListener('kisaansaathi_update_deals_and_reviews', loadLocal);
        return () => {
          unsubscribe();
          window.removeEventListener('kisaansaathi_update_deals_and_reviews', loadLocal);
        };
      }

      if (!activeProfileUid) {
        setDeals([]);
        setLoading(false);
        return;
      }

      const roleField =
        effectiveRole === 'wholesaler'
          ? 'buyer_id'
          : effectiveRole === 'transporter'
          ? 'transporter_id'
          : 'farmer_id';

      const q = query(
        collection(db, 'deals_and_reviews'),
        where(roleField, '==', activeProfileUid)
      );
      const unsubscribe = onSnapshot(
        q,
        (snapshot) => {
          const list = snapshot.docs.map((d) => {
            const raw = d.data() as DealAndReview;
            return { ...raw, deal_id: raw.deal_id || d.id };
          });
          setDeals(sortByCreatedDesc(list));
          setLoading(false);
        },
        () => loadLocal()
      );
      window.addEventListener('kisaansaathi_update_deals_and_reviews', loadLocal);
      return () => {
        unsubscribe();
        window.removeEventListener('kisaansaathi_update_deals_and_reviews', loadLocal);
      };
    }

    loadLocal();
    window.addEventListener('kisaansaathi_update_deals_and_reviews', loadLocal);
    return () => window.removeEventListener('kisaansaathi_update_deals_and_reviews', loadLocal);
  }, [activeProfileUid, effectiveRole, isDemoSession, demoOwnerUid]);

  return { deals, loading };
};

export const useDealSecret = (dealId?: string, roleDoc: 'farmer' | 'buyer' = 'farmer') => {
  const { user, profile } = useAuth();
  const authUid = profile?.uid ?? user?.uid ?? auth?.currentUser?.uid ?? null;
  const [secret, setSecret] = useState<DealSecret | null>(null);

  useEffect(() => {
    if (!dealId) {
      setSecret(null);
      return;
    }

    const loadLocal = () => {
      try {
        const raw = localStorage.getItem(`${STORAGE_PREFIX}deal_secret_${dealId}_${roleDoc}`);
        setSecret(raw ? (JSON.parse(raw) as DealSecret) : null);
      } catch {
        setSecret(null);
      }
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      const unsub = onSnapshot(
        doc(db, 'deals_and_reviews', dealId, 'secrets', roleDoc),
        (snap) => {
          if (snap.exists()) {
            setSecret(snap.data() as DealSecret);
          } else {
            loadLocal();
          }
        },
        () => loadLocal()
      );
      return () => unsub();
    }

    loadLocal();
    window.addEventListener('kisaansaathi_update_deals_and_reviews', loadLocal);
    return () => window.removeEventListener('kisaansaathi_update_deals_and_reviews', loadLocal);
  }, [dealId, roleDoc, authUid]);

  return secret;
};

export const usePlots = (userId?: string) => {
  const { user } = useAuth();
  const authUid = user?.uid ?? auth?.currentUser?.uid ?? null;
  const [plots, setPlots] = useState<FarmPlot[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!userId) {
      setPlots([]);
      setLoading(false);
      return;
    }

    const loadLocal = () => {
      setPlots(getLocal<FarmPlot>(`plots_${userId}`));
      setLoading(false);
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      const unsub = onSnapshot(
        collection(db, 'users', userId, 'plots'),
        (snap) => {
          setPlots(
            snap.docs.map((d) => {
              const raw = d.data() as FarmPlot;
              return { ...raw, plot_id: raw.plot_id || d.id };
            })
          );
          setLoading(false);
        },
        () => loadLocal()
      );
      window.addEventListener(`kisaansaathi_update_plots_${userId}`, loadLocal);
      return () => {
        unsub();
        window.removeEventListener(`kisaansaathi_update_plots_${userId}`, loadLocal);
      };
    }

    loadLocal();
    window.addEventListener(`kisaansaathi_update_plots_${userId}`, loadLocal);
    return () => window.removeEventListener(`kisaansaathi_update_plots_${userId}`, loadLocal);
  }, [userId, authUid]);

  return { plots, loading };
};

export const usePrivateProfile = (userId?: string) => {
  const { user } = useAuth();
  const authUid = user?.uid ?? auth?.currentUser?.uid ?? null;
  const [privateProfile, setPrivateProfile] = useState<PrivateUserProfile | null>(null);

  useEffect(() => {
    if (!userId) {
      setPrivateProfile(null);
      return;
    }

    const loadLocal = () => {
      try {
        const raw = localStorage.getItem(`kisaansaathi_private_${userId}`);
        setPrivateProfile(raw ? (JSON.parse(raw) as PrivateUserProfile) : null);
      } catch {
        setPrivateProfile(null);
      }
    };

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      const unsub = onSnapshot(
        doc(db, 'users', userId, 'private', 'profile'),
        (snap) => {
          if (snap.exists()) {
            setPrivateProfile(snap.data() as PrivateUserProfile);
          } else {
            loadLocal();
          }
        },
        () => loadLocal()
      );
      return () => unsub();
    }

    loadLocal();
  }, [userId, authUid]);

  return privateProfile;
};

export const useMarketplaceUsers = (uids: Array<string | null | undefined> = []) => {
  const { user, profile, sessionUid, isDemoActive } = useAuth();
  const isDemoSession = Boolean(isDemoActive || profile?.is_demo || user?.isAnonymous);
  const demoOwnerUid = sessionUid || auth?.currentUser?.uid || getEffectiveSessionUid();
  const [usersMap, setUsersMap] = useState<Record<string, UserProfile>>({});

  const uidKey = useMemo(() => {
    const clean = Array.from(new Set(uids.filter((u): u is string => Boolean(u)))).sort();
    return clean.join(',');
  }, [uids]);

  useEffect(() => {
    const loadLocal = () => {
      const next: Record<string, UserProfile> = {};
      for (const u of getLocal<UserProfile>('users')) {
        next[u.uid] = u;
      }
      setUsersMap((prev) => ({ ...prev, ...next }));
    };

    loadLocal();

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      let cancelled = false;
      const cleanUids = uidKey ? uidKey.split(',') : [];

      let unsubDemo: (() => void) | null = null;
      if (isDemoSession) {
        const q = query(
          collection(db, 'users'),
          where('is_demo', '==', true),
          where('demo_owner_uid', '==', demoOwnerUid)
        );
        unsubDemo = onSnapshot(
          q,
          (snap) => {
            if (cancelled) return;
            const fetched: Record<string, UserProfile> = {};
            snap.docs.forEach((d) => {
              const raw = d.data() as UserProfile;
              fetched[raw.uid || d.id] = raw;
            });
            setUsersMap((prev) => ({ ...prev, ...fetched }));
          },
          () => {}
        );
      }

      if (cleanUids.length > 0) {
        Promise.all(
          cleanUids.map(async (uid) => {
            try {
              const snap = await getDoc(doc(db, 'users', uid));
              return snap.exists() ? (snap.data() as UserProfile) : null;
            } catch {
              return null;
            }
          })
        ).then((results) => {
          if (cancelled) return;
          const fetched: Record<string, UserProfile> = {};
          results.forEach((u) => {
            if (u) fetched[u.uid] = u;
          });
          if (Object.keys(fetched).length > 0) {
            setUsersMap((prev) => ({ ...prev, ...fetched }));
          }
        });
      }

      window.addEventListener('kisaansaathi_update_users', loadLocal);
      return () => {
        cancelled = true;
        if (unsubDemo) unsubDemo();
        window.removeEventListener('kisaansaathi_update_users', loadLocal);
      };
    }

    window.addEventListener('kisaansaathi_update_users', loadLocal);
    return () => window.removeEventListener('kisaansaathi_update_users', loadLocal);
  }, [uidKey, isDemoSession, demoOwnerUid]);

  const getUserDisplayName = (uid?: string | null, fallback = 'Verified Partner'): string => {
    if (!uid) return fallback;
    return usersMap[uid]?.name || fallback;
  };

  return { usersMap, getUserDisplayName };
};

export const useNotifications = (userId?: string) => {
  const { user } = useAuth();
  const authUid = user?.uid ?? auth?.currentUser?.uid ?? null;
  const [notifications, setNotifications] = useState<UserNotification[]>([]);

  useEffect(() => {
    if (!userId) {
      setNotifications([]);
      return;
    }

    if (isLiveFirebaseConfigured && db && auth?.currentUser) {
      const q = query(
        collection(db, 'users', userId, 'notifications'),
        orderBy('created_at', 'desc')
      );
      const unsub = onSnapshot(
        q,
        (snap) => {
          setNotifications(
            snap.docs.map((d) => {
              const raw = d.data() as UserNotification;
              return { ...raw, notification_id: raw.notification_id || d.id };
            })
          );
        },
        () => setNotifications([])
      );
      return () => unsub();
    }

    setNotifications(getLocal<UserNotification>(`notifications_${userId}`));
  }, [userId, authUid]);

  const unreadCount = notifications.filter((n) => !n.read).length;
  return { notifications, unreadCount };
};
