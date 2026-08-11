/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_FUNCTIONS_URL?: string;
  readonly VITE_API_URL?: string;
  readonly VITE_LLAMA_SERVER_MODEL?: string;
  readonly VITE_VOICE_ENABLED?: string;
  readonly VITE_STORAGE_WATCH_SECRET?: string;
  readonly VITE_PUBLIC_SITE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
