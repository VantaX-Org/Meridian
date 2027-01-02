import localFont from "next/font/local";

/** The faces DESIGN.md names, self-hosted (SIL OFL, app/_fonts/IBMPlex-OFL.txt): IBM Plex Sans 400, 500 and 600 for
 * the interface and its numerals, IBM Plex Mono for SAP identifiers only. CSS variables feed --mx-font-* in
 * ui/tokens.css and --m-font-* in design/tokens.css. */
export const plexSans = localFont({
  src: [
    { path: "./_fonts/IBMPlexSans-latin-400.woff2", weight: "400" },
    { path: "./_fonts/IBMPlexSans-latin-500.woff2", weight: "500" },
    { path: "./_fonts/IBMPlexSans-latin-600.woff2", weight: "600" },
  ],
  variable: "--font-plex-sans",
  display: "swap",
});
export const plexMono = localFont({ src: "./_fonts/IBMPlexMono-latin-400.woff2", weight: "400", variable: "--font-plex-mono", display: "swap", preload: false });
export const plexClass = `${plexSans.variable} ${plexMono.variable}`;
