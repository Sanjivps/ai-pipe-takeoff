/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** API root, default "/api" (proxied to the backend in dev). */
  readonly VITE_API_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
