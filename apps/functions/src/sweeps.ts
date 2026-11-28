/**
 * sweeps.ts — Firestore v3.0 Bid Counter & Cloud Scheduler Sweep Logic (asia-south1).
 *
 * Covers:
 *   - processBidCreated(): atomically increments inventory_batches/{batchId}.bid_count
 *     and schedules deduplicated +60s Cloud Task simulation.
 *   - sweepExpiredDealsLogic(): MATCHED deals past pickup_deadline -> EXPIRED,
 *     restores batch -> LISTED_ACTIVE and route -> AVAILABLE, logs audit + notifications.
 *   - sweepExpiredBidsAndRoutesLogic(): expires OPEN bids past expires_at and
 *     AVAILABLE routes past available_until.
 */

import * as crypto from "node:crypto";
import {
  CloudTasksClientLike,
  DebounceConfig,
  DebounceResult,
  scheduleDebouncedSimulation,
} from "./debounce";

export interface BidCreatedOutcome {
  skipped: boolean;
  bidCountIncremented: boolean;
  debounce?: DebounceResult;
}

export async function processBidCreated(
  bidId: string,
  bid: Record<string, unknown>,
  db: FirebaseFirestore.Firestore,
  incrementFn: (delta: number) => unknown,
  serverTsFn: () => unknown,
  tasksClient: CloudTasksClientLike,
  config: DebounceConfig,
  nowMs: number = Date.now(),
): Promise<BidCreatedOutcome> {
  const batchId = typeof bid.batch_id === "string" ? bid.batch_id.trim() : "";
  const status = typeof bid.status === "string" ? bid.status : "OPEN";

  if (!batchId || status !== "OPEN") {
    return { skipped: true, bidCountIncremented: false };
  }

  const batchRef = db.collection("inventory_batches").doc(batchId);
  await batchRef.update({
    bid_count: incrementFn(1),
    updated_at: serverTsFn(),
  });

  const debounce = await scheduleDebouncedSimulation(batchId, tasksClient, config, nowMs);
  return {
    skipped: false,
    bidCountIncremented: true,
    debounce,
  };
}

export interface SweepDealsResult {
  expiredCount: number;
  dealIds: string[];
}

export async function sweepExpiredDealsLogic(
  db: FirebaseFirestore.Firestore,
  nowDate: Date = new Date(),
): Promise<SweepDealsResult> {
  const snap = await db
    .collection("deals_and_reviews")
    .where("status", "==", "MATCHED")
    .where("pickup_deadline", "<", nowDate)
    .get();

  const expiredIds: string[] = [];

  for (const dealDoc of snap.docs) {
    const dealId = dealDoc.id;
    const deal = dealDoc.data() as Record<string, unknown>;
    const batchId = typeof deal.batch_id === "string" ? deal.batch_id : "";
    const routeId = typeof deal.route_id === "string" ? deal.route_id : null;
    const farmerId = typeof deal.farmer_id === "string" ? deal.farmer_id : "";
    const buyerId = typeof deal.buyer_id === "string" ? deal.buyer_id : "";
    const isDemo = Boolean(deal.is_demo);
    const demoOwnerUid = (deal.demo_owner_uid as string | null | undefined) ?? null;

    await db.runTransaction(async (txn) => {
      const freshDeal = await txn.get(dealDoc.ref);
      const freshData = freshDeal.data() as Record<string, unknown> | undefined;
      if (!freshDeal.exists || freshData?.status !== "MATCHED") {
        return;
      }

      const batchRef = batchId ? db.collection("inventory_batches").doc(batchId) : null;
      const routeRef = routeId ? db.collection("transporter_routes").doc(routeId) : null;

      const batchSnap = batchRef ? await txn.get(batchRef) : null;
      const routeSnap = routeRef ? await txn.get(routeRef) : null;

      txn.update(dealDoc.ref, {
        status: "EXPIRED",
        updated_at: nowDate,
      });

      if (batchRef && batchSnap?.exists && batchSnap.data()?.status === "MATCHED_IN_TRANSIT") {
        txn.update(batchRef, {
          status: "LISTED_ACTIVE",
          updated_at: nowDate,
        });
      }

      if (routeRef && routeSnap?.exists && routeSnap.data()?.status === "CLAIMED") {
        txn.update(routeRef, {
          status: "AVAILABLE",
          claimed_batch_id: null,
          updated_at: nowDate,
        });
      }

      const logId = `log_${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`;
      txn.set(db.collection("audit_log").doc(logId), {
        log_id: logId,
        actor_uid: "system:sweepExpiredDeals",
        action: "SWEEP_EXPIRED_DEAL",
        target_path: `deals_and_reviews/${dealId}`,
        before: { status: "MATCHED" },
        after: { status: "EXPIRED" },
        created_at: nowDate,
      });

      for (const uid of [farmerId, buyerId].filter(Boolean)) {
        const notifId = `notif_${crypto.randomUUID().replace(/-/g, "").slice(0, 14)}`;
        txn.set(db.collection("notifications").doc(notifId), {
          notification_id: notifId,
          user_id: uid,
          type: "DEAL_EXPIRED",
          channel: "in_app",
          title: "Deal Pickup Window Expired",
          body: `Deal ${dealId} expired after the 48-hour pickup deadline; batch allocation has been released.`,
          read: false,
          dispatched_at: nowDate,
          is_demo: isDemo,
          demo_owner_uid: demoOwnerUid,
          created_at: nowDate,
        });
      }
    });

    expiredIds.push(dealId);
  }

  return { expiredCount: expiredIds.length, dealIds: expiredIds };
}

export interface SweepMarketResult {
  expiredBids: number;
  expiredRoutes: number;
}

export async function sweepExpiredBidsAndRoutesLogic(
  db: FirebaseFirestore.Firestore,
  nowDate: Date = new Date(),
): Promise<SweepMarketResult> {
  const [bidSnap, routeSnap] = await Promise.all([
    db
      .collection("buyer_bids")
      .where("status", "==", "OPEN")
      .where("expires_at", "<", nowDate)
      .get(),
    db
      .collection("transporter_routes")
      .where("status", "==", "AVAILABLE")
      .where("available_until", "<", nowDate)
      .get(),
  ]);

  let expiredBids = 0;
  let expiredRoutes = 0;

  if (bidSnap.docs.length > 0) {
    const batch = db.batch();
    for (const d of bidSnap.docs) {
      batch.update(d.ref, { status: "EXPIRED", updated_at: nowDate });
      expiredBids += 1;
    }
    await batch.commit();
  }

  if (routeSnap.docs.length > 0) {
    const batch = db.batch();
    for (const d of routeSnap.docs) {
      batch.update(d.ref, { status: "EXPIRED", updated_at: nowDate });
      expiredRoutes += 1;
    }
    await batch.commit();
  }

  return { expiredBids, expiredRoutes };
}
