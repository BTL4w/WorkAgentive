import type { Metadata, Viewport } from "next";
import { defaultLocale, isAppLocale } from "@/shared/i18n/config";
import { AppLocaleProvider } from "@/shared/i18n/locale-provider";
import { getMessages } from "@/shared/i18n/messages";

import "./globals.css";
import "./workspace.css";
import { AppProviders } from "./providers";

const configuredLocale = process.env.NEXT_PUBLIC_DEFAULT_LOCALE;
const locale = isAppLocale(configuredLocale) ? configuredLocale : defaultLocale;
const localeMessages = getMessages(locale);

const themeInitScript = `(function(){try{var t=localStorage.getItem('workagentive-theme');var v=(t==='light'||t==='dark')?t:'dark';document.documentElement.dataset.theme=v;document.documentElement.style.colorScheme=v;}catch(e){document.documentElement.dataset.theme='dark';document.documentElement.style.colorScheme='dark';}})();`;

export const metadata: Metadata = {
  title: localeMessages.metadata.title,
  description: localeMessages.metadata.description,
  manifest: "/site.webmanifest",
  icons: {
    icon: [
      { url: "/favicon.svg", type: "image/svg+xml" },
      { url: "/favicon.ico", sizes: "48x48" },
      { url: "/favicon-32.png", sizes: "32x32", type: "image/png" },
    ],
    apple: [{ url: "/apple-touch-icon.png", sizes: "180x180", type: "image/png" }],
  },
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: "#0B0C0F" },
    { media: "(prefers-color-scheme: light)", color: "#FFFFFF" },
  ],
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang={locale} data-theme="dark" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body>
        <AppLocaleProvider initialLocale={locale}>
          <AppProviders>{children}</AppProviders>
        </AppLocaleProvider>
      </body>
    </html>
  );
}
