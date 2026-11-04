/** The AskWheels mark (3a, "Gauge + Range Band"): a gauge whose teal segment is the price range. */
export function Mark({ size = 26, onDark = false }: { size?: number; onDark?: boolean }) {
  const ink = onDark ? "#ffffff" : "#121212";
  const accent = onDark ? "#2bb3a6" : "#0f766e";
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" fill="none" aria-hidden="true" focusable="false">
      <path d="M8 44 A24 24 0 0 1 56 44" stroke={ink} strokeWidth="5" />
      <path d="M40.21 21.45 A24 24 0 0 1 50.39 28.57" stroke={accent} strokeWidth="5" />
      <line x1="19.01" y1="36.5" x2="15.55" y2="34.5" stroke={ink} strokeWidth="3" />
      <line x1="24.5" y1="31.01" x2="22.5" y2="27.55" stroke={ink} strokeWidth="3" />
      <line x1="32" y1="29" x2="32" y2="25" stroke={ink} strokeWidth="3" />
      <line x1="44.99" y1="36.5" x2="48.45" y2="34.5" stroke={ink} strokeWidth="3" />
      <line x1="32" y1="44" x2="42.3" y2="29.3" stroke={accent} strokeWidth="4.5" strokeLinecap="round" />
      <circle cx="32" cy="44" r="5" fill={ink} />
    </svg>
  );
}

export function Logo() {
  return (
    <a className="logo" href="#/" aria-label="AskWheels, home">
      <Mark />
      <span>AskWheels</span>
    </a>
  );
}
