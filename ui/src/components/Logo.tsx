/** ShipZen's mark: an orange tile with a forward chevron and a baseline. */
export function Logo({ size = 28 }: { size?: number }) {
  return (
    <span
      className="inline-flex items-center justify-center rounded-lg bg-gradient-to-br from-orange-500 to-orange-600 text-white shadow-sm ring-1 ring-inset ring-white/20"
      style={{ width: size, height: size }}
      aria-hidden
    >
      <svg width={size * 0.55} height={size * 0.55} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
        <path d="M5 7l6 5-6 5" />
        <path d="M13 18h6" />
      </svg>
    </span>
  );
}
