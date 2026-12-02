import { useEffect, useRef, useState } from "react";

// Hold-to-confirm. The hold duration is a UX safeguard against accidental taps; the real
// authorization is the single-use server challenge bound to actor/version/hash/expiry sent on
// completion. An accessible explicit confirm button is always available as an equal alternative.
// Timer-based (not requestAnimationFrame) so it completes reliably on mobile and in background tabs.
export function HoldToConfirm({ holdMs, disabled, onConfirm }: {
  holdMs: number; disabled: boolean; onConfirm: (method: "hold" | "accessible") => void;
}) {
  const [progress, setProgress] = useState(0);
  const done = useRef<number | null>(null);
  const tick = useRef<number | null>(null);
  const start = useRef(0);
  const fired = useRef(false);

  function clear() {
    if (done.current) window.clearTimeout(done.current);
    if (tick.current) window.clearInterval(tick.current);
    done.current = tick.current = null;
  }
  useEffect(() => clear, []);

  function begin(e: React.PointerEvent) {
    if (disabled || done.current) return;
    e.preventDefault();
    try { (e.target as Element).setPointerCapture?.(e.pointerId); } catch { /* synthetic events */ }
    fired.current = false;
    start.current = Date.now();
    tick.current = window.setInterval(() => setProgress(Math.min(1, (Date.now() - start.current) / holdMs)), 50);
    done.current = window.setTimeout(() => {
      clear(); setProgress(0); fired.current = true; onConfirm("hold");
    }, holdMs);
  }
  function release() {
    if (!fired.current) { clear(); setProgress(0); }
  }

  return (
    <div className="confirm-group">
      <button
        className="hold-btn"
        disabled={disabled}
        aria-label={`Press and hold for ${(holdMs / 1000).toFixed(1)} seconds to authorize execution`}
        onPointerDown={begin}
        onPointerUp={release}
        onPointerCancel={release}
        onContextMenu={(e) => e.preventDefault()}
      >
        <span className="hold-fill" style={{ width: `${progress * 100}%` }} />
        <span className="hold-label">Hold to authorize</span>
      </button>
      <button className="accessible-confirm" disabled={disabled} onClick={() => onConfirm("accessible")}>
        Confirm (accessible)
      </button>
    </div>
  );
}
