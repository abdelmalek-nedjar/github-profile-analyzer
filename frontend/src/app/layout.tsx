import type { Metadata } from "next";
import { JetBrains_Mono, Source_Serif_4, Space_Grotesk } from "next/font/google";
import "streamdown/styles.css";
import "./globals.css";

// grotesk display over a serif body, the inverse of the usual pairing. mono is
// not decoration here -- it is the vernacular of the evidence being read.
const spaceGrotesk = Space_Grotesk({
  variable: "--font-space-grotesk",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
});

const sourceSerif = Source_Serif_4({
  variable: "--font-source-serif",
  subsets: ["latin"],
  weight: ["400", "600"],
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
  weight: ["400", "500"],
});

export const metadata: Metadata = {
  title: "RepoLens — Read someone's public work",
  description:
    "Turn a GitHub username into a reasoned read of the person, from public evidence only.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // the font variables sit on html because globals.css reads them from :root,
    // and a variable is not visible above the element that sets it
    <html
      lang="en"
      className={`${spaceGrotesk.variable} ${sourceSerif.variable} ${jetbrainsMono.variable}`}
    >
      <body className="antialiased">{children}</body>
    </html>
  );
}
