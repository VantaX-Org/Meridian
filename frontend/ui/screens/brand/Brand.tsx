"use client";

import { Card, PageHeader } from "@/ui/kit";
import { Mark } from "@/ui/kit/Logo";
import { t } from "@/lib/v2/i18n";
import "./brand.css";

const SIZES = [16, 24, 32, 48, 96, 200];
const colours = () => [
  { sw: "--mx-panel", name: t("Ink"), use: t("Mark on light, text"), hex: "0E1726" },
  { sw: "--mx-mark-blue", name: t("Meridian blue"), use: t("Ready segment, primary action"), hex: "1F4FD8" },
  { sw: "--mx-on-panel", name: t("White"), use: t("Mark on dark"), hex: "FFFFFF" },
  { sw: "--mx-panel-blue", name: t("Meridian blue, dark"), use: t("Ready segment on dark"), hex: "7C9BF5" },
];
const files = () => [
  { file: "meridian-mark.svg", use: t("Mark on light") },
  { file: "meridian-mark-dark.svg", use: t("Mark on dark") },
  { file: "meridian-logo.svg", use: t("Lockup on light") },
  { file: "meridian-logo-dark.svg", use: t("Lockup on dark") },
  { file: "favicon.svg", use: t("Browser tab, follows the theme") },
];

function Row({ dark }: { dark?: boolean }) {
  return (
    <div className="mx-brand-stage" data-dark={dark ? "" : undefined}>
      <h2>{dark ? t("On dark") : t("On light")}</h2>
      <div className="mx-brand-sizes">
        {SIZES.map((s) => (
          <figure key={s}><Mark size={s} /><figcaption>{t("{n} px", { n: s })}</figcaption></figure>
        ))}
      </div>
      <div className="mx-brand-lockup"><Mark size={44} /><span>{t("Meridian")}</span></div>
    </div>
  );
}

/** The brand spec: the mark at every size, its construction, the favicon, the colours and the files in /brand/d. */
export function Brand() {
  return (
    <div className="mx-brand">
      <PageHeader crumbs={[{ label: t("Home"), href: "/" }, { label: t("Brand") }]} title={t("One disc, cut by one meridian.")} lead={t("The mark is a globe with a single line of longitude taken out of it. The ink side is the data as it stands. The blue side is what has crossed the line and is ready. Two flat shapes, no gradient, legible from 16 pixels to a wall.")} />
      <div className="mx-brand-pair">
        <Row />
        <Row dark />
      </div>
      <div className="mx-brand-grid">
        <Card title={t("Construction")}>
          <p className="mx-brand-note">{t("On a 32 unit grid. Disc radius 14, centred. Cut at x 19, gap 2.5, blue from x 21.5.")}</p>
          <svg viewBox="0 0 32 32" className="mx-brand-grid-art" role="img" aria-label={t("Construction grid of the mark")}>
            {Array.from({ length: 9 }, (_, i) => <g key={i} stroke="var(--mx-border)" strokeWidth="0.1"><line x1={i * 4} x2={i * 4} y1="0" y2="32" /><line y1={i * 4} y2={i * 4} x1="0" x2="32" /></g>)}
            <path d="M19 2.325A14 14 0 1 0 19 29.675Z" fill="var(--mx-mark-ink)" />
            <path d="M21.5 3.126A14 14 0 0 1 21.5 28.874Z" fill="var(--mx-mark-blue)" />
            <circle cx="16" cy="16" r="14" fill="none" stroke="var(--mx-bad)" strokeWidth="0.15" strokeDasharray="0.6 0.6" />
            {[19, 21.5].map((x) => <g key={x}><line x1={x} x2={x} y1="0" y2="32" stroke="var(--mx-bad)" strokeWidth="0.15" /><text x={x} y="31.4" fontSize="1.1" fill="var(--mx-bad)">{`x ${x}`}</text></g>)}
          </svg>
        </Card>
        <Card title={t("Favicon")}>
          <p className="mx-brand-note">{t("One SVG file. It switches to the dark colours when the browser theme is dark.")}</p>
          <div className="mx-brand-tab"><Mark size={16} /><span>{t("Home")}</span></div>
          <h3>{t("Clear space and minimum size")}</h3>
          <p className="mx-brand-note">{t("Keep a quarter of the mark's width clear on every side. Smallest use is 16 px. Below 24 px use the mark alone, never the lockup.")}</p>
        </Card>
        <Card title={t("Colours")}>
          <ul className="mx-brand-colours">
            {colours().map((c) => (
              <li key={c.hex}>
                <span className="mx-brand-sw" style={{ background: `var(${c.sw})` }} />
                <span><strong>{c.name}</strong><small>{c.use}</small></span>
                <code>{`#${c.hex}`}</code>
              </li>
            ))}
          </ul>
          <h3>{t("Do not")}</h3>
          <ul className="mx-brand-dont">
            <li>{t("Add a gradient, glow, shadow or outline.")}</li>
            <li>{t("Rotate the cut or move it off x 19.")}</li>
            <li>{t("Recolour the blue segment by score band.")}</li>
            <li>{t("Set the wordmark in any face but IBM Plex Sans 600.")}</li>
          </ul>
        </Card>
        <Card title={t("Files")}>
          <p className="mx-brand-note">{t("Delivered as SVG in the brand folder of the design hand-off.")}</p>
          <table className="mx-brand-files">
            <thead><tr><th scope="col">{t("File")}</th><th scope="col">{t("Use")}</th></tr></thead>
            <tbody>
              {files().map((f) => (
                <tr key={f.file}>
                  <td><a href={["", "brand", "d", f.file].join("/")} download title={t("Download {file}", { file: f.file })}><code>{f.file}</code></a></td>
                  <td>{f.use}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
    </div>
  );
}
