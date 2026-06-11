/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#141a28",
        muted: "#697386",
        line: "#d9e0ea",
        panel: "#ffffff",
        wash: "#f5f7fb",
        brand: "#0f8f7e",
      },
      boxShadow: {
        panel: "0 18px 52px rgba(20, 26, 40, 0.08)",
        soft: "0 10px 26px rgba(20, 26, 40, 0.06)",
      },
    },
  },
  plugins: [],
};
