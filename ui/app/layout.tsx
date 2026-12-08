import type { Metadata } from "next";
import "./globals.css";
import { Header } from "@/components/Header";
import { StatusProvider } from "@/components/StatusProvider";
import { ToastProvider } from "@/components/Toast";

export const metadata: Metadata = {
  title: "Market Data",
  description: "Fyers data collector: historical candles in Postgres, realtime ticks in Redis",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <StatusProvider>
          <ToastProvider>
            <Header />
            <main className="page">{children}</main>
          </ToastProvider>
        </StatusProvider>
      </body>
    </html>
  );
}
