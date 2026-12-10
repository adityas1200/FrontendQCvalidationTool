import "@testing-library/jest-dom";

// Dummy VITE_SUPABASE_* for collect are set in vitest.config.ts `test.env`
// (Vite replaces import.meta.env at transform time; runtime assignment is too late).

Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => {},
  }),
});
