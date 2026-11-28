/**
 * index.ts — Cloud Functions v2 (asia-south1) for KisaanSaathi v3.0.
 *
 * Exports:
 *   - onBidCreated: Atomically increments batch bid_count and enqueues deduplicated
 *     Cloud Tasks job (+60s) calling POST /simulate.
 *   - sweepExpiredDeals: Every 15 min, expires MATCHED deals past 48h pickup_deadline.
 *   - sweepExpiredBidsAndRoutes: Every 15 min, expires stale OPEN bids & AVAILABLE routes.
 */

import { CloudTasksClient } from "@google-cloud/tasks";
import * as admin from "firebase-admin";
import { FieldValue } from "firebase-admin/firestore";
import * as logger from "firebase-functions/logger";
import { setGlobalOptions } from "firebase-functions/v2";
import { onDocumentCreated } from "firebase-functions/v2/firestore";
import { onSchedule } from "firebase-functions/v2/scheduler";
import { CloudTasksClientLike } from "./debounce";
import {
  processBidCreated,
  sweepExpiredBidsAndRoutesLogic,
  sweepExpiredDealsLogic,
} from "./sweeps";

admin.initializeApp();
setGlobalOptions({ region: "asia-south1" });

const tasksClient = new CloudTasksClient();

export const onBidCreated = onDocumentCreated(
  {
    document: "buyer_bids/{bidId}",
    region: "asia-south1",
  },
  async (event) => {
    const snap = event.data;
    if (!snap) {
      return;
    }

    const bid = snap.data() as Record<string, unknown>;
    const projectId =
      process.env.GCLOUD_PROJECT ||
      process.env.GCP_PROJECT ||
      "kisaansaathi-28cec";
    const location = process.env.CLOUD_TASKS_LOCATION || "asia-south1";
    const queueId = process.env.SIMULATION_QUEUE_ID || "kisaansaathi-simulate-debounce";
    const crewaiEngineUrl =
      process.env.CREWAI_ENGINE_URL ||
      "https://kisaansaathi-crewai-engine-asia-south1.run.app";
    const serviceAccountEmail = process.env.TASKS_INVOKER_SA_EMAIL;
    const internalTasksSecret = process.env.INTERNAL_TASKS_SECRET;

    const outcome = await processBidCreated(
      event.params.bidId,
      bid,
      admin.firestore(),
      (delta) => FieldValue.increment(delta),
      () => FieldValue.serverTimestamp(),
      tasksClient as unknown as CloudTasksClientLike,
      {
        projectId,
        location,
        queueId,
        crewaiEngineUrl,
        serviceAccountEmail,
        internalTasksSecret,
      },
      Date.now(),
    );

    logger.info("onBidCreated v3.0 outcome", {
      bidId: event.params.bidId,
      batchId: bid.batch_id,
      ...outcome,
    });
  },
);

export const sweepExpiredDeals = onSchedule(
  {
    schedule: "every 15 minutes",
    region: "asia-south1",
  },
  async () => {
    const res = await sweepExpiredDealsLogic(admin.firestore(), new Date());
    logger.info("sweepExpiredDeals completed", res);
  },
);

export const sweepExpiredBidsAndRoutes = onSchedule(
  {
    schedule: "every 15 minutes",
    region: "asia-south1",
  },
  async () => {
    const res = await sweepExpiredBidsAndRoutesLogic(admin.firestore(), new Date());
    logger.info("sweepExpiredBidsAndRoutes completed", res);
  },
);
