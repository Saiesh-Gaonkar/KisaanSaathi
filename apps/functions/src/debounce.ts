/**
 * debounce.ts — Cloud Tasks 60s simulation debounce helper (Spec §3.4).
 *
 * Uses deterministic task ID `sim-{batch_id}-{floor(epoch_sec / 60)}` scheduled
 * at `now + 60s` so multiple bids arriving in the same minute trigger a single
 * consolidated CrewAI simulation.
 */

export interface CloudTasksCreateRequest {
  parent: string;
  task: {
    name: string;
    scheduleTime: { seconds: number };
    httpRequest: {
      httpMethod: "POST";
      url: string;
      headers: Record<string, string>;
      body: string;
      oidcToken?: {
        serviceAccountEmail: string;
        audience: string;
      };
    };
  };
}

export interface CloudTasksClientLike {
  createTask(request: CloudTasksCreateRequest): Promise<unknown>;
}

export interface DebounceConfig {
  projectId: string;
  location: string;
  queueId: string;
  crewaiEngineUrl: string;
  serviceAccountEmail?: string;
  internalTasksSecret?: string;
}

export interface DebounceResult {
  status: "scheduled" | "deduplicated";
  taskId: string;
  taskName: string;
  scheduleTimeSeconds: number;
}

export const DEBOUNCE_DELAY_SECONDS = 60;

export function buildDeterministicTaskId(batchId: string, nowMs: number): string {
  const epochSec = Math.floor(nowMs / 1000);
  const windowBucket = Math.floor(epochSec / DEBOUNCE_DELAY_SECONDS);
  return `sim-${batchId}-${windowBucket}`;
}

export async function scheduleDebouncedSimulation(
  batchId: string,
  tasksClient: CloudTasksClientLike,
  config: DebounceConfig,
  nowMs: number = Date.now(),
): Promise<DebounceResult> {
  const epochSec = Math.floor(nowMs / 1000);
  const scheduleTimeSeconds = epochSec + DEBOUNCE_DELAY_SECONDS;
  const taskId = buildDeterministicTaskId(batchId, nowMs);

  const parent = `projects/${config.projectId}/locations/${config.location}/queues/${config.queueId}`;
  const taskName = `${parent}/tasks/${taskId}`;
  const targetUrl = `${config.crewaiEngineUrl.replace(/\/+$/, "")}/simulate`;

  const payload = JSON.stringify({
    batch_id: batchId,
    trigger: "auto_bid_debounce",
  });

  const request: CloudTasksCreateRequest = {
    parent,
    task: {
      name: taskName,
      scheduleTime: { seconds: scheduleTimeSeconds },
      httpRequest: {
        httpMethod: "POST",
        url: targetUrl,
        headers: {
          "Content-Type": "application/json",
          ...(config.internalTasksSecret
            ? { "X-Internal-Tasks-Secret": config.internalTasksSecret }
            : {}),
        },
        body: Buffer.from(payload, "utf-8").toString("base64"),
        ...(config.serviceAccountEmail
          ? {
              oidcToken: {
                serviceAccountEmail: config.serviceAccountEmail,
                audience: config.crewaiEngineUrl.replace(/\/+$/, ""),
              },
            }
          : {}),
      },
    },
  };

  try {
    await tasksClient.createTask(request);
    return {
      status: "scheduled",
      taskId,
      taskName,
      scheduleTimeSeconds,
    };
  } catch (err: unknown) {
    const code = (err as { code?: number })?.code;
    const msg = (err as { message?: string })?.message ?? "";
    // gRPC code 6 == ALREADY_EXISTS (Cloud Tasks deduplicates identical task IDs)
    if (code === 6 || /already\s+exists/i.test(msg)) {
      return {
        status: "deduplicated",
        taskId,
        taskName,
        scheduleTimeSeconds,
      };
    }
    throw err;
  }
}
