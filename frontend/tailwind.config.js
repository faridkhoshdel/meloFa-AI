/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx,ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        // پس‌زمینه و متن پایه طبق سیستم طراحی MeloFa
        base: {
          bg: "#09090b",      // zinc-950 مطلق
          surface: "#111114", // یک پله روشن‌تر برای حباب‌های ملوفا
          border: "#27272a",  // zinc-800 برای خطوط ظریف
          text: "#f4f4f5",    // zinc-100
          muted: "#71717a",   // zinc-500 برای متن‌های ثانویه
        },
        // تنها لکه‌ی رنگی UI: برای حباب کاربر و دکمه‌ی ارسال
        accent: {
          DEFAULT: "#6d5efc",
          hover: "#5b4ce0",
          soft: "#6d5efc1a",
        },
      },
      fontFamily: {
        sans: ["Inter", "Vazirmatn", "system-ui", "sans-serif"],
        fa: ["Vazirmatn", "Inter", "system-ui", "sans-serif"],
      },
      keyframes: {
        "bubble-in": {
          "0%": { opacity: "0", transform: "translateY(6px) scale(0.98)" },
          "100%": { opacity: "1", transform: "translateY(0) scale(1)" },
        },
        "fade-in": {
          "0%": { opacity: "0" },
          "100%": { opacity: "1" },
        },
        "dot-bounce": {
          "0%, 80%, 100%": { transform: "translateY(0)", opacity: "0.4" },
          "40%": { transform: "translateY(-3px)", opacity: "1" },
        },
      },
      animation: {
        "bubble-in": "bubble-in 220ms cubic-bezier(0.16, 1, 0.3, 1) both",
        "fade-in": "fade-in 300ms ease-out both",
        "dot-bounce": "dot-bounce 1.2s ease-in-out infinite",
      },
      borderRadius: {
        bubble: "1.15rem",
      },
    },
  },
  plugins: [],
};
