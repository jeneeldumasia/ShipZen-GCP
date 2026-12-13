import Link from "next/link";

/** "← Previous / Next →" links for a list shown one numbered page at a time
 *  (`?page=2`). The next link shows only when this page came back full. */
export function PageLinks({ basePath, page, hasMore, noun }: {
  basePath: string;
  page: number;
  hasMore: boolean;
  noun: string;
}) {
  if (page <= 1 && !hasMore) return null;
  const href = (n: number) => (n <= 1 ? basePath : `${basePath}?page=${n}`);
  return (
    <nav aria-label={`${noun} pages`} className="flex items-center justify-between py-3 text-xs">
      {page > 1 ? (
        <Link href={href(page - 1)} className="text-brand hover:text-brand-hover">← Newer {noun}</Link>
      ) : <span />}
      <span className="text-text-secondary">Page {page}</span>
      {hasMore ? (
        <Link href={href(page + 1)} className="text-brand hover:text-brand-hover">Older {noun} →</Link>
      ) : <span />}
    </nav>
  );
}
