/// <reference types="vite/client" />

// Jawne typowanie zmiennych środowiskowych wstrzykiwanych przez Vite (brak użycia `any`).
interface ImportMetaEnv {
  readonly VITE_API_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
