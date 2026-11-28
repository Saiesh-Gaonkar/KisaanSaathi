import assert from "node:assert/strict";
import test from "node:test";
import {
  processBidCreated,
  sweepExpiredBidsAndRoutesLogic,
  sweepExpiredDealsLogic,
} from "../lib/sweeps.js";

function createFakeFirestore(seed = {}) {
  const store = new Map();
  for (const [col, docs] of Object.entries(seed)) {
    const m = new Map();
    for (const [id, data] of Object.entries(docs)) {
      m.set(id, structuredClone(data));
    }
    store.set(col, m);
  }

  const getColMap = (col) => {
    if (!store.has(col)) store.set(col, new Map());
    return store.get(col);
  };

  const makeDocRef = (col, id) => ({
    id,
    path: `${col}/${id}`,
    async get() {
      const m = getColMap(col);
      return {
        id,
        exists: m.has(id),
        data: () => (m.has(id) ? structuredClone(m.get(id)) : undefined),
      };
    },
    async update(updates) {
      const m = getColMap(col);
      const cur = m.get(id) ?? {};
      const next = { ...cur };
      for (const [k, v] of Object.entries(updates)) {
        if (v && typeof v === "object" && v.__inc !== undefined) {
          next[k] = Number(next[k] || 0) + v.__inc;
        } else {
          next[k] = v;
        }
      }
      m.set(id, next);
    },
    async set(data) {
      getColMap(col).set(id, structuredClone(data));
    },
  });

  const makeQuery = (col, filters = []) => ({
    where(field, op, val) {
      return makeQuery(col, [...filters, [field, op, val]]);
    },
    async get() {
      const m = getColMap(col);
      const docs = [];
      for (const [id, data] of m.entries()) {
        const match = filters.every(([f, op, v]) => {
          if (op === "==") return data[f] === v;
          if (op === "<") return data[f] instanceof Date && v instanceof Date ? data[f] < v : data[f] < v;
          return false;
        });
        if (match) {
          const ref = makeDocRef(col, id);
          docs.push({ id, ref, data: () => structuredClone(data) });
        }
      }
      return { docs };
    },
  });

  return {
    _store: store,
    collection(col) {
      return {
        doc: (id) => makeDocRef(col, id),
        where: (f, op, v) => makeQuery(col, [[f, op, v]]),
      };
    },
    batch() {
      const ops = [];
      return {
        update(ref, data) {
          ops.push(() => ref.update(data));
        },
        async commit() {
          for (const op of ops) await op();
        },
      };
    },
    async runTransaction(fn) {
      const txn = {
        get: (ref) => ref.get(),
        update: (ref, data) => ref.update(data),
        set: (ref, data) => ref.set(data),
      };
      return fn(txn);
    },
  };
}

test("v3.0 onBidCreated increments batch bid_count and schedules Cloud Task", async () => {
  const db = createFakeFirestore({
    inventory_batches: {
      batch_1: { batch_id: "batch_1", status: "LISTED_ACTIVE", bid_count: 0 },
    },
  });
  const createdTasks = [];
  const mockTasksClient = {
    async createTask(req) {
      createdTasks.push(req);
      return [req.task];
    },
  };

  const outcome = await processBidCreated(
    "bid_1",
    { batch_id: "batch_1", status: "OPEN", offered_price_per_qtl: 2200 },
    db,
    (d) => ({ __inc: d }),
    () => "TS",
    mockTasksClient,
    {
      projectId: "kisaansaathi-28cec",
      location: "asia-south1",
      queueId: "kisaansaathi-simulate-debounce",
      crewaiEngineUrl: "https://crewai-engine.example.run.app",
    },
    1795640020_000,
  );

  assert.equal(outcome.skipped, false);
  assert.equal(outcome.bidCountIncremented, true);
  assert.equal(outcome.debounce.status, "scheduled");
  assert.equal(db._store.get("inventory_batches").get("batch_1").bid_count, 1);
  assert.equal(createdTasks.length, 1);
});

test("v3.0 sweepExpiredDeals restores batch & route and logs audit + safe notifications", async () => {
  const now = new Date("2026-11-26T06:00:00Z");
  const past = new Date("2026-11-26T05:00:00Z");
  const db = createFakeFirestore({
    deals_and_reviews: {
      deal_exp: {
        deal_id: "deal_exp",
        batch_id: "batch_exp",
        route_id: "route_exp",
        farmer_id: "farmer_1",
        buyer_id: "buyer_1",
        status: "MATCHED",
        pickup_deadline: past,
        is_demo: false,
        demo_owner_uid: null,
      },
    },
    inventory_batches: {
      batch_exp: { batch_id: "batch_exp", status: "MATCHED_IN_TRANSIT" },
    },
    transporter_routes: {
      route_exp: { route_id: "route_exp", status: "CLAIMED", claimed_batch_id: "batch_exp" },
    },
  });

  const res = await sweepExpiredDealsLogic(db, now);
  assert.equal(res.expiredCount, 1);
  assert.deepEqual(res.dealIds, ["deal_exp"]);
  assert.equal(db._store.get("deals_and_reviews").get("deal_exp").status, "EXPIRED");
  assert.equal(db._store.get("inventory_batches").get("batch_exp").status, "LISTED_ACTIVE");
  assert.equal(db._store.get("transporter_routes").get("route_exp").status, "AVAILABLE");
  assert.equal(db._store.get("transporter_routes").get("route_exp").claimed_batch_id, null);
  assert.equal(db._store.get("audit_log").size, 1);
  assert.equal(db._store.get("notifications").size, 2);
});

test("v3.0 sweepExpiredBidsAndRoutes expires stale OPEN bids and AVAILABLE routes", async () => {
  const now = new Date("2026-11-26T06:00:00Z");
  const past = new Date("2026-11-26T05:00:00Z");
  const future = new Date("2026-11-26T12:00:00Z");

  const db = createFakeFirestore({
    buyer_bids: {
      bid_old: { status: "OPEN", expires_at: past },
      bid_fresh: { status: "OPEN", expires_at: future },
    },
    transporter_routes: {
      route_old: { status: "AVAILABLE", available_until: past },
      route_fresh: { status: "AVAILABLE", available_until: future },
    },
  });

  const res = await sweepExpiredBidsAndRoutesLogic(db, now);
  assert.equal(res.expiredBids, 1);
  assert.equal(res.expiredRoutes, 1);
  assert.equal(db._store.get("buyer_bids").get("bid_old").status, "EXPIRED");
  assert.equal(db._store.get("buyer_bids").get("bid_fresh").status, "OPEN");
  assert.equal(db._store.get("transporter_routes").get("route_old").status, "EXPIRED");
  assert.equal(db._store.get("transporter_routes").get("route_fresh").status, "AVAILABLE");
});
