import { useEffect } from "react";

import { recordSeenScan } from "../stores/scanStore";

interface ScanMessageProps {
  /** Job whose result this is; null for a launch error. */
  jobId: string | null;
  kind: "success" | "partial" | "error";
  text: string;
  /** Styles the message and its dismiss button together. */
  className: string;
  /** Omit to offer no dismiss button. */
  onDismiss?: (() => void) | undefined;
}

/** A scan's result line. Being rendered is what marks the result as seen. */
export function ScanMessage({
  jobId,
  kind,
  text,
  className,
  onDismiss,
}: ScanMessageProps) {
  useEffect(() => {
    if (jobId !== null) recordSeenScan(jobId);
  }, [jobId]);

  return (
    <div className={`flex items-center gap-2 ${className}`}>
      <p
        role={kind === "error" ? "alert" : "status"}
        aria-live={kind === "error" ? undefined : "polite"}
      >
        {text}
      </p>
      {onDismiss && (
        <button
          type="button"
          aria-label="Dismiss scan message"
          onClick={onDismiss}
          className="rounded px-1 leading-none focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
        >
          <span aria-hidden="true">&times;</span>
        </button>
      )}
    </div>
  );
}
