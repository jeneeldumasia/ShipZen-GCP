// The page itself is a client component, which can't export metadata.
export const metadata = { title: "Invitations" };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
