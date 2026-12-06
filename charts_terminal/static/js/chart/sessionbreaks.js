// Session breaks: a vertical dashed line before the first bar of each trading day (intraday charts).
export class SessionBreaks {
  constructor(pane) {
    this.pane = pane;
    this._views = [{ zOrder: () => 'bottom', renderer: () => ({ draw: (t) => t.useMediaCoordinateSpace(({ context, mediaSize }) => this.draw(context, mediaSize)) }) }];
  }
  attached({ requestUpdate }) { this.requestUpdate = requestUpdate; }
  detached() { this.requestUpdate = null; }
  updateAllViews() {}
  paneViews() { return this._views; }

  draw(ctx, size) {
    const p = this.pane, s = p.settings.get();
    if (!s.sessionBreaks || !(p.tf.kind === 'm' || p.tf.kind === 's') || !p.points.length) return;
    const ts = p.chart.timeScale();
    const r = ts.getVisibleLogicalRange();
    if (!r) return;
    const pts = p.points;
    const i0 = Math.max(1, Math.floor(r.from)), i1 = Math.min(pts.length - 1, Math.ceil(r.to));
    const bs = ts.options().barSpacing;
    ctx.strokeStyle = s.sessionBreakColor; ctx.lineWidth = 1; ctx.setLineDash([4, 4]);
    ctx.beginPath();
    for (let i = i0; i <= i1; i++) {
      if (Math.floor(pts[i].time / 86400) === Math.floor(pts[i - 1].time / 86400)) continue;
      const x = ts.logicalToCoordinate(i);
      if (x === null) continue;
      const xx = Math.round(x - bs / 2) + 0.5;
      ctx.moveTo(xx, 0); ctx.lineTo(xx, size.height);
    }
    ctx.stroke(); ctx.setLineDash([]);
  }
}
