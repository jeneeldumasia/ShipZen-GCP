"use client";

import { Check, Loader2, X } from "lucide-react";
import { cn } from "@/lib/cn";

import type { Deployment } from "@/lib/api";

type DeploymentState = Deployment["state"];

// The real pipeline: the worker builds, the controller starts the release.
// (A "Verifying" step was shown here, but nothing ever sets that state.)
const STATES = ["Queued", "Building", "Deploying", "Running"];

export function ProgressBar({ state }: { state: DeploymentState }) {
  const failed = state === "Failed";
  // Running and Superseded are finished: every step gets a check and nothing
  // spins. (Superseded means this release ran and a newer one replaced it;
  // it used to fall through to index 0 and show as "Queued".)
  const finished = state === "Running" || state === "Superseded";
  const currentIndex = STATES.indexOf(state === "Verifying" ? "Deploying" : state);
  const activeIndex = finished ? STATES.length : currentIndex === -1 ? 0 : currentIndex;

  return (
    <ol className="flex items-start" aria-label="Deployment progress">
      {STATES.map((step, index) => {
        // A failed deployment shows every step up to the last one as failed
        // there: we don't know which step it was on.
        const isFailedStep = failed && index === STATES.length - 1;
        const isCompleted = failed ? index < STATES.length - 1 : index < activeIndex;
        const isCurrent = !failed && index === activeIndex;
        const label = isFailedStep ? "Failed"
          : finished && index === STATES.length - 1 && state === "Superseded" ? "Replaced" : step;

        return (
          <li key={step} className="relative flex flex-1 flex-col items-center text-center">
            {index > 0 && (
              <span
                aria-hidden
                className={cn(
                  "absolute right-1/2 top-4 h-0.5 w-full -translate-y-1/2",
                  isCompleted || isCurrent || isFailedStep ? (isFailedStep ? "bg-red-500/60" : "bg-brand") : "bg-canvas-border",
                )}
              />
            )}
            <span
              className={cn(
                "relative z-10 flex h-8 w-8 items-center justify-center rounded-full border-2 text-xs font-semibold transition-colors",
                isFailedStep && "border-red-500 bg-red-500 text-white",
                !isFailedStep && isCompleted && "border-brand bg-brand text-white",
                isCurrent && "border-brand bg-canvas-card text-brand ring-4 ring-brand/15",
                !isFailedStep && !isCompleted && !isCurrent && "border-canvas-border bg-canvas-card text-text-muted",
              )}
            >
              {isFailedStep ? <X size={14} strokeWidth={3} />
                : isCompleted ? <Check size={14} strokeWidth={3} />
                : isCurrent ? <Loader2 size={14} className="animate-spin" />
                : index + 1}
            </span>
            <span className={cn(
              "mt-2 text-xs font-medium",
              isFailedStep ? "text-red-500" : isCurrent ? "text-text-primary" : isCompleted ? "text-text-secondary" : "text-text-muted",
            )}>
              {label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
