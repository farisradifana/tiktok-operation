/**
 * Cost meter for the container: adds up its running time and prices it, so the Durable Object can stop it at the limit.
 *
 * Cloudflare has no hard spending limit for Containers, so the limit is enforced here. The price is the worst case:
 * CPU is billed on use, but counted as fully busy, and the plan's free allowance is ignored. The real charge is
 * therefore lower than the estimate. Network egress is not counted.
 */

/** Stop the container at this estimated cost, in USD. */
export const COST_LIMIT_USD = 2;
/** Rolling window. No monthly billing period is longer, so none can pass the limit whatever day it starts on. */
export const WINDOW_DAYS = 31;
/** How often a running container is metered. */
export const TICK_MS = 60 * 1000;

/**
 * Size of the container: index.ts starts it with this, and the price below follows it.
 * Streamlit, the Governance API and n8n share the memory. Cloudflare's metrics for December 2026 show about 0.9 GiB in
 * use and peaks near 1.5 GiB, so the `basic` type (1 GiB) is too small.
 */
export const INSTANCE = { vcpu: 0.5, memoryMib: 2048, diskMb: 4000 };
/** USD per second: https://developers.cloudflare.com/containers/platform/pricing/ (checked 2026-12-30). */
const PRICE = { vcpu: 0.00002, memoryGib: 0.0000025, diskGb: 0.00000007 };
export const USD_PER_SECOND =
  INSTANCE.vcpu * PRICE.vcpu +
  (INSTANCE.memoryMib / 1024) * PRICE.memoryGib +
  (INSTANCE.diskMb / 1000) * PRICE.diskGb;

const BUDGET_MS = (COST_LIMIT_USD / USD_PER_SECOND) * 1000;
/** Stop this much early: the container runs on until the next tick, and a tick can be late. */
const MARGIN_MS = 2 * TICK_MS;
/** Usage is kept per UTC day, and 31 days that start mid-day touch 32 of them. */
const COUNTED_DAYS = WINDOW_DAYS + 1;
const DAY_MS = 24 * 60 * 60 * 1000;
const DAYS_KEY = "meterDays";
const SINCE_KEY = "meterSince";

/** The part of the Durable Object's synchronous storage the meter needs. */
export interface MeterStore {
  get<T>(key: string): T | undefined;
  put<T>(key: string, value: T): void;
  delete(key: string): boolean;
}

/** Running milliseconds per UTC day number (days since 1970-01-01). */
type Days = Record<string, number>;

const dayOf = (now: number) => Math.floor(now / DAY_MS);

function usedMs(days: Days, today: number): number {
  let total = 0;
  for (const [day, ms] of Object.entries(days)) if (Number(day) > today - COUNTED_DAYS) total += ms;
  return total;
}

export class CostMeter {
  private readonly store: MeterStore;
  /** Longest time a container can keep running unnoticed after the last tick. */
  private readonly maxUnseenMs: number;

  constructor(store: MeterStore, maxUnseenMs: number) {
    this.store = store;
    this.maxUnseenMs = maxUnseenMs;
  }

  /** Start counting. Does nothing if the meter already runs. */
  start(now: number): void {
    if (this.store.get<number>(SINCE_KEY) === undefined) this.store.put(SINCE_KEY, now);
  }

  /** Charge the time since the last call. Stops counting when the container no longer runs. */
  settle(now: number, running: boolean): void {
    const since = this.store.get<number>(SINCE_KEY);
    if (since !== undefined) {
      const gap = Math.max(0, now - since);
      const today = dayOf(now);
      const days: Days = {};
      for (const [day, ms] of Object.entries(this.days())) if (Number(day) > today - COUNTED_DAYS) days[day] = ms;
      days[today] = (days[today] ?? 0) + (running ? gap : Math.min(gap, this.maxUnseenMs));
      this.store.put(DAYS_KEY, days);
    }
    if (running) this.store.put(SINCE_KEY, now);
    else this.store.delete(SINCE_KEY);
  }

  /** Estimated cost in the window, in USD, up to the last `settle`. */
  costUsd(now: number): number {
    return (usedMs(this.days(), dayOf(now)) / 1000) * USD_PER_SECOND;
  }

  limitReached(now: number): boolean {
    return usedMs(this.days(), dayOf(now)) + MARGIN_MS >= BUDGET_MS;
  }

  /** When enough old usage has left the window for the container to start again. */
  resumesAt(now: number): Date {
    const days = this.days();
    let day = dayOf(now);
    while (usedMs(days, day) + MARGIN_MS >= BUDGET_MS) day++;
    return new Date(Math.max(now, day * DAY_MS));
  }

  private days(): Days {
    return this.store.get<Days>(DAYS_KEY) ?? {};
  }
}
