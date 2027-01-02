import "./mfa.css";

/** The quiet zone every QR reader needs around the code, in modules (ISO/IEC 18004). */
const QUIET = 4;

/**
 * A QR code drawn from the module rows the API encodes (api/services/qr.py: "1" dark, "0" light), as one SVG path
 * with its quiet zone. Dark on light in both themes so authenticator apps read it; `label` names it for screen
 * readers, and the secret is always shown as text beside it for anyone who cannot scan.
 */
export function QrCode({ rows, label }: { rows: string[]; label: string }) {
  const size = rows.length + QUIET * 2;
  let d = "";
  rows.forEach((row, y) => {
    for (let x = 0; x < row.length; x++) if (row[x] === "1") d += `M${x + QUIET} ${y + QUIET}h1v1h-1z`;
  });
  return (
    <svg className="mx-qr" viewBox={`0 0 ${size} ${size}`} role="img" aria-label={label} shapeRendering="crispEdges">
      <rect className="mx-qr-bg" width={size} height={size} />
      <path className="mx-qr-fg" d={d} />
    </svg>
  );
}
