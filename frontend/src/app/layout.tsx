import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "ISP RADIUS Enterprise",
    template: "%s | ISP RADIUS Enterprise",
  },
  description: "Secure operator console for ISP RADIUS Enterprise.",
  robots: { index: false, follow: false },
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" data-theme="radiuslight">
      <body>{children}</body>
    </html>
  );
}
