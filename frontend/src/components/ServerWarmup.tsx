import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Loader2, RefreshCcw, ServerCog } from 'lucide-react';
import { API_BASE } from '../api/client';

export type ServerWarmupProps = {
  children: ReactNode;
  /** Wait between failed health checks. */
  retryMs?: number;
  /** Give up on one health request after this long and try again. */
  attemptTimeoutMs?: number;
  /** Show the full explanation only if the server has not answered by then (no flash when it is awake). */
  showAfterMs?: number;
  /** After this long, say the wake-up is taking longer than usual. */
  slowAfterMs?: number;
  /** Once healthy, start the server's one tiny background solve (POST /api/health/warm). */
  warmSolver?: boolean;
};

/** Fire-and-forget: the server runs one tiny CP-SAT solve in the background (once per process). */
function warmSolver(): void {
  void fetch(`${API_BASE}/health/warm`, { method: 'POST', cache: 'no-store' }).catch(() => undefined);
}

async function healthOk(timeoutMs: number): Promise<boolean> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(`${API_BASE}/health`, { signal: controller.signal, cache: 'no-store' });
    if (!resp.ok) return false;
    const body = (await resp.json().catch(() => null)) as { status?: string } | null;
    return body?.status === 'ok';
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
  }
}

/**
 * Holds the app back until GET /api/health answers.
 *
 * The demo API runs on a free Render instance that sleeps after about 15 minutes
 * without traffic; the first request then waits while it boots (and solves the demo
 * plans). Instead of a blank page or a wall of failed requests, this screen explains
 * the cold start and keeps retrying /api/health until the server is ready, then asks
 * the server to warm the solver with one tiny background solve.
 */
export function ServerWarmup({
  children,
  retryMs = 3000,
  attemptTimeoutMs = 15000,
  showAfterMs = 800,
  slowAfterMs = 120000,
  warmSolver: warm = true,
}: ServerWarmupProps) {
  const [ready, setReady] = useState(false);
  const [attempts, setAttempts] = useState(0);
  const [elapsedMs, setElapsedMs] = useState(0);
  const startedAt = useRef(0);
  const wake = useRef<(() => void) | null>(null);

  useEffect(() => {
    let cancelled = false;
    startedAt.current = Date.now();
    const tick = window.setInterval(() => setElapsedMs(Date.now() - startedAt.current), 250);

    const loop = async () => {
      while (!cancelled) {
        const ok = await healthOk(attemptTimeoutMs);
        if (cancelled) return;
        setAttempts((n) => n + 1);
        if (ok) {
          // Stop the elapsed-time ticker: once the app is open it would only cause re-renders.
          window.clearInterval(tick);
          setReady(true);
          // Warm the solver so the visitor's first Generate Plan does not pay for it.
          if (warm) warmSolver();
          return;
        }
        // Wait before the next try; "Retry now" cuts the wait short.
        await new Promise<void>((resolve) => {
          const timer = window.setTimeout(resolve, retryMs);
          wake.current = () => {
            window.clearTimeout(timer);
            resolve();
          };
        });
        wake.current = null;
      }
    };
    void loop();

    return () => {
      cancelled = true;
      window.clearInterval(tick);
      wake.current?.();
    };
  }, [retryMs, attemptTimeoutMs, warm]);

  if (ready) return <>{children}</>;

  // Server answered quickly enough that an explanation would only flash: show a quiet placeholder.
  if (elapsedMs < showAfterMs) {
    return <div className="warmup-shell" aria-busy="true" />;
  }

  const seconds = Math.floor(elapsedMs / 1000);
  const slow = elapsedMs >= slowAfterMs;

  return (
    <div className="warmup-shell" aria-busy="true">
      <section className="warmup-card" role="status" aria-live="polite">
        <div className="warmup-icon">
          <ServerCog size={28} />
        </div>
        <div className="brand-code">IBPS</div>
        <h1>Waking up the planning server</h1>
        <p>
          The live demo API runs on a free hosting plan that sleeps after about 15 minutes without visitors.
          The first visit starts it again, which usually takes 30 to 60 seconds (it also solves the demo plans
          on start-up).
        </p>
        <p>
          This page checks <span className="mono">/api/health</span> every few seconds and opens the app as soon as the
          server answers. You do not need to reload.
        </p>
        <div className="warmup-progress" aria-hidden="true">
          <span />
        </div>
        <div className="warmup-meta">
          <Loader2 size={14} className="spin" />
          <span>
            Waiting {seconds}s · {attempts} check{attempts === 1 ? '' : 's'} so far
          </span>
        </div>
        {slow && (
          <div className="alert-box warmup-slow">
            This is taking longer than usual. The server may be redeploying; it keeps retrying on its own.
          </div>
        )}
        <button type="button" className="secondary-action" onClick={() => wake.current?.()}>
          <RefreshCcw size={13} /> Check now
        </button>
      </section>
    </div>
  );
}
