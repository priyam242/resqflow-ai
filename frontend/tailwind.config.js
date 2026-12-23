/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        navy: "#0F172A",
        emeraldAccent: "#10B981",
        indigoAccent: "#6366F1",
      },
      fontFamily: {
        sans: [
          "Inter",
          '"Noto Sans Devanagari"',
          '"Noto Sans Tamil"',
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          '"Segoe UI"',
          "sans-serif",
        ],
      },
    },
  },
  plugins: [],
};
