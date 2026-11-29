/** @type {import('tailwindcss').Config} */

// High-visibility dark slate & crisp off-white ink scale.
// Every text shade (50..500) is tuned for >= 5:1 contrast on #12161f surfaces.
const neutral = {
  50: "#ffffff",
  100: "#f8fafc",
  200: "#e2e8f0",
  300: "#cbd5e1",
  400: "#94a3b8",
  500: "#78889e",
  600: "#424c5e",
  700: "#2d3544",
  800: "#1b222d",
  900: "#12161f",
  950: "#0a0d13",
};

const accent = {
  50: "#f0fdfa",
  100: "#ccfbf1",
  200: "#99f6e4",
  300: "#5eead4",
  400: "#2dd4bf",
  500: "#14b8a6",
  600: "#0d9488",
  700: "#0f766e",
  800: "#115e59",
  900: "#134e4a",
  950: "#072624",
};

export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        zinc: neutral,
        teal: accent,
        canvas: "var(--jm-canvas)",
        surface: "var(--jm-surface)",
        raised: "var(--jm-raised)",
        line: "var(--jm-line)",
        ink: "var(--jm-ink)",
        muted: "var(--jm-muted)",
        dim: "var(--jm-dim)",
      },
      fontFamily: {
        sans: [
          "General Sans",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "Segoe UI",
          "sans-serif",
        ],
        mono: [
          "Geist Mono",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "monospace",
        ],
      },
    },
  },
  plugins: [],
};
