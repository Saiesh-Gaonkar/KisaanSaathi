import assert from "node:assert/strict";
import test from "node:test";
import { scheduleDebouncedSimulation } from "../lib/debounce.js";

test("Gate 3 debounce: 3 bids within 10s schedule exactly 1 Cloud Task at +60s", async () => {
  const scheduledTaskNames = new Set();
  const createdRequests = [];

  const mockTasksClient = {
    async createTask(req) {
      if (scheduledTaskNames.has(req.task.name)) {
        const err = new Error(`Task ${req.task.name} already exists`);
        err.code = 6; // gRPC ALREADY_EXISTS
        throw err;
      }
      scheduledTaskNames.add(req.task.name);
      createdRequests.push(req);
      return [req.task];
    },
  };

  const config = {
    projectId: "kisaansaathi-28cec",
    location: "asia-south1",
    queueId: "kisaansaathi-simulate-debounce",
    crewaiEngineUrl: "https://crewai-engine.example.run.app",
    serviceAccountEmail: "invoker@kisaansaathi-28cec.iam.gserviceaccount.com",
  };

  // Fixed window start (20s into minute bucket) so +0s, +4s, +9s all share one 60s window
  const baseMs = 1795640000_000; // check bucket alignment
  const alignedBaseMs = Math.floor(baseMs / 60000) * 60000 + 20_000;

  const r1 = await scheduleDebouncedSimulation("batch_demo_1", mockTasksClient, config, alignedBaseMs);
  const r2 = await scheduleDebouncedSimulation("batch_demo_1", mockTasksClient, config, alignedBaseMs + 4_000);
  const r3 = await scheduleDebouncedSimulation("batch_demo_1", mockTasksClient, config, alignedBaseMs + 9_000);

  assert.equal(r1.status, "scheduled");
  assert.equal(r2.status, "deduplicated");
  assert.equal(r3.status, "deduplicated");
  assert.equal(createdRequests.length, 1, "Must enqueue exactly 1 deduplicated Cloud Task");

  const expectedScheduleSec = Math.floor(alignedBaseMs / 1000) + 60;
  assert.equal(createdRequests[0].task.scheduleTime.seconds, expectedScheduleSec);
  const bodyJson = JSON.parse(Buffer.from(createdRequests[0].task.httpRequest.body, "base64").toString("utf-8"));
  assert.deepEqual(bodyJson, { batch_id: "batch_demo_1", trigger: "auto_bid_debounce" });
});
