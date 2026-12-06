// Inline SVG icons (original artwork, 18x18).
const s = (body) => `<svg viewBox="0 0 18 18" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.2">${body}</svg>`;

export const ICONS = {
  candles: s('<path d="M5 2v3M5 12v4M13 2v4M13 13v3"/><rect x="3.5" y="5" width="3" height="7" fill="currentColor"/><rect x="11.5" y="6" width="3" height="7"/>'),
  hollow: s('<path d="M5 2v3M5 12v4M13 2v4M13 13v3"/><rect x="3.5" y="5" width="3" height="7"/><rect x="11.5" y="6" width="3" height="7"/>'),
  bars: s('<path d="M5 3v12M3 6h2M5 12h2M13 2v12M11 5h2M13 10h2"/>'),
  heikin: s('<path d="M5 2v3M5 12v4M13 2v4M13 13v3"/><rect x="3.5" y="5" width="3" height="7" fill="currentColor"/><rect x="11.5" y="6" width="3" height="7" fill="currentColor" opacity=".5"/>'),
  line: s('<path d="M2 13l4-5 3 3 7-8"/>'),
  step: s('<path d="M2 13h4V8h3v3h3V4h4"/>'),
  area: s('<path d="M2 13l4-5 3 3 7-8v13H2z" fill="currentColor" fill-opacity=".25"/><path d="M2 13l4-5 3 3 7-8"/>'),
  baseline: s('<path d="M1 9h16" stroke-dasharray="2 2"/><path d="M2 12l4-6 3 5 4-8 3 4"/>'),
  renko: s('<rect x="2" y="10" width="4" height="4"/><rect x="6" y="6" width="4" height="4"/><rect x="10" y="2" width="4" height="4" fill="currentColor"/>'),
  linebreak: s('<rect x="2" y="9" width="4" height="6"/><rect x="7" y="4" width="4" height="5"/><rect x="12" y="6" width="4" height="7" fill="currentColor"/>'),
  info: s('<circle cx="9" cy="9" r="7"/><path d="M9 8v5M9 5.5v.5"/>'),
};
