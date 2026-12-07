import localFont from "next/font/local";

/** Noon line faces, self-hosted (SIL OFL): Big Shoulders Display 800/900 for numbers and headlines, Hanken Grotesk for text, JetBrains Mono for codes. CSS variables feed --mx-font-* in ui/tokens.css. */
export const shoulders = localFont({
  src: [
    { path: "./_fonts/big-shoulders-display-latin-800-normal.woff2", weight: "800" },
    { path: "./_fonts/big-shoulders-display-latin-900-normal.woff2", weight: "900" },
  ],
  variable: "--font-shoulders",
  display: "swap",
});
export const hanken = localFont({ src: "./_fonts/hanken-grotesk-latin-wght-normal.woff2", weight: "400 700", variable: "--font-hanken", display: "swap" });
export const jbmono = localFont({ src: "./_fonts/JetBrainsMono-latin-wght.woff2", weight: "500", variable: "--font-jbmono", display: "swap", preload: false });
export const plexClass = `${shoulders.variable} ${hanken.variable} ${jbmono.variable}`;
