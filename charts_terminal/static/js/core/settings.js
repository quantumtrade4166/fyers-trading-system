// Chart appearance settings — one object, persisted per user on the server (kind "settings").
import { api } from './api.js';
import { Emitter, debounce } from './util.js';

export const DARK = {
  theme: 'dark', bg: '#131722', text: '#b2b5be', grid: 'rgba(42,46,57,0.6)', border: '#2a2e39',
  crosshair: '#758696', up: '#089981', down: '#f23645', borderUp: '#089981', borderDown: '#f23645',
  wickUp: '#089981', wickDown: '#f23645', line: '#2962ff', volUp: 'rgba(8,153,129,0.45)',
  volDown: 'rgba(242,54,69,0.45)', watermarkColor: 'rgba(120,123,134,0.12)',
};
export const LIGHT = {
  theme: 'light', bg: '#ffffff', text: '#131722', grid: 'rgba(42,46,57,0.08)', border: '#e0e3eb',
  crosshair: '#9598a1', up: '#089981', down: '#f23645', borderUp: '#089981', borderDown: '#f23645',
  wickUp: '#089981', wickDown: '#f23645', line: '#2962ff', volUp: 'rgba(8,153,129,0.4)',
  volDown: 'rgba(242,54,69,0.4)', watermarkColor: 'rgba(19,23,34,0.07)',
};
export const DEFAULTS = {
  ...DARK, gridV: true, gridH: true, crosshairMagnet: false, showVolume: true, watermark: true,
  barSpacing: 7, rightOffset: 8, renkoBox: 0, sessionBreaks: false, sessionBreakColor: 'rgba(120,123,134,0.55)',
  bgType: 'solid', bg2: '#1e222d', fontSize: 11, gridStyle: 0, crosshairStyle: 3,
  scaleTop: 8, scaleBottom: 8, lastValue: true, priceLine: true, borderVisible: true, wickVisible: true,
  legendOHLC: true, legendChange: true, legendVol: true, legendInds: true,
};
/** Keys a theme switch replaces (colours only; layout options such as spacing are kept). */
export const THEME_KEYS = Object.keys(DARK);

class Settings {
  constructor() {
    this.events = new Emitter();
    this.v = { ...DEFAULTS };
    this._save = debounce(() => api.save('settings', 'chart', this.v).catch(() => {}), 600);
  }
  async load() {
    try { const b = await api.load('settings', 'chart'); if (b) this.v = { ...DEFAULTS, ...b }; } catch { /* offline */ }
    this.events.emit('change', this.v);
  }
  get() { return this.v; }
  set(patch) { Object.assign(this.v, patch); this._save(); this.events.emit('change', this.v); }
  setTheme(name) { this.set({ ...(name === 'light' ? LIGHT : DARK), bg2: name === 'light' ? '#f0f3fa' : '#1e222d' }); }
  replace(v) { this.v = { ...DEFAULTS, ...v }; this._save(); this.events.emit('change', this.v); }
  reset() { this.v = { ...DEFAULTS }; this._save(); this.events.emit('change', this.v); }
}

export const settings = new Settings();
