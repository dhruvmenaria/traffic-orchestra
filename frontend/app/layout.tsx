import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import "./globals.css";

const inter = localFont({
  src: "./fonts/InterVariable.woff2",
  variable: "--font-inter",
  display: "swap",
  weight: "100 900",
});

export const metadata: Metadata = {
  title: "Traffic Orchestra",
  description: "Local traffic-video analysis: vehicle detection, tracking, line crossings and annotated exports.",
};

export const viewport: Viewport = {
  themeColor: "#0e1115",
  colorScheme: "dark",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${inter.variable} h-full antialiased`}>
      <body className="min-h-full bg-ink-950 text-ink-100 font-sans">{children}</body>
    </html>
  );
}
