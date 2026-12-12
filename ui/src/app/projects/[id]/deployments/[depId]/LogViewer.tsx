"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { Terminal, X, Wifi, WifiOff, Loader2, Copy, Download, ArrowDown } from "lucide-react";
import { toast } from "sonner";
import { api, getWsBaseUrl, wsTicket } from "@/lib/api";

const ANSI_RE = /[\u001b\u009b][[()#;?]*(?:[0-9]{1,4}(?:;[0-9]{0,4})*)?[0-9A-ORZcf-nqry=><]/g;
const LIVE_STATES = new Set(["Queued", "Building"]);

interface Props {
  projectId: string;
  deploymentId: string;
  /** undefined when the build hasn't recorded yet (live-only mode) */
  buildId?: string;
  deploymentState: string;
}

export function LogViewer({ projectId, deploymentId, buildId, deploymentState }: Props) {
  const [open, setOpen] = useState(false);
  // lines is an array so we can append cheaply without re-scanning the full string
  const [lines, setLines] = useState<string[]>([]);
  const [status, setStatus] = useState<"idle" | "loading" | "live" | "done" | "error">("idle");
  const scrollRef = useRef<HTMLPreElement>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const isLive = LIVE_STATES.has(deploymentState);
  // Follow new output only while the reader is at the bottom: scrolling up to
  // read an error used to be undone by the next line.
  const [follow, setFollow] = useState(true);

  useEffect(() => {
    const el = scrollRef.current;
    if (el && follow) el.scrollTop = el.scrollHeight;
  }, [lines, follow]);

  const onScroll = useCallback(() => {
    const el = scrollRef.current;
    if (el) setFollow(el.scrollHeight - el.scrollTop - el.clientHeight < 40);
  }, []);

  // Cleanup WS on unmount
  useEffect(() => {
    return () => {
      wsRef.current?.close();
    };
  }, []);

  const startLiveStream = useCallback(() => {
    setStatus("live");
    setLines([]);

    const wsUrl = getWsBaseUrl();
    const ws = new WebSocket(
      `${wsUrl}/ws/projects/${projectId}/deployments/${deploymentId}/logs`
    );
    wsRef.current = ws;

    // Authenticate with a one-time ticket, never the token in the URL.
    ws.onopen = async () => {
      try {
        ws.send(JSON.stringify({ ticket: await wsTicket() }));
      } catch {
        setStatus("error");
        ws.close();
      }
    };

    ws.onmessage = (e) => {
      if (e.data === "ping") return; // keepalive, not build output
      const line = e.data.replace(ANSI_RE, "");
      setLines((prev) => [...prev, line]);
    };

    ws.onerror = () => {
      setLines((prev) => [...prev, "\n[connection error — logs may be incomplete]"]);
      setStatus("error");
    };

    ws.onclose = () => {
      // Build finished — transition to done so we know the stream ended
      setStatus((s) => (s === "live" ? "done" : s));
    };
  }, [projectId, deploymentId]);

  const loadStaticLogs = useCallback(() => {
    if (!buildId) {
      setLines(["[no build record yet]"]);
      setStatus("done");
      return;
    }

    setStatus("loading");
    setLines([]);
    setFollow(true); // a finished build's log opens at its end, where errors are

    api.builds
      .logs(projectId, deploymentId, buildId)
      .then((text) => {
        const clean = text.replace(ANSI_RE, "");
        setLines(clean ? clean.split("\n") : ["[empty log]"]);
        setStatus("done");
      })
      .catch((err: Error) => {
        // Stored logs are deleted after 30 days.
        setLines([err.message.endsWith("404") ? "[this build's log is no longer kept]" : `[error loading logs: ${err.message}]`]);
        setStatus("error");
      });
  }, [projectId, deploymentId, buildId]);

  // When the panel opens, choose live vs static
  const handleOpen = useCallback(() => {
    setOpen(true);
    if (isLive) {
      startLiveStream();
    } else {
      loadStaticLogs();
    }
  }, [isLive, startLiveStream, loadStaticLogs]);

  const handleClose = useCallback(() => {
    setOpen(false);
    wsRef.current?.close();
    wsRef.current = null;
    setStatus("idle");
    setLines([]);
    setFollow(true);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") handleClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, handleClose]);

  // If deployment transitions out of live states while panel is open, switch to static
  useEffect(() => {
    if (open && !isLive && status === "live") {
      wsRef.current?.close();
      wsRef.current = null;
      // Give the WS onclose a tick, then load final logs from S3
      setTimeout(loadStaticLogs, 500);
    }
  }, [open, isLive, status, loadStaticLogs]);

  const logText = lines.join("\n");
  const isEmpty = lines.length === 0;
  // Only real output: not the placeholders such as "[empty log]".
  const hasOutput = !isEmpty && !(lines.length === 1 && /^\[.*\]$/.test(lines[0]));

  const copyLog = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(logText);
      toast.success("Build log copied");
    } catch {
      toast.error("Couldn't copy: your browser blocked the clipboard");
    }
  }, [logText]);

  const downloadLog = useCallback(() => {
    const url = URL.createObjectURL(new Blob([logText + "\n"], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `build-${(buildId ?? deploymentId).slice(0, 8)}.log`;
    a.click();
    URL.revokeObjectURL(url);
  }, [logText, buildId, deploymentId]);

  return (
    <>
      <button
        onClick={handleOpen}
        className="text-xs text-brand hover:underline flex items-center gap-1"
      >
        <Terminal size={12} />
        {isLive ? "Live logs" : "View build log"}
      </button>

      {open && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-black/50 backdrop-blur-sm"
          onClick={(e) => { if (e.target === e.currentTarget) handleClose(); }}
        >
          <div role="dialog" aria-modal="true" aria-label="Build logs" className="w-[800px] max-w-full bg-zinc-950 border-l border-zinc-800 shadow-2xl flex flex-col animate-in slide-in-from-right duration-300">

            {/* Header */}
            <div className="flex items-center justify-between p-4 border-b border-zinc-800 bg-zinc-900/50 flex-shrink-0">
              <div className="flex items-center gap-2 text-zinc-100">
                <Terminal size={16} className="text-brand" />
                <h3 className="font-semibold text-sm font-mono">Build Logs</h3>

                {buildId && (
                  <span className="text-xs text-zinc-500 font-mono ml-1">
                    {buildId.slice(0, 8)}
                  </span>
                )}

                {/* Live / loading indicator */}
                {status === "live" && (
                  <span className="flex items-center gap-1 text-xs text-emerald-400 font-medium ml-2">
                    <Wifi size={11} className="animate-pulse" />
                    Live
                  </span>
                )}
                {status === "loading" && (
                  <span className="flex items-center gap-1 text-xs text-zinc-400 font-medium ml-2">
                    <Loader2 size={11} className="animate-spin" />
                    Loading…
                  </span>
                )}
                {status === "done" && (
                  <span className="flex items-center gap-1 text-xs text-zinc-500 font-medium ml-2">
                    <WifiOff size={11} />
                    Ended
                  </span>
                )}
                {status === "error" && (
                  <span className="text-xs text-red-400 font-medium ml-2">Error</span>
                )}
              </div>

              <div className="flex items-center gap-3">
                {hasOutput && (
                  <>
                    <button onClick={copyLog} aria-label="Copy the build log" title="Copy"
                      className="text-zinc-500 hover:text-white transition-colors">
                      <Copy size={15} />
                    </button>
                    <button onClick={downloadLog} aria-label="Download the build log" title="Download"
                      className="text-zinc-500 hover:text-white transition-colors">
                      <Download size={15} />
                    </button>
                  </>
                )}
                <button
                  onClick={handleClose}
                  aria-label="Close logs"
                  className="text-zinc-500 hover:text-white transition-colors"
                >
                  <X size={18} />
                </button>
              </div>
            </div>

            {/* Log body */}
            <div className="flex-1 overflow-hidden relative">
              {status === "loading" && isEmpty ? (
                <div className="absolute inset-0 flex items-center justify-center text-zinc-500 font-mono text-sm">
                  <Loader2 size={16} className="animate-spin mr-2" />
                  Fetching logs…
                </div>
              ) : status === "live" && isEmpty ? (
                <div className="absolute inset-0 flex items-center justify-center text-emerald-500/70 font-mono text-sm">
                  <Wifi size={14} className="animate-pulse mr-2" />
                  Waiting for build output…
                </div>
              ) : (
                <pre
                  ref={scrollRef}
                  onScroll={onScroll}
                  className="h-full overflow-y-auto p-4 text-[11px] font-mono leading-relaxed text-zinc-300 whitespace-pre-wrap"
                >
                  {logText || "[no output]"}

                  {/* Blinking cursor while streaming */}
                  {status === "live" && (
                    <span className="inline-block w-2 h-3 bg-emerald-400 ml-0.5 animate-pulse align-text-bottom" />
                  )}
                </pre>
              )}
              {!follow && status === "live" && (
                <button
                  onClick={() => setFollow(true)}
                  className="absolute bottom-4 right-6 flex items-center gap-1 rounded-full bg-zinc-800 px-3 py-1.5 text-xs text-zinc-200 shadow hover:bg-zinc-700"
                >
                  <ArrowDown size={12} />
                  Follow new output
                </button>
              )}
            </div>

          </div>
        </div>
      )}
    </>
  );
}
