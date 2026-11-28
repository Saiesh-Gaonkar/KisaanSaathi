import {
  doc,
  getDoc,
  setDoc,
  updateDoc,
  serverTimestamp,
  deleteDoc,
  getDocs,
  collection,
  query,
  where,
  writeBatch,
  Timestamp,
} from 'firebase/firestore';
import {
  auth,
  db,
  getCurrentIdToken,
  getDemoPersonaUid,
  getEffectiveSessionUid,
  isLiveFirebaseConfigured,
  normalizeLocationForWrite,
} from '../services/firebase';
import { publishBatchViaApi } from '../services/aiSimulation';
import { createPlot } from '../services/advisorApi';
import { KARNATAKA_LOCATION_PRESETS, roundCoarseLocation } from '../data/cropCatalog';
import { computeEstimatedTrip1Price } from '../services/demoFallbackMath';
import type {
  UserProfile,
  PrivateUserProfile,
  FarmPlot,
  InventoryBatch,
  BatchPrivateTerms,
  BuyerBid,
  TransporterRoute,
} from '../types';

export interface SeedDataset {
  users: UserProfile[];
  privateProfiles: Record<string, PrivateUserProfile>;
  plots: FarmPlot[];
  batches: InventoryBatch[];
  batchTerms: Record<string, BatchPrivateTerms>;
  bids: BuyerBid[];
  routes: TransporterRoute[];
}

export const buildSeedDataset = (sessionUidInput?: string): SeedDataset => {
  const sessionUid = sessionUidInput || getEffectiveSessionUid();
  const tag = sessionUid.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 10) || 'local';
  const nowIso = new Date().toISOString();

  const farmer1 = getDemoPersonaUid(sessionUid, 'farmer', 1);
  const farmer2 = getDemoPersonaUid(sessionUid, 'farmer', 2);
  const buyer1 = getDemoPersonaUid(sessionUid, 'wholesaler', 1);
  const buyer2 = getDemoPersonaUid(sessionUid, 'wholesaler', 2);
  const transporter1 = getDemoPersonaUid(sessionUid, 'transporter', 1);
  const transporter2 = getDemoPersonaUid(sessionUid, 'transporter', 2);

  const hubballi = normalizeLocationForWrite(KARNATAKA_LOCATION_PRESETS.hubballi);
  const belagavi = normalizeLocationForWrite(KARNATAKA_LOCATION_PRESETS.belagavi);
  const dharwad = normalizeLocationForWrite(KARNATAKA_LOCATION_PRESETS.dharwad);
  const haveri = normalizeLocationForWrite(KARNATAKA_LOCATION_PRESETS.haveri);
  const koppal = normalizeLocationForWrite(KARNATAKA_LOCATION_PRESETS.koppal);
  const ludhiana = normalizeLocationForWrite({
    state_code: 'PB',
    state: 'Punjab',
    district_code: 'PB_LDH',
    district: 'Ludhiana',
    taluk: 'Ludhiana East',
    village: 'Sahnewal',
    pincode: '141120',
    nearest_mandi_id: 'apmc_ludhiana_gill',
    formatted_address: 'Sahnewal Block, Ludhiana, Punjab 141120',
    lat: 30.901,
    lng: 75.8573,
    geohash: 'ttnf4',
    source: 'geocode',
  });

  const users: UserProfile[] = [
    {
      uid: farmer1,
      name: 'Ramesh Patel',
      role: 'farmer',
      user_status: 'VERIFIED',
      location: hubballi,
      preferred_language: 'en',
      trust_score: 4.8,
      rating_sum: 67.2,
      rating_count: 14,
      completed_deals_count: 14,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      uid: farmer2,
      name: 'Suresh Patil',
      role: 'farmer',
      user_status: 'VERIFIED',
      location: belagavi,
      preferred_language: 'kn',
      trust_score: 4.6,
      rating_sum: 41.4,
      rating_count: 9,
      completed_deals_count: 9,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      uid: buyer1,
      name: 'Pooja Agarwal (FreshMart Traders)',
      role: 'wholesaler',
      user_status: 'VERIFIED',
      location: belagavi,
      preferred_language: 'en',
      trust_score: 4.6,
      rating_sum: 128.8,
      rating_count: 28,
      completed_deals_count: 28,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      uid: buyer2,
      name: 'Vikas Shah (Reliance Agro Sourcing)',
      role: 'wholesaler',
      user_status: 'PROVISIONAL',
      location: hubballi,
      preferred_language: 'hi',
      trust_score: 3.5,
      rating_sum: 0.0,
      rating_count: 0,
      completed_deals_count: 0,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      uid: transporter1,
      name: 'Raju Gounder (Express Haulage)',
      role: 'transporter',
      user_status: 'VERIFIED',
      location: dharwad,
      preferred_language: 'en',
      trust_score: 4.9,
      rating_sum: 156.8,
      rating_count: 32,
      completed_deals_count: 32,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      uid: transporter2,
      name: 'Mahesh Transport Services',
      role: 'transporter',
      user_status: 'VERIFIED',
      location: koppal,
      preferred_language: 'kn',
      trust_score: 4.2,
      rating_sum: 50.4,
      rating_count: 12,
      completed_deals_count: 12,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
  ];

  const emails: Record<string, string> = {
    [farmer1]: 'ramesh.farmer@example.com',
    [farmer2]: 'suresh.patil@example.com',
    [buyer1]: 'pooja.buyer@freshmart.in',
    [buyer2]: 'vikas.agro@reliance.in',
    [transporter1]: 'raju.transporter@expresshaul.com',
    [transporter2]: 'mahesh.logistics@gmail.com',
  };

  const privateProfiles: Record<string, PrivateUserProfile> = {};
  for (const [uid, email] of Object.entries(emails)) {
    privateProfiles[uid] = {
      email,
      phone: null,
      soil_profile: null,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    };
  }

  const tomatoPlotId = `plot_${tag}_ka_tomato`;
  const wheatPlotId = `plot_${tag}_pb_wheat`;
  const sowing45DaysAgo = new Date(Date.now() - 86400000 * 45).toISOString().split('T')[0];
  const sowing21DaysAgo = new Date(Date.now() - 86400000 * 21).toISOString().split('T')[0];
  const plots: FarmPlot[] = [
    {
      plot_id: tomatoPlotId,
      user_id: farmer1,
      plot_name: 'Hubballi Tomato Plot',
      location: hubballi,
      area_acres: 2.5,
      area_value: 2.5,
      input_unit: 'acre',
      irrigation_type: 'drip',
      pump_discharge_lph: 10000,
      soil_label: 'black_soil',
      soil_type: 'black_cotton',
      texture_class: 'clay_loam',
      current_crop_id: 'tomato',
      sowing_date: sowing45DaysAgo,
      last_irrigated_at: null,
      soil_profile: null,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      plot_id: wheatPlotId,
      user_id: farmer1,
      plot_name: 'Ludhiana Wheat Plot',
      location: ludhiana,
      area_acres: 4.0,
      area_value: 4.0,
      input_unit: 'killa',
      irrigation_type: 'flood',
      pump_discharge_lph: 15000,
      soil_label: 'alluvial',
      soil_type: 'alluvial',
      texture_class: 'loam',
      current_crop_id: 'wheat',
      sowing_date: sowing21DaysAgo, // CRI stage in late November
      last_irrigated_at: null,
      soil_profile: null,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
  ];

  const batch1 = `batch_${tag}_tomato_01`;
  const batch2 = `batch_${tag}_onion_02`;
  const batch3 = `batch_${tag}_chilli_03`;

  const batches: InventoryBatch[] = [
    {
      batch_id: batch1,
      farmer_id: farmer1,
      plot_id: tomatoPlotId,
      crop_id: 'tomato',
      variety: 'Vaishali Red',
      custom_variety: null,
      quantity_qtl: 40,
      input_unit: 'qtl',
      harvest_date: new Date(Date.now() - 3600000 * 24).toISOString().split('T')[0],
      location: roundCoarseLocation(hubballi),
      lot_policy: 'WHOLE_LOT',
      bid_count: 2,
      status: 'LISTED_ACTIVE',
      simulation_state: 'IDLE',
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: new Date(Date.now() - 3600000 * 24).toISOString(),
      updated_at: nowIso,
    },
    {
      batch_id: batch2,
      farmer_id: farmer1,
      plot_id: null,
      crop_id: 'onion',
      variety: 'Nashik Red',
      custom_variety: null,
      quantity_qtl: 80,
      input_unit: 'qtl',
      harvest_date: new Date().toISOString().split('T')[0],
      location: roundCoarseLocation(hubballi),
      lot_policy: 'WHOLE_LOT',
      bid_count: 0,
      status: 'DRAFT',
      simulation_state: 'IDLE',
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      batch_id: batch3,
      farmer_id: farmer2,
      plot_id: null,
      crop_id: 'green_chilli',
      variety: 'Byadgi',
      custom_variety: null,
      quantity_qtl: 25,
      input_unit: 'qtl',
      harvest_date: new Date().toISOString().split('T')[0],
      location: roundCoarseLocation(haveri),
      lot_policy: 'WHOLE_LOT',
      bid_count: 1,
      status: 'LISTED_ACTIVE',
      simulation_state: 'IDLE',
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
  ];

  const batchTerms: Record<string, BatchPrivateTerms> = {
    [batch1]: {
      batch_id: batch1,
      farmer_id: farmer1,
      floor_price_per_qtl: 2000,
      exact_pickup_location: hubballi,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    [batch2]: {
      batch_id: batch2,
      farmer_id: farmer1,
      floor_price_per_qtl: 2400,
      exact_pickup_location: hubballi,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
    [batch3]: {
      batch_id: batch3,
      farmer_id: farmer2,
      floor_price_per_qtl: 3600,
      exact_pickup_location: haveri,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: nowIso,
      updated_at: nowIso,
    },
  };

  const bidExpiry = new Date(Date.now() + 72 * 3600 * 1000).toISOString();
  const bids: BuyerBid[] = [
    {
      bid_id: `bid_${tag}_01`,
      batch_id: batch1,
      farmer_id: farmer1,
      buyer_id: buyer1,
      offered_price_per_qtl: 2150,
      delivery_term: 'EX_FARM',
      delivery_location: null,
      bid_revision: 0,
      expires_at: bidExpiry,
      status: 'OPEN',
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: new Date(Date.now() - 3600000 * 8).toISOString(),
      updated_at: nowIso,
    },
    {
      bid_id: `bid_${tag}_02`,
      batch_id: batch1,
      farmer_id: farmer1,
      buyer_id: buyer2,
      offered_price_per_qtl: 2300,
      delivery_term: 'FOR_MANDI',
      delivery_location: hubballi,
      bid_revision: 0,
      expires_at: bidExpiry,
      status: 'OPEN',
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: new Date(Date.now() - 3600000 * 5).toISOString(),
      updated_at: nowIso,
    },
    {
      bid_id: `bid_${tag}_03`,
      batch_id: batch3,
      farmer_id: farmer2,
      buyer_id: buyer1,
      offered_price_per_qtl: 3800,
      delivery_term: 'EX_FARM',
      delivery_location: null,
      bid_revision: 0,
      expires_at: bidExpiry,
      status: 'OPEN',
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: new Date(Date.now() - 3600000 * 2).toISOString(),
      updated_at: nowIso,
    },
  ];

  const r1Surcharges = { cleaning_charge: 300, labour_charge: 600, maintenance_charge: 400 };
  const r2Surcharges = { cleaning_charge: 250, labour_charge: 450, maintenance_charge: 300 };
  const routeEnd = new Date(Date.now() + 7 * 24 * 3600 * 1000).toISOString();

  const routes: TransporterRoute[] = [
    {
      route_id: `route_${tag}_01`,
      transporter_id: transporter1,
      vehicle_type: 'Tata 407 (3.5T)',
      capacity_qtl: 45,
      origin_location: hubballi,
      destination_location: belagavi,
      declared_distance_km: 98,
      tariff_per_km: 15.0,
      is_backhaul: true,
      surcharges: r1Surcharges,
      estimated_trip1_price: computeEstimatedTrip1Price(98, 15.0, true, r1Surcharges),
      available_from: nowIso,
      available_until: routeEnd,
      status: 'AVAILABLE',
      claimed_batch_id: null,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: new Date(Date.now() - 3600000 * 12).toISOString(),
      updated_at: nowIso,
    },
    {
      route_id: `route_${tag}_02`,
      transporter_id: transporter2,
      vehicle_type: 'Mahindra Bolero Pickup (1.7T)',
      capacity_qtl: 20,
      origin_location: dharwad,
      destination_location: hubballi,
      declared_distance_km: 22,
      tariff_per_km: 18.0,
      is_backhaul: false,
      surcharges: r2Surcharges,
      estimated_trip1_price: computeEstimatedTrip1Price(22, 18.0, false, r2Surcharges),
      available_from: nowIso,
      available_until: routeEnd,
      status: 'AVAILABLE',
      claimed_batch_id: null,
      is_demo: true,
      demo_owner_uid: sessionUid,
      schema_version: '3.0',
      created_at: new Date(Date.now() - 3600000 * 6).toISOString(),
      updated_at: nowIso,
    },
  ];

  return { users, privateProfiles, plots, batches, batchTerms, bids, routes };
};

export const seedDatabase = async (sessionUidOverride?: string): Promise<boolean> => {
  const sessionUid = sessionUidOverride || getEffectiveSessionUid();
  const data = buildSeedDataset(sessionUid);
  const primaryFarmerId = getDemoPersonaUid(sessionUid, 'farmer', 1);

  localStorage.setItem('kisaansaathi_local_users', JSON.stringify(data.users));
  localStorage.setItem('kisaansaathi_local_inventory_batches', JSON.stringify(data.batches));
  localStorage.setItem('kisaansaathi_local_buyer_bids', JSON.stringify(data.bids));
  localStorage.setItem('kisaansaathi_local_transporter_routes', JSON.stringify(data.routes));
  localStorage.setItem(`kisaansaathi_local_plots_${primaryFarmerId}`, JSON.stringify(data.plots));

  for (const [uid, priv] of Object.entries(data.privateProfiles)) {
    localStorage.setItem(`kisaansaathi_private_${uid}`, JSON.stringify(priv));
  }
  for (const [batchId, terms] of Object.entries(data.batchTerms)) {
    localStorage.setItem(`kisaansaathi_local_batch_terms_${batchId}`, JSON.stringify(terms));
  }

  window.dispatchEvent(new CustomEvent('kisaansaathi_update_users'));
  window.dispatchEvent(new CustomEvent('kisaansaathi_update_inventory_batches'));
  window.dispatchEvent(new CustomEvent('kisaansaathi_update_buyer_bids'));
  window.dispatchEvent(new CustomEvent('kisaansaathi_update_transporter_routes'));
  window.dispatchEvent(new CustomEvent(`kisaansaathi_update_plots_${primaryFarmerId}`));

  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    try {
      const token = await getCurrentIdToken();

      for (const u of data.users) {
        const userRef = doc(db, 'users', u.uid);
        const snap = await getDoc(userRef);
        if (!snap.exists()) {
          await setDoc(userRef, {
            ...u,
            created_at: serverTimestamp(),
            updated_at: serverTimestamp(),
          });
        }
        const privRef = doc(db, 'users', u.uid, 'private', 'profile');
        const privSnap = await getDoc(privRef);
        if (!privSnap.exists()) {
          await setDoc(privRef, {
            ...data.privateProfiles[u.uid],
            created_at: serverTimestamp(),
            updated_at: serverTimestamp(),
          });
        }
      }

      const existingPlotsSnap = await getDocs(collection(db, 'users', primaryFarmerId, 'plots'));
      if (existingPlotsSnap.empty && token) {
        for (const plot of data.plots) {
          try {
            await createPlot(
              {
                plot_name: plot.plot_name,
                crop_id: plot.current_crop_id,
                sowing_date: plot.sowing_date,
                soil_label: plot.soil_label || 'district_default',
                area_value: Number(plot.area_value ?? plot.area_acres),
                input_unit: plot.input_unit,
                irrigation_type: plot.irrigation_type,
                pump_discharge_lph: plot.pump_discharge_lph ?? undefined,
                establishment_method: plot.establishment_method ?? undefined,
                lat: plot.location.lat,
                lng: plot.location.lng,
                state_code: plot.location.state_code,
                district_code: plot.location.district_code,
                district: plot.location.district,
                village: plot.location.village,
                uid: plot.user_id,
              },
              { idToken: token }
            );
          } catch {
            // FastAPI engine unavailable offline — localStorage sandbox already populated above
          }
        }
      }

      for (const b of data.batches) {
        const batchRef = doc(db, 'inventory_batches', b.batch_id);
        const existing = await getDoc(batchRef);
        if (!existing.exists()) {
          const wb = writeBatch(db);
          wb.set(batchRef, {
            ...b,
            status: 'DRAFT',
            created_at: serverTimestamp(),
            updated_at: serverTimestamp(),
          });
          wb.set(doc(db, 'inventory_batches', b.batch_id, 'private', 'terms'), {
            ...data.batchTerms[b.batch_id],
            created_at: serverTimestamp(),
            updated_at: serverTimestamp(),
          });
          await wb.commit();

          if (b.status === 'LISTED_ACTIVE') {
            if (token) {
              try {
                await publishBatchViaApi(b.batch_id, token);
                continue;
              } catch {
                // Fallback for local demo when API is stopped
              }
            }
            try {
              await updateDoc(batchRef, {
                status: 'LISTED_ACTIVE',
                updated_at: serverTimestamp(),
              });
            } catch {
              // Locked by security rules if backend API unavailable
            }
          }
        }
      }

      for (const bid of data.bids) {
        const bidRef = doc(db, 'buyer_bids', bid.bid_id);
        const existing = await getDoc(bidRef);
        if (!existing.exists()) {
          await setDoc(bidRef, {
            ...bid,
            expires_at: Timestamp.fromDate(new Date(Date.now() + 72 * 3600 * 1000)),
            created_at: serverTimestamp(),
            updated_at: serverTimestamp(),
          });
        }
      }

      for (const r of data.routes) {
        const routeRef = doc(db, 'transporter_routes', r.route_id);
        const existing = await getDoc(routeRef);
        if (!existing.exists()) {
          const endTs = Timestamp.fromDate(new Date(Date.now() + 7 * 24 * 3600 * 1000));
          await setDoc(routeRef, {
            ...r,
            available_from: Timestamp.now(),
            available_until: endTs,
            expires_at: endTs,
            created_at: serverTimestamp(),
            updated_at: serverTimestamp(),
          });
        }
      }
      return true;
    } catch (e) {
      console.warn('Seeding live Firestore restricted or offline (local demo ready):', e);
      return true;
    }
  }
  return true;
};

export const cleanDatabase = async (sessionUidOverride?: string): Promise<boolean> => {
  const sessionUid = sessionUidOverride || getEffectiveSessionUid();
  const primaryFarmerId = getDemoPersonaUid(sessionUid, 'farmer', 1);

  if (isLiveFirebaseConfigured && db && auth?.currentUser) {
    try {
      const batchSnap = await getDocs(
        query(
          collection(db, 'inventory_batches'),
          where('is_demo', '==', true),
          where('demo_owner_uid', '==', sessionUid)
        )
      );
      for (const docSnap of batchSnap.docs) {
        for (const subPath of [
          ['private', 'terms'],
          ['advisory', 'latest'],
        ] as const) {
          try {
            await deleteDoc(doc(docSnap.ref, subPath[0], subPath[1]));
          } catch {
            // Best-effort cleanup
          }
        }
        await deleteDoc(docSnap.ref);
      }

      for (const collName of ['buyer_bids', 'transporter_routes', 'deals_and_reviews'] as const) {
        const snap = await getDocs(
          query(
            collection(db, collName),
            where('is_demo', '==', true),
            where('demo_owner_uid', '==', sessionUid)
          )
        );
        for (const docSnap of snap.docs) {
          if (collName === 'deals_and_reviews') {
            for (const sec of ['farmer', 'buyer'] as const) {
              try {
                await deleteDoc(doc(docSnap.ref, 'secrets', sec));
              } catch {
                // Ignore if locked
              }
            }
          }
          await deleteDoc(docSnap.ref);
        }
      }

      const advSnap = await getDocs(
        query(
          collection(db, 'advisories'),
          where('is_demo', '==', true),
          where('demo_owner_uid', '==', sessionUid)
        )
      );
      for (const advDoc of advSnap.docs) {
        await deleteDoc(advDoc.ref);
      }

      const userSnap = await getDocs(
        query(
          collection(db, 'users'),
          where('is_demo', '==', true),
          where('demo_owner_uid', '==', sessionUid)
        )
      );
      for (const uDoc of userSnap.docs) {
        try {
          const plotsSnap = await getDocs(collection(uDoc.ref, 'plots'));
          for (const p of plotsSnap.docs) await deleteDoc(p.ref);
          await deleteDoc(doc(uDoc.ref, 'private', 'profile'));
        } catch {
          // Best-effort cleanup
        }
      }
    } catch (e) {
      console.warn('Cleaning live Firestore skipped:', e);
    }
  }

  const localBatches = JSON.parse(
    localStorage.getItem('kisaansaathi_local_inventory_batches') || '[]'
  ) as InventoryBatch[];
  for (const b of localBatches) {
    localStorage.removeItem(`kisaansaathi_local_batch_terms_${b.batch_id}`);
    localStorage.removeItem(`kisaansaathi_local_batch_advisory_${b.batch_id}`);
  }

  localStorage.setItem('kisaansaathi_local_inventory_batches', JSON.stringify([]));
  localStorage.setItem('kisaansaathi_local_buyer_bids', JSON.stringify([]));
  localStorage.setItem('kisaansaathi_local_transporter_routes', JSON.stringify([]));
  localStorage.setItem('kisaansaathi_local_deals_and_reviews', JSON.stringify([]));
  localStorage.setItem(`kisaansaathi_local_plots_${primaryFarmerId}`, JSON.stringify([]));
  localStorage.setItem('kisaansaathi_local_advisories', JSON.stringify([]));

  window.dispatchEvent(new CustomEvent('kisaansaathi_update_inventory_batches'));
  window.dispatchEvent(new CustomEvent('kisaansaathi_update_buyer_bids'));
  window.dispatchEvent(new CustomEvent('kisaansaathi_update_transporter_routes'));
  window.dispatchEvent(new CustomEvent('kisaansaathi_update_deals_and_reviews'));
  window.dispatchEvent(new CustomEvent(`kisaansaathi_update_plots_${primaryFarmerId}`));
  return true;
};
