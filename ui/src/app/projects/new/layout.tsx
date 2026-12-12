// The page itself is a client component, which can't export metadata.
export const metadata = { title: "New project" };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
