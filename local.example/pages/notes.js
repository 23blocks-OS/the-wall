/* An example page of your own. Copy it to local/pages/notes.js and add "notes" to `pages` in local/wall.toml.
   w gives you: w.data (counts from every connector), w.detail (owner only, or null), w.owner (true on your own
   devices), w.config, and the building blocks w.lead, w.kick, w.figs, w.rows, w.notes, w.spark, w.esc.
   Always escape text with w.esc(). Never put details on a shared screen: check w.owner first. */
WALL.page('notes', {
  render(w) {
    const outside = w.data && w.data.connectors.outside && w.data.connectors.outside.counts;
    const temp = outside && outside.celsius != null ? [[outside.celsius, '°C', outside.place]] : [];
    return `<section>${w.lead('House notes. <i>Bins go out on Tuesday.</i>', 'A page of your own, made from local/pages/notes.js.')}
      ${temp.length ? w.figs(temp) : ''}
      ${w.notes([['Tuesday', 'Bins out the night before.'], ['Friday', 'Library books are due.'], ['Monthly', 'Water the plants on the porch.']])}
    </section>`;
  }
});
