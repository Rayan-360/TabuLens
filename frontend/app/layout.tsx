import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "TabuLens",
  description: "Reads financial tables, checks the totals it can, and shows what still needs a person.",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#000000" },
  ],
};

// Runs before the first paint, so a saved theme never flashes the wrong colours. The keys
// must match THEME_KEY and STYLE_KEY in components.tsx. With nothing saved, the colours
// are Mono, and light or dark follows the system.
const setTheme = `try{var t=localStorage.getItem("tabulens-theme");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t;if(localStorage.getItem("tabulens-style")==="slate")document.documentElement.dataset.style="slate"}catch(e){}`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: setTheme }} /></head>
      <body>{children}</body>
    </html>
  );
}
