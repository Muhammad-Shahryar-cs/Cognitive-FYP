import { useEffect, useState } from "react";

import { formatSeconds, utc } from "@/lib/agent-tone";

/** Elapsed time: ticks every second while running (client clock only, so no hydration
 * mismatch); a finished task shows its fixed duration. */
export function useElapsed(from: string, to: string | null, running: boolean): string {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    if (!running) return;
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0);
    const id = setInterval(tick, 1000);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, [running]);
  const start = utc(from);
  if (!running) return to ? formatSeconds(utc(to) - start) : "";
  return now === null ? "" : formatSeconds(now - start);
}
