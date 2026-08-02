import { useCallback, useEffect, useRef, useState } from "react";
import { functionsUrl } from "@/lib/functions";

type State = "idle" | "recording" | "transcribing";

const MAX_MS = 60_000;

export function useVoiceInput(opts: {
  onTranscript: (text: string) => void;
  onError?: (message: string) => void;
  getAuthHeaders: () => Record<string, string> | Promise<Record<string, string>>;
}) {
  const [state, setState] = useState<State>("idle");
  const [elapsedMs, setElapsedMs] = useState(0);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const streamRef = useRef<MediaStream | null>(null);
  const startedAtRef = useRef<number>(0);
  const tickRef = useRef<number | null>(null);
  const cancelledRef = useRef(false);

  const cleanup = useCallback(() => {
    if (tickRef.current) {
      window.clearInterval(tickRef.current);
      tickRef.current = null;
    }
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    recorderRef.current = null;
    chunksRef.current = [];
  }, []);

  useEffect(() => () => cleanup(), [cleanup]);

  const start = useCallback(async () => {
    if (state !== "idle") return;
    cancelledRef.current = false;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : "audio/webm";
      const rec = new MediaRecorder(stream, { mimeType: mime });
      recorderRef.current = rec;
      chunksRef.current = [];
      rec.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      rec.onstop = async () => {
        const blob = new Blob(chunksRef.current, { type: rec.mimeType });
        cleanup();
        if (cancelledRef.current || blob.size === 0) {
          setState("idle");
          setElapsedMs(0);
          return;
        }
        setState("transcribing");
        try {
          const fd = new FormData();
          fd.append("file", blob, "audio.webm");
          const resp = await fetch(
            functionsUrl("transcribe"),
            {
              method: "POST",
              headers: await opts.getAuthHeaders(),
              body: fd,
            },
          );
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data?.error || `HTTP ${resp.status}`);
          if (data.text) opts.onTranscript(String(data.text).trim());
        } catch (err) {
          opts.onError?.((err as Error).message);
        } finally {
          setState("idle");
          setElapsedMs(0);
        }
      };
      rec.start();
      startedAtRef.current = Date.now();
      setState("recording");
      setElapsedMs(0);
      tickRef.current = window.setInterval(() => {
        const el = Date.now() - startedAtRef.current;
        setElapsedMs(el);
        if (el >= MAX_MS) {
          if (rec.state === "recording") rec.stop();
        }
      }, 100);
    } catch (err) {
      cleanup();
      setState("idle");
      opts.onError?.(
        (err as Error).name === "NotAllowedError"
          ? "Microphone access denied. Enable it in your browser settings."
          : (err as Error).message,
      );
    }
  }, [state, cleanup, opts]);

  const stop = useCallback(() => {
    const rec = recorderRef.current;
    if (rec && rec.state === "recording") {
      cancelledRef.current = false;
      rec.stop();
    }
  }, []);

  const cancel = useCallback(() => {
    const rec = recorderRef.current;
    if (rec && rec.state === "recording") {
      cancelledRef.current = true;
      rec.stop();
    }
  }, []);

  return { state, elapsedMs, start, stop, cancel };
}

export const isMediaRecorderSupported =
  typeof window !== "undefined" &&
  typeof window.MediaRecorder !== "undefined" &&
  !!navigator?.mediaDevices?.getUserMedia;
