import fs from "node:fs";
import path from "node:path";
import test, { after, before, beforeEach } from "node:test";
import {
  assertFails,
  assertSucceeds,
  initializeTestEnvironment,
} from "@firebase/rules-unit-testing";
import {
  Timestamp,
  collection,
  deleteDoc,
  doc,
  getDoc,
  getDocs,
  query,
  serverTimestamp,
  setDoc,
  updateDoc,
  where,
  writeBatch,
} from "firebase/firestore";

const PROJECT_ID = "kisaansaathi-rules-audit";
const RULES_PATH = path.resolve("../../firestore.rules");

let testEnv;

const SAMPLE_LOC = {
  state_code: "KA",
  state: "Karnataka",
  district_code: "KA_DWD",
  district: "Dharwad",
  taluk: "Hubballi",
  village: "Navalgund",
  pincode: "582208",
  nearest_mandi_id: "apmc_hubballi_amaragol",
  formatted_address: "Navalgund, Dharwad, Karnataka 582208",
  lat: 15.55,
  lng: 75.35,
  geohash: "tdr2u",
  source: "gps",
};

const COARSE_LOC = {
  ...SAMPLE_LOC,
  lat: 15.55,
  lng: 75.35,
};

const futureTs = (hours = 48) => Timestamp.fromMillis(Date.now() + hours * 3600 * 1000);
const pastTs = (hours = 1) => Timestamp.fromMillis(Date.now() - hours * 3600 * 1000);

before(async () => {
  testEnv = await initializeTestEnvironment({
    projectId: PROJECT_ID,
    firestore: {
      rules: fs.readFileSync(RULES_PATH, "utf8"),
    },
  });
});

after(async () => {
  if (testEnv) {
    await testEnv.cleanup();
  }
});

beforeEach(async () => {
  await testEnv.clearFirestore();
  await testEnv.withSecurityRulesDisabled(async (ctx) => {
    const db = ctx.firestore();
    const now = Timestamp.now();

    // Real users: farmer_1, buyer_1, buyer_2, trans_1
    for (const [uid, role, name] of [
      ["farmer_1", "farmer", "Ramesh Farmer"],
      ["buyer_1", "wholesaler", "Buyer One"],
      ["buyer_2", "wholesaler", "Buyer Two"],
      ["trans_1", "transporter", "Trans One"],
    ]) {
      await setDoc(doc(db, `users/${uid}`), {
        uid,
        role,
        name,
        location: SAMPLE_LOC,
        preferred_language: "en",
        user_status: "PROVISIONAL",
        trust_score: 3.5,
        rating_sum: 0,
        rating_count: 0,
        completed_deals_count: 0,
        payment_defaults_count: 0,
        is_demo: false,
        demo_owner_uid: null,
        schema_version: "3.0",
        created_at: now,
        updated_at: now,
      });
      await setDoc(doc(db, `users/${uid}/private/profile`), {
        email: `${uid}@example.com`,
        phone: null,
        soil_profile: null,
        is_demo: false,
        demo_owner_uid: null,
        schema_version: "3.0",
        created_at: now,
        updated_at: now,
      });
    }

    // Real LISTED_ACTIVE batch
    await setDoc(doc(db, "inventory_batches/batch_live_listed"), {
      batch_id: "batch_live_listed",
      farmer_id: "farmer_1",
      plot_id: null,
      crop_id: "tomato",
      variety: "Vaishali Red",
      custom_variety: null,
      quantity_qtl: 40,
      input_unit: "qtl",
      lot_policy: "WHOLE_LOT",
      harvest_date: "2026-11-26",
      location: COARSE_LOC,
      status: "LISTED_ACTIVE",
      simulation_state: "COMPLETED",
      bid_count: 1,
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
    await setDoc(doc(db, "inventory_batches/batch_live_listed/private/terms"), {
      batch_id: "batch_live_listed",
      farmer_id: "farmer_1",
      floor_price_per_qtl: 2000,
      exact_pickup_location: SAMPLE_LOC,
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
    await setDoc(doc(db, "inventory_batches/batch_live_listed/advisory/latest"), {
      batch_id: "batch_live_listed",
      farmer_id: "farmer_1",
      recommendations: [{ rank: 1, net_realization: 75000 }],
      is_demo: false,
      demo_owner_uid: null,
      created_at: now,
    });
    await setDoc(doc(db, "inventory_batches/batch_live_listed/simulation_runs/run_1"), {
      run_id: "run_1",
      batch_id: "batch_live_listed",
      farmer_id: "farmer_1",
      recommendations: [{ rank: 1, net_realization: 75000 }],
      rejected_bids: [],
      is_demo: false,
      demo_owner_uid: null,
      created_at: now,
    });

    // Real PENDING_SIMULATION batch with bid_count == 0
    await setDoc(doc(db, "inventory_batches/batch_live_pending"), {
      batch_id: "batch_live_pending",
      farmer_id: "farmer_1",
      plot_id: null,
      crop_id: "onion",
      variety: "Nashik Red",
      custom_variety: null,
      quantity_qtl: 50,
      input_unit: "qtl",
      lot_policy: "WHOLE_LOT",
      harvest_date: "2026-11-26",
      location: COARSE_LOC,
      status: "PENDING_SIMULATION",
      simulation_state: "IDLE",
      bid_count: 0,
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
    await setDoc(doc(db, "inventory_batches/batch_live_pending/private/terms"), {
      batch_id: "batch_live_pending",
      farmer_id: "farmer_1",
      floor_price_per_qtl: 1800,
      exact_pickup_location: SAMPLE_LOC,
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });

    // Real sealed bid from buyer_1 on batch_live_listed
    await setDoc(doc(db, "buyer_bids/bid_buyer1"), {
      bid_id: "bid_buyer1",
      batch_id: "batch_live_listed",
      farmer_id: "farmer_1",
      buyer_id: "buyer_1",
      offered_price_per_qtl: 2250,
      delivery_term: "EX_FARM",
      delivery_location: null,
      bid_revision: 0,
      expires_at: futureTs(48),
      status: "OPEN",
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });

    // Real deal + secrets (farmer, buyer, verifier)
    await setDoc(doc(db, "deals_and_reviews/deal_live_1"), {
      deal_id: "deal_live_1",
      batch_id: "batch_live_listed",
      bid_id: "bid_buyer1",
      bid_revision_locked: 0,
      route_id: null,
      farmer_id: "farmer_1",
      buyer_id: "buyer_1",
      transporter_id: "trans_1",
      delivery_term: "FOR_MANDI",
      status: "MATCHED",
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
    await setDoc(doc(db, "deals_and_reviews/deal_live_1/secrets/farmer"), {
      farmgate_otp: "4821",
      expires_at: futureTs(48),
    });
    await setDoc(doc(db, "deals_and_reviews/deal_live_1/secrets/buyer"), {
      scale_otp: "9134",
      expires_at: futureTs(48),
    });
    await setDoc(doc(db, "deals_and_reviews/deal_live_1/secrets/verifier"), {
      farmgate_otp_hash: "salt$abc",
      scale_otp_hash: "salt$def",
      farmgate_attempts: 0,
      scale_attempts: 0,
      locked_until: null,
      otp_expires_at: futureTs(48),
    });

    // Session A demo docs owned by anon_a
    await setDoc(doc(db, "users/demo_anon_a_farmer"), {
      uid: "demo_anon_a_farmer",
      role: "farmer",
      name: "Demo Farmer A",
      location: SAMPLE_LOC,
      preferred_language: "en",
      user_status: "PROVISIONAL",
      trust_score: 3.5,
      rating_sum: 0,
      rating_count: 0,
      completed_deals_count: 0,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: "anon_a",
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
    await setDoc(doc(db, "inventory_batches/demo_batch_a"), {
      batch_id: "demo_batch_a",
      farmer_id: "demo_anon_a_farmer",
      plot_id: null,
      crop_id: "tomato",
      variety: "Vaishali Red",
      custom_variety: null,
      quantity_qtl: 30,
      input_unit: "qtl",
      lot_policy: "WHOLE_LOT",
      harvest_date: "2026-11-26",
      location: COARSE_LOC,
      status: "LISTED_ACTIVE",
      simulation_state: "IDLE",
      bid_count: 0,
      is_demo: true,
      demo_owner_uid: "anon_a",
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
  });
});

test("Gate 6 #1: Demo Exploit Chain Blocked (trust tamper, live batch bid, cross-session isolation)", async () => {
  const anonB = testEnv.authenticatedContext("anon_b", {
    firebase: { sign_in_provider: "anonymous" },
  });
  const dbB = anonB.firestore();

  // Cannot create demo user with trust_score 5.0 or VERIFIED
  await assertFails(
    setDoc(doc(dbB, "users/demo_anon_b_farmer"), {
      uid: "demo_anon_b_farmer",
      role: "farmer",
      name: "Cheater",
      location: SAMPLE_LOC,
      preferred_language: "en",
      user_status: "VERIFIED",
      trust_score: 5.0,
      rating_sum: 0,
      rating_count: 0,
      completed_deals_count: 0,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: "anon_b",
      schema_version: "3.0",
      created_at: serverTimestamp(),
      updated_at: serverTimestamp(),
    })
  );

  // Valid demo wholesaler persona for anon_b
  await assertSucceeds(
    setDoc(doc(dbB, "users/demo_anon_b_buyer"), {
      uid: "demo_anon_b_buyer",
      role: "wholesaler",
      name: "Demo Buyer B",
      location: SAMPLE_LOC,
      preferred_language: "en",
      user_status: "PROVISIONAL",
      trust_score: 3.5,
      rating_sum: 0,
      rating_count: 0,
      completed_deals_count: 0,
      payment_defaults_count: 0,
      is_demo: true,
      demo_owner_uid: "anon_b",
      schema_version: "3.0",
      created_at: serverTimestamp(),
      updated_at: serverTimestamp(),
    })
  );

  // Cannot bid on a live is_demo=false batch
  await assertFails(
    setDoc(doc(dbB, "buyer_bids/bid_cross_live"), {
      bid_id: "bid_cross_live",
      batch_id: "batch_live_listed",
      farmer_id: "farmer_1",
      buyer_id: "demo_anon_b_buyer",
      offered_price_per_qtl: 2500,
      delivery_term: "EX_FARM",
      delivery_location: null,
      bid_revision: 0,
      expires_at: futureTs(24),
      status: "OPEN",
      is_demo: true,
      demo_owner_uid: "anon_b",
      schema_version: "3.0",
      created_at: serverTimestamp(),
      updated_at: serverTimestamp(),
    })
  );

  // Cannot read or delete anon_a's demo docs
  await assertFails(getDoc(doc(dbB, "inventory_batches/demo_batch_a")));
  await assertFails(deleteDoc(doc(dbB, "inventory_batches/demo_batch_a")));

  // anon_a CAN read/delete its own demo docs
  const anonA = testEnv.authenticatedContext("anon_a", {
    firebase: { sign_in_provider: "anonymous" },
  });
  await assertSucceeds(getDoc(doc(anonA.firestore(), "inventory_batches/demo_batch_a")));
});

test("Gate 6 #2: Anonymous Isolation — anon cannot read any is_demo=false docs", async () => {
  const anon = testEnv.authenticatedContext("anon_session", {
    firebase: { sign_in_provider: "anonymous" },
  });
  const db = anon.firestore();

  await assertFails(getDoc(doc(db, "users/farmer_1")));
  await assertFails(getDoc(doc(db, "inventory_batches/batch_live_listed")));
  await assertFails(getDoc(doc(db, "buyer_bids/bid_buyer1")));
  await assertFails(getDoc(doc(db, "deals_and_reviews/deal_live_1")));
});

test("Gate 6 #3: Sealed Bids Enforced (no rival reads, no unfiltered query, max 3 revisions, role check)", async () => {
  const buyer1 = testEnv.authenticatedContext("buyer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();
  const buyer2 = testEnv.authenticatedContext("buyer_2", {
    firebase: { sign_in_provider: "password" },
  }).firestore();
  const farmer1 = testEnv.authenticatedContext("farmer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();

  // Rival wholesaler blocked by doc ID and by batch_id-only query
  await assertFails(getDoc(doc(buyer2, "buyer_bids/bid_buyer1")));
  await assertFails(getDocs(collection(buyer2, "buyer_bids")));
  await assertFails(
    getDocs(query(collection(buyer2, "buyer_bids"), where("batch_id", "==", "batch_live_listed")))
  );

  // Buyer1 can query own bids; Farmer1 can query batch bids with farmer_id + is_demo == false
  await assertSucceeds(
    getDocs(
      query(
        collection(buyer1, "buyer_bids"),
        where("buyer_id", "==", "buyer_1"),
        where("is_demo", "==", false)
      )
    )
  );
  await assertSucceeds(
    getDocs(
      query(
        collection(farmer1, "buyer_bids"),
        where("farmer_id", "==", "farmer_1"),
        where("batch_id", "==", "batch_live_listed"),
        where("is_demo", "==", false)
      )
    )
  );

  // Farmer cannot place a buyer bid (role != wholesaler)
  await assertFails(
    setDoc(doc(farmer1, "buyer_bids/bid_by_farmer"), {
      bid_id: "bid_by_farmer",
      batch_id: "batch_live_listed",
      farmer_id: "farmer_1",
      buyer_id: "farmer_1",
      offered_price_per_qtl: 2400,
      delivery_term: "EX_FARM",
      delivery_location: null,
      bid_revision: 0,
      expires_at: futureTs(24),
      status: "OPEN",
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: serverTimestamp(),
      updated_at: serverTimestamp(),
    })
  );

  // Buyer1 can edit up to 3 revisions (1, 2, 3); 4th revision denied
  for (const rev of [1, 2, 3]) {
    await assertSucceeds(
      updateDoc(doc(buyer1, "buyer_bids/bid_buyer1"), {
        offered_price_per_qtl: 2250 + rev * 25,
        bid_revision: rev,
        expires_at: futureTs(48),
        updated_at: serverTimestamp(),
      })
    );
  }
  await assertFails(
    updateDoc(doc(buyer1, "buyer_bids/bid_buyer1"), {
      offered_price_per_qtl: 2400,
      bid_revision: 4,
      expires_at: futureTs(48),
      updated_at: serverTimestamp(),
    })
  );
});

test("Gate 6 #4: Confidentiality — wholesaler cannot read private/terms, simulation_runs, or advisory/latest", async () => {
  const buyer1 = testEnv.authenticatedContext("buyer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();
  const farmer1 = testEnv.authenticatedContext("farmer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();

  await assertFails(getDoc(doc(buyer1, "inventory_batches/batch_live_listed/private/terms")));
  await assertFails(getDoc(doc(buyer1, "inventory_batches/batch_live_listed/advisory/latest")));
  await assertFails(getDoc(doc(buyer1, "inventory_batches/batch_live_listed/simulation_runs/run_1")));

  await assertSucceeds(getDoc(doc(farmer1, "inventory_batches/batch_live_listed/private/terms")));
  await assertSucceeds(getDoc(doc(farmer1, "inventory_batches/batch_live_listed/advisory/latest")));
  await assertSucceeds(getDoc(doc(farmer1, "inventory_batches/batch_live_listed/simulation_runs/run_1")));
});

test("Gate 6 #5: Farmer Lockout Post-Listing & Atomic Batch+Terms Creation", async () => {
  const farmer1 = testEnv.authenticatedContext("farmer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();

  // Farmer CANNOT change status or quantity or floor price once LISTED_ACTIVE
  await assertFails(
    updateDoc(doc(farmer1, "inventory_batches/batch_live_listed"), {
      status: "DRAFT",
      updated_at: serverTimestamp(),
    })
  );
  await assertFails(
    updateDoc(doc(farmer1, "inventory_batches/batch_live_listed"), {
      quantity_qtl: 80,
      updated_at: serverTimestamp(),
    })
  );
  await assertFails(
    updateDoc(doc(farmer1, "inventory_batches/batch_live_listed/private/terms"), {
      floor_price_per_qtl: 1500,
      updated_at: serverTimestamp(),
    })
  );

  // Farmer CAN edit private/terms while PENDING_SIMULATION and bid_count == 0
  await assertSucceeds(
    updateDoc(doc(farmer1, "inventory_batches/batch_live_pending/private/terms"), {
      floor_price_per_qtl: 1950,
      updated_at: serverTimestamp(),
    })
  );

  // Atomic writeBatch creation of DRAFT batch + private/terms succeeds (getAfter)
  const batch = writeBatch(farmer1);
  batch.set(doc(farmer1, "inventory_batches/batch_new_draft"), {
    batch_id: "batch_new_draft",
    farmer_id: "farmer_1",
    plot_id: null,
    crop_id: "tomato",
    variety: "Vaishali Red",
    custom_variety: null,
    quantity_qtl: 35,
    input_unit: "qtl",
    lot_policy: "WHOLE_LOT",
    harvest_date: "2026-11-28",
    location: COARSE_LOC,
    status: "DRAFT",
    simulation_state: "IDLE",
    bid_count: 0,
    is_demo: false,
    demo_owner_uid: null,
    schema_version: "3.0",
    created_at: serverTimestamp(),
    updated_at: serverTimestamp(),
  });
  batch.set(doc(farmer1, "inventory_batches/batch_new_draft/private/terms"), {
    batch_id: "batch_new_draft",
    farmer_id: "farmer_1",
    floor_price_per_qtl: 2100,
    exact_pickup_location: SAMPLE_LOC,
    is_demo: false,
    demo_owner_uid: null,
    schema_version: "3.0",
    created_at: serverTimestamp(),
    updated_at: serverTimestamp(),
  });
  await assertSucceeds(batch.commit());
});

test("Gate 6 #6: OTP Hash & Secret Isolation (verifier never readable; role-isolated OTPs)", async () => {
  const transporter = testEnv.authenticatedContext("trans_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();
  const buyer = testEnv.authenticatedContext("buyer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();
  const farmer = testEnv.authenticatedContext("farmer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();

  // Nobody can read secrets/verifier
  await assertFails(getDoc(doc(transporter, "deals_and_reviews/deal_live_1/secrets/verifier")));
  await assertFails(getDoc(doc(buyer, "deals_and_reviews/deal_live_1/secrets/verifier")));
  await assertFails(getDoc(doc(farmer, "deals_and_reviews/deal_live_1/secrets/verifier")));

  // Transporter cannot read farmer or buyer OTPs
  await assertFails(getDoc(doc(transporter, "deals_and_reviews/deal_live_1/secrets/farmer")));
  await assertFails(getDoc(doc(transporter, "deals_and_reviews/deal_live_1/secrets/buyer")));

  // Buyer reads buyer only; Farmer reads farmer only
  await assertFails(getDoc(doc(buyer, "deals_and_reviews/deal_live_1/secrets/farmer")));
  await assertSucceeds(getDoc(doc(buyer, "deals_and_reviews/deal_live_1/secrets/buyer")));

  await assertFails(getDoc(doc(farmer, "deals_and_reviews/deal_live_1/secrets/buyer")));
  await assertSucceeds(getDoc(doc(farmer, "deals_and_reviews/deal_live_1/secrets/farmer")));
});

test("Gate 6 #7: PII, Telegram Identity & Server-Only Collections Protection", async () => {
  const farmer1 = testEnv.authenticatedContext("farmer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();
  const buyer1 = testEnv.authenticatedContext("buyer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();

  // Cross-user private profile read denied
  await assertFails(getDoc(doc(buyer1, "users/farmer_1/private/profile")));
  await assertSucceeds(getDoc(doc(farmer1, "users/farmer_1/private/profile")));

  // Client cannot write telegram_chat_id onto private/profile or touch telegram collections
  await assertFails(
    updateDoc(doc(farmer1, "users/farmer_1/private/profile"), {
      telegram_chat_id: "123456",
      updated_at: serverTimestamp(),
    })
  );
  await assertFails(
    setDoc(doc(farmer1, "telegram_identities/123456"), { uid: "farmer_1" })
  );
  await assertFails(
    setDoc(doc(farmer1, "telegram_links/hash123"), { uid: "farmer_1" })
  );
  await assertFails(setDoc(doc(farmer1, "audit_log/log1"), { action: "fake" }));
  await assertFails(setDoc(doc(farmer1, "config/runtime"), { llm_kill_switch: false }));

  // Valid phone update on own private/profile succeeds
  await assertSucceeds(
    updateDoc(doc(farmer1, "users/farmer_1/private/profile"), {
      phone: "+919900112233",
      updated_at: serverTimestamp(),
    })
  );

  // India bounding box & bad state_code rejected in validLocation
  await assertFails(
    updateDoc(doc(farmer1, "users/farmer_1"), {
      location: { ...SAMPLE_LOC, lat: 0.0, lng: 0.0 },
      updated_at: serverTimestamp(),
    })
  );
  await assertFails(
    updateDoc(doc(farmer1, "users/farmer_1"), {
      location: { ...SAMPLE_LOC, state_code: "XX" },
      updated_at: serverTimestamp(),
    })
  );
});

test("Gate 6 #8: Phase 2.5E Plot Server-Only last_irrigated_at, irrigation_events & Server-Only Operational Collections", async () => {
  const farmer1 = testEnv.authenticatedContext("farmer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();
  const buyer1 = testEnv.authenticatedContext("buyer_1", {
    firebase: { sign_in_provider: "password" },
  }).firestore();

  // Seed a server-written irrigation_event and plot via rules-disabled admin context
  await testEnv.withSecurityRulesDisabled(async (ctx) => {
    const adminDb = ctx.firestore();
    const now = Timestamp.now();
    await setDoc(doc(adminDb, "users/farmer_1/plots/plot_1"), {
      plot_id: "plot_1",
      user_id: "farmer_1",
      plot_name: "North Field",
      location: SAMPLE_LOC,
      area_acres: 2.5,
      input_unit: "acre",
      irrigation_type: "drip",
      irrigation_source: "borewell",
      pump_discharge_lph: 10000,
      soil_type: "black_cotton",
      texture_class: "clay_loam",
      current_crop_id: "tomato",
      sowing_date: "2026-09-15",
      establishment_method: null,
      last_irrigated_at: null,
      soil_profile: null,
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
    await setDoc(doc(adminDb, "users/farmer_1/plots/plot_1/irrigation_events/evt_1"), {
      event_id: "evt_1",
      plot_id: "plot_1",
      net_mm: 40,
      gross_mm: 44.44,
      irrigated_at: now,
    });
    await setDoc(doc(adminDb, "advisor_sessions/sess_1"), {
      session_id: "sess_1",
      uid: "farmer_1",
      expires_at: futureTs(24),
    });
    await setDoc(doc(adminDb, "rate_limits/mcp:farmer_1:60s"), {
      count: 1,
      expires_at: futureTs(1),
    });
    await setDoc(doc(adminDb, "idempotency_keys/idem_1"), {
      status: "COMPLETED",
      expires_at: futureTs(24),
    });
  });

  // 1. Direct client plot creation with derived fields (area_acres, geohash, texture_class, state_code, district_code) -> PERMISSION_DENIED
  await assertFails(
    setDoc(doc(farmer1, "users/farmer_1/plots/plot_pb_killa"), {
      plot_id: "plot_pb_killa",
      user_id: "farmer_1",
      plot_name: "Ludhiana Wheat",
      location: { ...SAMPLE_LOC, state_code: "PB", state: "Punjab", district_code: "PB_LDH", district: "Ludhiana" },
      area_acres: 3.0,
      input_unit: "killa",
      irrigation_type: "flood",
      soil_type: "alluvial",
      texture_class: "loam",
      current_crop_id: "wheat",
      sowing_date: "2026-11-10",
      last_irrigated_at: null,
      soil_profile: null,
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: serverTimestamp(),
      updated_at: serverTimestamp(),
    })
  );

  // 2. Client attempting to set non-null last_irrigated_at on create -> PERMISSION_DENIED
  await assertFails(
    setDoc(doc(farmer1, "users/farmer_1/plots/plot_forged"), {
      plot_id: "plot_forged",
      user_id: "farmer_1",
      plot_name: "Forged",
      location: SAMPLE_LOC,
      area_acres: 1.0,
      input_unit: "acre",
      irrigation_type: "drip",
      current_crop_id: "tomato",
      sowing_date: "2026-09-15",
      last_irrigated_at: serverTimestamp(),
      is_demo: false,
      demo_owner_uid: null,
      schema_version: "3.0",
      created_at: serverTimestamp(),
      updated_at: serverTimestamp(),
    })
  );

  // 3. Owner attempting to overwrite derived plot fields directly (last_irrigated_at, geohash, area_acres, texture_class) -> PERMISSION_DENIED
  await assertFails(
    updateDoc(doc(farmer1, "users/farmer_1/plots/plot_1"), {
      last_irrigated_at: serverTimestamp(),
      updated_at: serverTimestamp(),
    })
  );
  await assertFails(
    updateDoc(doc(farmer1, "users/farmer_1/plots/plot_1"), {
      area_acres: 99.0,
      updated_at: serverTimestamp(),
    })
  );
  await assertFails(
    updateDoc(doc(farmer1, "users/farmer_1/plots/plot_1"), {
      location: { ...SAMPLE_LOC, geohash: "forged" },
      updated_at: serverTimestamp(),
    })
  );
  await assertFails(
    updateDoc(doc(farmer1, "users/farmer_1/plots/plot_1"), {
      texture_class: "sandy",
      updated_at: serverTimestamp(),
    })
  );

  // 4. Owner can read irrigation_events but CANNOT write to irrigation_events -> PERMISSION_DENIED
  await assertSucceeds(getDoc(doc(farmer1, "users/farmer_1/plots/plot_1/irrigation_events/evt_1")));
  await assertFails(getDoc(doc(buyer1, "users/farmer_1/plots/plot_1/irrigation_events/evt_1")));
  await assertFails(
    setDoc(doc(farmer1, "users/farmer_1/plots/plot_1/irrigation_events/evt_client"), {
      event_id: "evt_client",
      net_mm: 50,
    })
  );

  // 5. Clients cannot read or write advisor_sessions, advisor_sessions/*/turns, idempotency_keys, or rate_limits -> PERMISSION_DENIED
  for (const ctxDb of [farmer1, buyer1]) {
    await assertFails(getDoc(doc(ctxDb, "advisor_sessions/sess_1")));
    await assertFails(setDoc(doc(ctxDb, "advisor_sessions/sess_new"), { uid: "farmer_1" }));
    await assertFails(getDoc(doc(ctxDb, "advisor_sessions/sess_1/turns/turn_1")));
    await assertFails(setDoc(doc(ctxDb, "advisor_sessions/sess_1/turns/turn_1"), { spoken_text: "spoof" }));
    await assertFails(getDoc(doc(ctxDb, "idempotency_keys/idem_1")));
    await assertFails(setDoc(doc(ctxDb, "idempotency_keys/idem_new"), { status: "COMPLETED" }));
    await assertFails(getDoc(doc(ctxDb, "rate_limits/mcp:farmer_1:60s")));
    await assertFails(setDoc(doc(ctxDb, "rate_limits/mcp:farmer_1:60s"), { count: 0 }));
  }

  // 6. Sub-Phase 3C: Demo session cleanup deletes ONLY own demo_owner_uid plots & advisories
  const demoOwnerA = testEnv.authenticatedContext("anon_a", {
    firebase: { sign_in_provider: "anonymous" },
  }).firestore();
  const demoOwnerB = testEnv.authenticatedContext("anon_b", {
    firebase: { sign_in_provider: "anonymous" },
  }).firestore();

  await testEnv.withSecurityRulesDisabled(async (ctx) => {
    const adminDb = ctx.firestore();
    const now = Timestamp.now();
    await setDoc(doc(adminDb, "users/demo_anon_a_farmer/plots/p_a"), {
      plot_id: "p_a",
      user_id: "demo_anon_a_farmer",
      plot_name: "Demo A Tomato",
      location: SAMPLE_LOC,
      area_acres: 2.5,
      input_unit: "acre",
      irrigation_type: "drip",
      current_crop_id: "tomato",
      sowing_date: "2026-10-12",
      is_demo: true,
      demo_owner_uid: "anon_a",
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
    await setDoc(doc(adminDb, "users/demo_anon_b_farmer/plots/p_b"), {
      plot_id: "p_b",
      user_id: "demo_anon_b_farmer",
      plot_name: "Demo B Wheat",
      location: { ...SAMPLE_LOC, state_code: "PB", state: "Punjab", district_code: "PB_LDH", district: "Ludhiana" },
      area_acres: 4.0,
      input_unit: "killa",
      irrigation_type: "flood",
      current_crop_id: "wheat",
      sowing_date: "2026-11-05",
      is_demo: true,
      demo_owner_uid: "anon_b",
      schema_version: "3.0",
      created_at: now,
      updated_at: now,
    });
    await setDoc(doc(adminDb, "advisories/adv_a"), {
      advisory_id: "adv_a",
      user_id: "demo_anon_a_farmer",
      intent: "IRRIGATION_CHECK",
      is_demo: true,
      demo_owner_uid: "anon_a",
      created_at: now,
    });
    await setDoc(doc(adminDb, "advisories/adv_b"), {
      advisory_id: "adv_b",
      user_id: "demo_anon_b_farmer",
      intent: "IRRIGATION_CHECK",
      is_demo: true,
      demo_owner_uid: "anon_b",
      created_at: now,
    });
  });

  // anon_a CANNOT read or delete anon_b's plot or advisory
  await assertFails(getDoc(doc(demoOwnerA, "users/demo_anon_b_farmer/plots/p_b")));
  await assertFails(deleteDoc(doc(demoOwnerA, "users/demo_anon_b_farmer/plots/p_b")));
  await assertFails(deleteDoc(doc(demoOwnerA, "advisories/adv_b")));
  await assertFails(deleteDoc(doc(demoOwnerB, "users/demo_anon_a_farmer/plots/p_a")));

  // anon_a CAN read & clean its own demo_owner_uid plot & advisory
  await assertSucceeds(getDoc(doc(demoOwnerA, "users/demo_anon_a_farmer/plots/p_a")));
  await assertSucceeds(deleteDoc(doc(demoOwnerA, "users/demo_anon_a_farmer/plots/p_a")));
  await assertSucceeds(deleteDoc(doc(demoOwnerA, "advisories/adv_a")));
});
