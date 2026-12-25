import type { Metadata } from 'next';
import './style.css';
export const metadata: Metadata = { title: 'Dellivery NDR Rescue', description: 'Delivery exception operations console' };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
