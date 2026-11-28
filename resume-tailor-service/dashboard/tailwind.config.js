/** @type {import('tailwindcss').Config} */

// Warm cotton-paper and charcoal-ink scale (Hallmark Coral, light mode).
// Remapping `zinc` and `teal` lets every existing component inherit the
// high-visibility warm light palette without rewriting hundreds of class names.
const neutral = {
  50: "#1e1b18",
  100: "#2a2622",
  200: "#3d3832",
  300: "#4e4840",
  400: "#5f584f",
  500: "#6e665c",
  600: "#b8b1a6",
  700: "#d4cec3",
  800: "#e5e0d7",
  900: "#efece6",
  950: "#f7f5f0",
};

const accent = {
  50: "#7a2211",
  100: "#8f2a16",
  200: "#a8341d",
  300: "#b83d25",
  400: "#c94a31",
  500: "#d65b42",
  600: "#b83d25",
  700: "#a8341d",
  800: "#e8b4a8",
  900: "#f7dcd6",
  950: "#fdf2ef",
};

export default {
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
