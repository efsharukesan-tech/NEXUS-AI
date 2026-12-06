/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#0d1117",
        panel: "#151b23",
        line: "#242c37",
        accent: "#38bdf8",
      },
    },
  },
  plugins: [],
};
