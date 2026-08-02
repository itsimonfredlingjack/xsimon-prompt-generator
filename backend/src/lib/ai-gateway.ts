import { createOpenAICompatible } from "npm:@ai-sdk/openai-compatible@2.0.50";

// LM Studio exposes an OpenAI-compatible API at <host>/v1 (default http://localhost:1234/v1).
// `baseURL` should already include the /v1 suffix.
export function createLmStudioProvider(baseURL: string) {
  return createOpenAICompatible({
    name: "lm-studio",
    baseURL,
  });
}