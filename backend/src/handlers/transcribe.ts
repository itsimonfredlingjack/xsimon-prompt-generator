import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, jsonResponse } from "../cors.ts";

export async function handleTranscribe(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders });
  }

  try {
    const auth = authenticateRequest(req);
    if (!auth.ok) return unauthorizedResponse(corsHeaders, auth.status, auth.error);

    const apiKey = Deno.env.get("OPENAI_API_KEY");
    if (!apiKey) {
      return jsonResponse({ error: "OPENAI_API_KEY is not configured" }, 500);
    }

    const form = await req.formData();
    const file = form.get("file");
    if (!(file instanceof File)) {
      return jsonResponse({ error: "Missing 'file' field" }, 400);
    }
    if (file.size > 25 * 1024 * 1024) {
      return jsonResponse({ error: "Audio too large (max 25 MB)" }, 413);
    }

    const upstream = new FormData();
    upstream.append("file", file, file.name || "audio.webm");
    upstream.append("model", "gpt-4o-mini-transcribe");

    const resp = await fetch("https://api.openai.com/v1/audio/transcriptions", {
      method: "POST",
      headers: { Authorization: `Bearer ${apiKey}` },
      body: upstream,
    });

    if (!resp.ok) {
      const errText = await resp.text();
      console.error("OpenAI transcription error:", resp.status, errText.slice(0, 200));
      return jsonResponse({ error: `Transcription failed: ${resp.status}` }, 502);
    }

    const data = await resp.json();
    return jsonResponse({ text: data.text ?? "" });
  } catch (err) {
    console.error("transcribe error:", err);
    return jsonResponse({ error: (err as Error).message ?? "Unknown error" }, 500);
  }
}
