/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base URL of the API, e.g. https://carprice-api.onrender.com. Empty in dev (proxied). */
  readonly VITE_API_URL?: string;
}
