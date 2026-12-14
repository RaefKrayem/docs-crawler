/** The app's mark alone: in the brand, and beside each answer on the Ask page. */
export function BrandMark({ size = 24 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path d="M4 5h16M4 12h10M4 19h16" />
      <circle cx="18" cy="12" r="2.5" />
    </svg>
  );
}

/** The app's mark and name, in the top bar and on the login page. */
export function Brand({ size = 24 }: { size?: number }) {
  return (
    <span className="brand">
      <BrandMark size={size} />
      docs-crawler
    </span>
  );
}
