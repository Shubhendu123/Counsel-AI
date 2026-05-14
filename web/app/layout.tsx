import type { Metadata } from "next";
import { Source_Serif_4, Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const sourceSerif = Source_Serif_4({
  variable: "--font-serif",
  subsets: ["latin"],
  weight: ["400", "600"],
});

const inter = Inter({
  variable: "--font-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-mono",
  subsets: ["latin"],
  weight: ["400"],
});

export const metadata: Metadata = {
  title: "Counsel",
  description: "Legal knowledge, ready when you need it.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${sourceSerif.variable} ${inter.variable} ${jetbrainsMono.variable} h-full`}
    >
      <body className="min-h-full flex flex-col bg-canvas text-ink-primary font-sans antialiased">
        <header className="h-16 border-b border-line-hairline shrink-0">
          <div className="max-w-7xl mx-auto px-8 h-full flex items-center justify-between">
            <span
              className="font-serif text-sm tracking-[0.2em] uppercase select-none"
              style={{ fontVariantCaps: "small-caps" }}
            >
              Counsel
            </span>
            <nav className="flex items-center gap-8">
              {["Matters", "Library", "Trust", "Settings"].map((label) => (
                <a
                  key={label}
                  href="#"
                  className="text-xs uppercase tracking-wider text-ink-secondary hover:text-ink-primary transition-colors"
                >
                  {label}
                </a>
              ))}
            </nav>
          </div>
        </header>

        <main className="flex-1">{children}</main>

        <footer className="h-20 border-t border-line-hairline flex flex-col items-center justify-center px-8 shrink-0">
          <p className="text-xs text-ink-muted tracking-wide">
            Counsel &mdash; Legal Research Platform &copy; {new Date().getFullYear()}
          </p>
          <p className="text-xs text-ink-muted tracking-wide mt-0.5">
            Not legal advice. For informational purposes only.
          </p>
        </footer>
      </body>
    </html>
  );
}
