import type { Metadata, Viewport } from "next";
import { headers } from "next/headers";
import { plexClass } from "./fonts";
import { AuthProvider } from "@/lib/auth-provider";
import { Attribution } from "@/design/brand/Attribution";
import { Providers } from "@/lib/providers";
import { themeBootScript } from "@/lib/theme";
import brand from "../public/brand/brand.json";
import "@/ui/tokens.css";
import "./globals.css";

// IBM Plex Sans for words and figures, Plex Mono for SAP identifiers (app/fonts.ts), loaded once for every page. Self-hosted
// (app/_fonts, latin subset, SIL OFL 1.1) so builds and offline customer deployments never fetch from a font service.

export const metadata: Metadata = {
  metadataBase: new URL(process.env.NEXT_PUBLIC_SITE_URL ?? "http://localhost:3000"),
  title: { default: "Meridian", template: "%s – Meridian" },
  description: "SAP master-data quality, scored and routed to the people who fix it",
  manifest: "/manifest.webmanifest",
};

export const viewport: Viewport = {
  themeColor: brand.canvas,
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // proxy.ts mints one nonce per request; reading it makes every page render per request, which a nonce needs.
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    <AuthProvider>
      {/* Font variables sit on <html> for the global stylesheet and design/tokens.css. */}
      <html lang="en" suppressHydrationWarning className={plexClass}>
        <head>
          {/* Sets data-theme before first paint from the keys lib/preferences.ts writes, defaulting to DEFAULT_THEME (lib/theme.ts). */}
          <script
            nonce={nonce}
            dangerouslySetInnerHTML={{
              __html: themeBootScript(),
            }}
          />
        </head>
        <body className="flex min-h-dvh flex-col font-sans antialiased">
          <Providers>
            {children}
            <Attribution />
          </Providers>
        </body>
      </html>
    </AuthProvider>
  );
}
