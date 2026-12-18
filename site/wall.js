/* The Wall: the page. It reads /api/config (title, time zone, pages, screens), then /data.json every 20 s (counts:
   safe for any screen) and /detail.json (who and what: it answers only on the owner's own devices, see
   docs/privacy.md). It draws the pages the config lists. Nothing here is invented: a source that is not connected
   says so. When the server's page files change (a deploy), every open page reloads itself.

   Pages of your own: local/pages/<id>.js calls WALL.page('<id>', {render(w){ return html }}) (docs/customize.md). */
'use strict';
const WALL = window.WALL = {pages: {}, page(id, def) { this.pages[id] = def; if (ready) redraw(); }};
let ready = false;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const params = new URLSearchParams(location.search);
const SMALL = matchMedia('(max-width:700px),(max-height:500px) and (pointer:coarse)');
let CONF = null, D = null, DD = null, TZ = 'UTC', current = '', SITEV = '', lastSig = '';

/* ---------- building blocks (also given to local pages) ---------- */
const lead = (h, dek) => `<div class="lead"><h1>${h}</h1><p class="dek">${esc(dek)}</p></div>`;
const kick = (a, b) => `<p class="kick"><span>${esc(a)}</span>${b ? `<span>${esc(b)}</span>` : ''}</p>`;
const figs = a => `<div class="figs">${a.map(([n, u, t, c, cls]) => `<div class="fig${cls ? ' ' + cls : ''}"><div class="n">${esc(n)}${u ? `<small>${esc(u)}</small>` : ''}</div><div class="t">${esc(t)}</div>${c ? `<div class="c">${esc(c)}</div>` : ''}</div>`).join('')}</div>`;
const notes = a => `<div class="notes">${a.map(([b, t]) => `<div class="note"><b>${esc(b)}</b><span>${esc(t)}</span></div>`).join('')}</div>`;
const rows = a => `<div class="rows">${a.map(([h, s, v, cls]) => `<div class="row"><span class="h">${esc(h)}</span><span class="s">${esc(s)}</span><span class="v ${cls || ''}">${esc(v)}</span></div>`).join('')}</div>`;
const spark = (v, label) => {
  const p = v.map((n, i) => [i, n]).filter(([, n]) => typeof n === 'number');
  if (p.length < 2) return '<p class="dek">Collecting; the line fills in over a few minutes.</p>';
  const w = 600, h = 70, mx = Math.max(...p.map(x => x[1])), mn = Math.min(...p.map(x => x[1])), N = v.length - 1;
  const x = i => i * w / N, y = n => h - 4 - (n - mn) / (mx - mn || 1) * (h - 8);
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" style="height:${h}px" role="img" aria-label="${esc(label)}"><path class="ln" d="${p.map(([i, n], k) => (k ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(n).toFixed(1)).join(' ')}"/></svg>`;
};
const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;

/* ---------- time, in the wall's zone ---------- */
const dkey = ms => new Intl.DateTimeFormat('en-CA', {timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit'}).format(ms);
const addDay = (k, n) => { const [y, m, d] = k.split('-').map(Number); return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10); };
const dayName = (k, o = {weekday: 'long', month: 'short', day: 'numeric'}) => new Date(k + 'T12:00:00Z').toLocaleDateString('en-US', {...o, timeZone: 'UTC'});
const hm = iso => new Date(iso).toLocaleTimeString('en-US', {hour: '2-digit', minute: '2-digit', hour12: false, timeZone: TZ});
const dur = ms => { const m = Math.max(1, Math.round(ms / 60000)); if (m < 60) return m + ' min'; if (m < 1440) { const h = Math.floor(m / 60), r = m % 60; return h + ' h' + (r ? ' ' + r + ' min' : ''); } const d = Math.round(m / 1440); return plural(d, 'day'); };
const ago = iso => { if (!iso) return ''; const m = (Date.now() - Date.parse(iso)) / 60000; return m < 1.5 ? 'just now' : m < 90 ? Math.round(m) + ' min ago' : m < 2880 ? Math.round(m / 60) + ' h ago' : Math.round(m / 1440) + ' days ago'; };

/* ---------- data helpers ---------- */
const owner = () => !!(DD && DD.detail);
const byType = t => D ? Object.entries(D.connectors).filter(([, c]) => c.type === t).map(([id, c]) => ({id, ...c})) : [];
const det = id => (DD && DD.connectors && DD.connectors[id]) || null;
// one mark per calendar or mailbox name, the same on every page
const MARKS = new Map();
const mark = name => { if (!MARKS.has(name)) MARKS.set(name, 'm' + (MARKS.size % 6)); return `<span class="cm"><i class="${MARKS.get(name)}"></i>${esc(name)}</span>`; };
const privNote = (what) => owner() ? `${what[0]} show here because this is one of your own devices. Shared screens show only ${what[1]}.` : `This screen shows ${what[1]}, never ${what[2]}. Details show only on the owner's own devices.`;

/* ---------- Calendar ---------- */
function calView() {
  const cs = byType('ics_calendar'); if (!cs.length) return null;
  const events = [], sources = []; let at = null;
  for (const c of cs) {
    const v = (det(c.id) && det(c.id).events) ? det(c.id) : c.counts; if (!v) continue;
    events.push(...v.events); sources.push(...v.sources); at = v.at;
  }
  if (!sources.length && cs.every(c => !c.counts)) return {waiting: true};
  return {events, sources, at};
}
const onDay = (e, k) => e.sd <= k && k <= e.ed;
const evTime = e => e.allDay ? 'all day' : `${hm(e.s)}–${hm(e.e)}`;
const evTitle = e => owner() && e.title ? esc(e.title) : e.free ? 'Free' : 'Busy';
const evSub = e => [e.allDay && e.ed > e.sd ? `to ${dayName(e.ed, {weekday: 'short', month: 'short', day: 'numeric'})}` : '', ...(owner() ? [e.loc, e.online] : [])].filter(Boolean).map(esc).join(' · ');
function evRow(e, now, withDay) {
  const s = Date.parse(e.s), en = Date.parse(e.e), past = !e.allDay && en <= now, cur = !e.allDay && s <= now && now < en, sub = evSub(e);
  return `<div class="ev${past ? ' past' : ''}${cur ? ' now' : ''}${e.allDay ? ' ad' : ''}${e.free ? ' free' : ''}"><span class="tm">${withDay && e.sd !== dkey(now) ? esc(dayName(e.sd, {weekday: 'short'})) + ' ' : ''}${esc(evTime(e))}</span><span class="x${owner() && e.title ? '' : ' b'}">${evTitle(e)}${e.conflict ? '<span class="cf">conflict</span>' : ''}${sub ? `<small>${sub}</small>` : ''}</span><span class="g">${e.cals.map(mark).join('')}</span></div>`;
}
const calNext = (c, now) => c.events.filter(e => !e.allDay && !e.free && Date.parse(e.e) > now).sort((a, b) => Date.parse(a.s) - Date.parse(b.s));
const sourcesLine = ss => ss.map(s => { const mk = mark(s.name);
  if (!s.connected) return `<span>${mk} not connected</span>`;
  if (s.ok) return `<span>${mk} updated ${esc(ago(s.at))}</span>`;
  return `<span class="bad">${mk} ${esc(s.error || 'not read yet')}${s.at ? ` · last read ${esc(ago(s.at))}` : ''}</span>`; }).join('');
function pCalendar() {
  const c = calView(), now = Date.now(), today = dkey(now);
  if (!c) return `<section>${lead('No calendar is set up.', 'Add an ics_calendar connector to local/wall.toml (see docs/connect-calendar.md).')}</section>`;
  if (c.waiting) return `<section>${lead('Waiting for the calendars.', 'The server reads them every few minutes.')}</section>`;
  const priv = privNote(['Titles', 'when you are busy', 'with what']);
  if (!c.sources.some(s => s.connected)) return `<section>${lead('The calendars are not connected yet. <i>Nothing here is invented.</i>', 'Load each calendar link with `wall connect` (docs/connect-calendar.md). ' + priv)}<div class="srcs">${sourcesLine(c.sources)}</div></section>`;
  const nx = calNext(c, now), n0 = nx[0];
  let head;
  if (!n0) head = 'Nothing on the calendars. <i>The coming days are free.</i>';
  else { const s = Date.parse(n0.s), on = s <= now;
    head = on ? `Now: ${owner() ? esc(n0.title) : 'busy'}, <i>until ${hm(n0.e)}.</i>` : `Next: ${owner() ? esc(n0.title) : 'busy at ' + hm(n0.s)}, <i>in ${dur(s - now)}.</i>`; }
  const nextBlock = n0 ? (() => { const s = Date.parse(n0.s), on = s <= now, then = on ? nx.find(e => Date.parse(e.s) > now) : null, sub = evSub(n0);
    return `<div class="nx"><div class="w">${on ? 'now' : 'in ' + esc(dur(s - now))}</div><div class="t${owner() ? '' : ' b'}">${evTitle(n0)}${n0.conflict ? '<span class="cf">conflict</span>' : ''}</div><div class="s">${esc(dkey(s) === today ? 'today' : dayName(dkey(s), {weekday: 'long'}))} · ${esc(evTime(n0))}${on ? ` · ends in ${esc(dur(Date.parse(n0.e) - now))}` : ''}${sub ? ' · ' + sub : ''} · ${n0.cals.map(mark).join('')}</div>${then ? `<div class="s">then ${esc(hm(then.s))} · ${owner() ? esc(then.title) : 'busy'} · ${then.cals.map(mark).join('')}</div>` : ''}</div>`; })()
    : `<div class="nx"><div class="w">free</div><div class="s">no meetings coming up</div></div>`;
  const sortDay = (a, b) => (b.allDay - a.allDay) || Date.parse(a.s) - Date.parse(b.s);
  const todays = c.events.filter(e => onDay(e, today)).sort(sortDay);
  const left = todays.filter(e => e.allDay || Date.parse(e.e) > now).length;
  const days = [1, 2, 3, 4, 5, 6, 7].map(i => { const k = addDay(today, i), ev = c.events.filter(e => onDay(e, k)).sort(sortDay), cf = ev.filter(e => e.conflict).length;
    return `<div class="cday"><h3><span>${esc(dayName(k))}</span><span>${ev.length ? `${plural(ev.length, 'event')}${cf ? ` · ${cf} in conflict` : ''}` : ''}</span></h3>${ev.length ? `<div>${ev.map(e => evRow(e, now)).join('')}</div>` : '<div class="none">nothing</div>'}</div>`; }).join('');
  const cfAll = c.events.filter(e => e.conflict && e.ed >= today).length;
  return `<section>${lead(head, `Read every few minutes from private calendar links. ${priv}${cfAll ? ` ${cfAll} events overlap across calendars.` : ''}`)}
  <div class="srcs">${sourcesLine(c.sources)}</div>
  <div class="cols"><div class="col">
   <div class="block">${kick('Next up', owner() ? '' : 'busy blocks only')}${nextBlock}</div>
   <div class="block">${kick('Today', `${dayName(today)} · ${left} left`)}${todays.length ? `<div>${todays.map(e => evRow(e, now)).join('')}</div>` : '<p class="dek">Nothing today.</p>'}</div></div>
  <div class="col">${kick('The next 7 days', '')}${days}</div></div></section>`;
}

/* ---------- Mail ---------- */
const MSEC = [['customer', 'customers', 'customer', 'Customers', 'customers who ask, need help or want to buy', 'customers'],
  ['opportunity', 'opportunities', 'opportunity', 'Opportunities', 'leads, partners, press', 'opportunities'],
  ['needs-you', 'need you', 'needs you', 'Needs you', 'people who ask something of you', 'needs'],
  ['waiting', 'waiting', 'waiting', 'Waiting', 'replies in what you started', 'waiting']];
const MQL = {newsletter: 'newsletter', receipt: 'receipt', automatic: 'notice', unsorted: 'not sorted'};
const mailWhen = iso => { const t = Date.parse(iso), k = dkey(t); return (k === dkey(Date.now()) ? '' : dayName(k, {weekday: 'short'}) + ' ') + hm(iso); };
const impSum = c => MSEC.reduce((a, [k]) => a + (c[k] || 0), 0) + (c.read || 0);
const impBreak = c => { const b = MSEC.filter(([k]) => c[k]).map(([k, p, one]) => `${c[k]} ${c[k] === 1 ? one : p}`); if (c.read) b.push(`${c.read} read`); return b.join(' · ') || 'nothing important'; };
const mailTo = x => x.to_guess ? 'bcc or list' : x.to ? 'to ' + x.to : '';
const mailRow = x => `<div class="ev${x.read || x.answered ? ' seen' : ''}"><span class="tm">${esc(mailWhen(x.at))}${x.answered ? '<small>answered</small>' : x.read ? '<small>read</small>' : ''}</span><span class="x">${esc(x.summary || x.subject || '(no subject)')}<span class="who">${esc(x.from || '')}${x.summary && x.subject ? ' · ' + esc(x.subject) : ''}</span></span><span class="g">${mark(x.account)}<span class="al">${esc(mailTo(x))}</span>${x.to_name ? `<span class="al nm">${esc(x.to_name)}</span>` : ''}</span></div>`;
const mailMini = x => `<div class="mn${x.read || x.answered ? ' seen' : ''}"><span class="tm">${esc(mailWhen(x.at))}</span><span class="l">${esc(x.label === 'fyi' ? (x.kind || 'fyi') : MQL[x.label] || x.label)}</span><span class="x"><b>${esc(x.from || '')}</b> · ${esc(x.subject || '(no subject)')}</span><span class="g">${esc(x.account)}</span></div>`;
const MOPEN = new Set();
const fold = (k, label, inner, cls) => `<details class="mfold${cls ? ' ' + cls : ''}" data-fold="${k}"${MOPEN.has(k) ? ' open' : ''}><summary>${esc(label)}</summary><div>${inner}</div></details>`;
const addrRows = (rs, name) => `<div class="rows">${rs.map(r => { const n = impSum(r.counts || {}); return `<div class="row ma"><span class="h">${name(r)}</span><span class="v${n ? '' : ' zero'}">${n}</span><span class="s">${esc(impBreak(r.counts || {}))}${r.other ? ` · ${r.other} other` : ''}</span></div>`; }).join('')}</div>`;
function mailView() {
  const ms = byType('mail'); if (!ms.length) return null;
  const v = {accounts: [], important: {customer: 0, opportunity: 0, 'needs-you': 0, waiting: 0, read: 0}, noise: 0, domains: [], hours: 48, at: null, model: false, ids: ms.map(m => m.id)};
  let any = false;
  for (const m of ms) { const c = m.counts; if (!c) continue; any = true;
    v.accounts.push(...c.accounts); v.noise += c.noise || 0; v.domains.push(...(c.domains || [])); v.hours = c.hours || 48; v.at = c.at; v.model = v.model || c.model;
    for (const k in v.important) v.important[k] += (c.important || {})[k] || 0; }
  return any ? v : {waiting: true};
}
function mailTrial(t) {
  const acc = Object.entries(t.accounts || {}); if (!acc.length) return '';
  const lb = l => `<span class="lb${l === 'needs-you' ? ' hot' : l === 'unsorted' ? ' dim' : ''}">${esc(l)}</span>`;
  return `<section>${lead(`Trial: ${acc.reduce((a, [, v]) => a + v.count, 0)} recent messages, sorted. <i>Not on the shared screens.</i>`, 'A check before going live: the newest messages of a mailbox, sorted the way the wall would. Each row says if a rule or the model chose the label, the kind of mail, and the address it came to. Only your own devices see this. Clear it with: wall mail-trial <connector> --clear')}
  ${acc.map(([n, v]) => `<div class="cday"><h3><span>${mark(n)}</span><span>${v.count} messages · ${esc(ago(v.at))}</span></h3>${v.rows.map(r => `<div class="ev${r.important === false ? ' seen' : ''}"><span class="tm">${lb(r.label)}${r.kind ? `<small>${esc(r.kind)}</small>` : ''}</span><span class="x">${esc(r.subject || '(no subject)')}<span class="who">${esc(r.from || '')}${r.summary ? ' · ' + esc(r.summary) : ''}</span></span><span class="g"><span class="cm">${esc(r.source)}</span><span class="al">${esc(mailTo(r))}</span>${r.to_name ? `<span class="al nm">${esc(r.to_name)}</span>` : ''}</span></div>`).join('')}</div>`).join('')}</section>`;
}
function pMail() {
  const m = mailView();
  if (!m) return `<section>${lead('No mailbox is set up.', 'Add a mail connector to local/wall.toml (see docs/connect-mail.md).')}</section>`;
  const dets = m.ids ? m.ids.map(det).filter(Boolean) : [];
  const trial = dets.map(d => d.trial ? mailTrial(d.trial) : '').join('');
  const priv = privNote(['Senders, subjects and addresses', 'how many', 'who or what']);
  if (m.waiting) return `<section>${lead('Waiting for the first mail round.', 'The wall reads each mailbox every few minutes, read-only. ' + priv)}</section>${trial}`;
  if (!m.accounts.some(a => a.connected)) return `<section>${lead('The mailboxes are not connected yet. <i>Nothing here is invented.</i>', 'Connect each mailbox once with `wall connect` (docs/connect-mail.md). ' + priv)}<div class="srcs">${sourcesLine(m.accounts)}</div></section>${trial}`;
  const I = m.important, hrs = m.hours, open = I.customer + I.opportunity + I['needs-you'];
  const bits = [[I.customer, 'customer', 'customers'], [I.opportunity, 'opportunity', 'opportunities'], [I['needs-you'], 'person', 'people']].filter(([n]) => n).map(([n, one, p]) => `${n} ${n === 1 ? one : p}`);
  const rest = `${I.waiting ? I.waiting + ' waiting · ' : ''}${plural(m.noise, 'other')} set aside, ${hrs} hours.`;
  const head = open ? `${plural(open, 'email')} need${open === 1 ? 's' : ''} you${bits.length > 1 || !I['needs-you'] ? ': ' + bits.join(', ') : ''}. <i>${rest}</i>` : `Nothing needs you. <i>${rest}</i>`;
  const dek = `Every mailbox, read-only, every few minutes: ${m.model ? 'customers and opportunities first, sorted by a local model' : 'mail from people first'}; newsletters, receipts and notices out of the way. ${priv}`;
  const secs = m.model ? MSEC : MSEC.filter(([k]) => k === 'needs-you');
  const hot = secs.findIndex(([k]) => I[k]);
  const fg = `<div class="figs">${secs.map(([k, p, one], i) => `<div class="fig${i === hot ? ' inv' : ''}${I[k] ? '' : ' zero'}"><div class="n">${I[k] || 0}</div><div class="t">${esc(I[k] === 1 ? one : p)}</div></div>`).join('')}${m.model ? '' : `<div class="fig zero"><div class="n">${m.noise}</div><div class="t">set aside</div></div>`}</div>`;
  const quiet = `<p class="mq">+ ${plural(m.noise, 'other message')}${I.read ? ` · ${I.read} important already read` : ''}</p>`;
  const byDom = m.domains.length ? `${kick('By address', `domains · last ${hrs} h`)}${addrRows(m.domains, d => esc(d.name))}` : '';
  let left, right;
  if (owner() && dets.length) {
    const pick = key => dets.flatMap(d => d[key] || []).sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
    left = secs.map(([k, , , title, sub, key]) => { const xs = pick(key); return `<div class="block">${kick(m.model ? title : 'From people', xs.length ? (m.model ? sub : 'everything that is not a newsletter, receipt or notice') : '')}${xs.length ? `<div>${xs.map(mailRow).join('')}</div>` : '<p class="mnone">None.</p>'}</div>`; }).join('');
    const q = pick('quiet'), qc = dets.reduce((a, d) => a + (d.quiet_count || 0), 0), fy = pick('fyi'), fc = dets.reduce((a, d) => a + (d.fyi_count || 0), 0);
    left += (qc || fc) ? `<div class="block">${qc ? fold('quiet', `${qc} newsletters, receipts and notices`, q.map(mailMini).join('') + (q.length < qc ? `<p class="mq">and ${qc - q.length} more</p>` : '')) : ''}${fc ? fold('fyi', `FYI from people: ${fc}`, fy.map(mailMini).join(''), 'sm') : ''}</div>` : '';
    const dg = dets.flatMap(d => d.digests || []), ad = dets.flatMap(d => d.addresses || []);
    right = (m.model ? `<div class="block">${kick('This morning', 'digest · the local model')}${dg.length ? dg.map(d => `<div class="dg"><span class="s">${mark(d.account)} · ${esc(dayName(d.day, {weekday: 'short', month: 'short', day: 'numeric'}))}</span><p>${esc(d.text)}</p></div>`).join('') : '<p class="dek">The first digest comes in the morning.</p>'}</div>` : '') +
      (ad.length ? `<div class="block">${kick('By address', `where it was sent · last ${hrs} h`)}${addrRows(ad, a => esc(a.guess ? a.name + ' (bcc or list)' : a.name) + (a.alias ? `<small>${esc(a.alias)}</small>` : ''))}</div>` : '');
  } else {
    left = byDom ? `<div class="block">${byDom}</div>` : '';
    right = `<div class="block">${kick('About this screen', '')}${notes([['private', 'Who wrote, what about and the full addresses show only on the owner\'s own devices. This screen shows only how many.'], ['important', 'Customers and opportunities first, then what needs you and what you wait on. Newsletters, receipts and notices are only counted.'], ['read-only', 'The wall only reads mail: it never sends, deletes, moves or marks anything read.']])}</div>`;
  }
  return `<section>${lead(head, dek)}<div class="srcs">${sourcesLine(m.accounts)}</div>${fg}${quiet}
  <div class="cols" style="margin-top:clamp(18px,2vw,30px)"><div class="col">${left}</div><div class="col">${right}</div></div></section>${trial}`;
}

/* ---------- Machines ---------- */
const gb = v => v == null ? '–' : v >= 1000 ? (v / 1000).toFixed(1) + ' TB' : v + ' GB';
const upt = s => s == null ? '' : s < 3600 ? Math.round(s / 60) + ' min' : s < 172800 ? Math.round(s / 3600) + ' h' : Math.round(s / 86400) + ' days';
function machineBlock(c) {
  const m = c.counts; if (!m) return `<div class="block">${kick(c.id, 'waiting')}<p class="dek">The first reading comes in a few seconds.</p></div>`;
  const hot = m.temp != null && m.temp >= m.hot;
  const disks = Object.entries(m.disks || {});
  const bars = disks.length ? `<div class="bars">${disks.map(([n, d]) => d ? `<div class="bar"><span>${esc(n)}</span><span class="w"><span class="${d.free / d.total < .1 ? 'hot' : ''}" style="width:${Math.round((1 - d.free / (d.total || 1)) * 100)}%"></span></span><span class="n">${esc(gb(d.free))} free</span></div>` : `<div class="bar"><span>${esc(n)}</span><span class="w"></span><span class="n">not found</span></div>`).join('')}</div>` : '';
  const hist = m.hist || [];
  return `<div class="block">${kick(m.label || c.id, m.uptime != null ? 'up ' + upt(m.uptime) : '')}
   ${figs([[m.temp ?? '–', m.temp != null ? '°C' : '', 'CPU temperature', hot ? 'hot' : '', hot ? 'inv' : ''], [m.cpu != null ? Math.round(m.cpu) : '–', m.cpu != null ? '%' : '', 'CPU in use'], [m.load != null ? m.load.toFixed(2) : '–', '', `load · ${m.cores || '?'} cores`], [m.memFree != null ? m.memFree : '–', m.memTotal ? 'of ' + m.memTotal + ' GB' : '', 'memory free']])}
   ${bars ? `<div class="block">${kick('Disks', '')}${bars}</div>` : ''}
   <div class="block">${kick('The last half hour', hist.some(h => h[1] != null) ? 'CPU temperature' : 'load')}${spark(hist.map(h => h[1] != null ? h[1] : h[3]), 'recent readings')}</div></div>`;
}
function pMachines() {
  const ms = byType('machine_stats');
  if (!ms.length) return `<section>${lead('No machine is watched.', 'Add a machine_stats connector to local/wall.toml.')}</section>`;
  const temps = ms.map(c => c.counts && c.counts.temp).filter(t => t != null), hot = ms.filter(c => c.counts && c.counts.temp != null && c.counts.temp >= c.counts.hot);
  const head = hot.length ? `${esc(hot[0].counts.label)} runs hot: <i>${hot[0].counts.temp} °C.</i>` : temps.length ? `All quiet. <i>The CPU is at ${Math.max(...temps)} °C.</i>` : 'All quiet.';
  return `<section>${lead(head, 'Read from the machine itself every 20 seconds. Numbers only, so every screen may show them.')}<div class="cols"><div class="col">${ms.map(machineBlock).join('')}</div><div class="col"></div></div></section>`;
}

/* ---------- Main: one look at everything ---------- */
function pMain() {
  const now = Date.now(), today = dkey(now), c = calView(), m = mailView(), ms = byType('machine_stats');
  const nx = c && !c.waiting ? calNext(c, now) : [], n0 = nx[0];
  const todays = c && !c.waiting ? c.events.filter(e => onDay(e, today) && (e.allDay || Date.parse(e.e) > now)).sort((a, b) => (b.allDay - a.allDay) || Date.parse(a.s) - Date.parse(b.s)) : [];
  const I = m && !m.waiting ? m.important : null, open = I ? I.customer + I.opportunity + I['needs-you'] : 0;
  const parts = [];
  if (n0) parts.push(Date.parse(n0.s) <= now ? `Busy until ${hm(n0.e)}` : `Next ${owner() ? esc(n0.title) + ' ' : ''}in ${dur(Date.parse(n0.s) - now)}`);
  if (I) parts.push(open ? `${plural(open, 'email')} need${open === 1 ? 's' : ''} you` : 'no email needs you');
  const head = parts.length ? parts.join('. ') + '.' : 'A quiet day.';
  const f = [];
  if (c && !c.waiting) f.push([n0 ? (Date.parse(n0.s) <= now ? 'now' : dur(Date.parse(n0.s) - now)) : 'free', '', n0 ? 'until the next event' : 'no events coming', '', '']);
  if (c && !c.waiting) f.push([todays.length, '', 'left today']);
  if (I) f.push([open, '', 'emails need you', '', open ? 'inv' : 'zero'], [I.waiting, '', 'waiting on a reply', '', I.waiting ? '' : 'zero']);
  for (const x of ms) if (x.counts) f.push([x.counts.temp ?? (x.counts.load != null ? x.counts.load.toFixed(1) : '–'), x.counts.temp != null ? '°C' : '', x.counts.temp != null ? `${x.counts.label} CPU` : `${x.counts.label} load`]);
  const agenda = c && !c.waiting ? `<div class="block">${kick('Today', owner() ? dayName(today) : dayName(today) + ' · busy blocks only')}${todays.length ? `<div>${todays.slice(0, 8).map(e => evRow(e, now)).join('')}</div>` : '<p class="mnone">Nothing left today.</p>'}${pageLink('calendar', 'the whole week')}</div>` : '';
  let mailBlock = '';
  if (I) {
    const dets = m.ids.map(det).filter(Boolean);
    const top = owner() ? dets.flatMap(d => [...(d.customers || []), ...(d.opportunities || []), ...(d.needs || [])]).filter(x => !x.read && !x.answered).slice(0, 5) : [];
    mailBlock = `<div class="block">${kick('Mail', `${impBreak(I)} · ${m.noise} set aside`)}${owner() ? (top.length ? `<div>${top.map(mailRow).join('')}</div>` : '<p class="mnone">Nothing needs you.</p>') : rows(MSEC.filter(([k]) => m.model || k === 'needs-you').map(([k, p, , title]) => [m.model ? title : 'From people', '', String(I[k] || 0)]))}${pageLink('mail', 'all mail')}</div>`;
  }
  const machines = ms.filter(x => x.counts).map(x => [x.counts.label, `load ${x.counts.load != null ? x.counts.load.toFixed(2) : '–'} · ${x.counts.memFree ?? '–'} GB memory free`, x.counts.temp != null ? x.counts.temp + ' °C' : 'ok', x.counts.temp != null && x.counts.temp >= x.counts.hot ? 'bad' : '']);
  const status = Object.entries(D ? D.connectors : {}).filter(([, x]) => x.status.connected && !x.status.ok).map(([id, x]) => [id, x.status.error || 'not read yet', 'check', 'bad']);
  return `<section>${lead(head, owner() ? 'Everything at a glance. Details show because this is one of your own devices.' : 'Everything at a glance: how many and when, never who or what.')}${f.length ? figs(f) : ''}
  <div class="cols" style="margin-top:clamp(18px,2vw,30px)"><div class="col">${agenda}${mailBlock}</div><div class="col">${machines.length ? `<div class="block">${kick('Machines', '')}${rows(machines)}${pageLink('machines', 'details')}</div>` : ''}${status.length ? `<div class="block">${kick('Needs a look', '')}${rows(status)}</div>` : ''}</div></div></section>`;
}
const pageLink = (id, text) => CONF && CONF.pages.some(p => p.id === id) && !KIOSK ? `<p class="mq"><a class="quiet" href="#${id}">${esc(text)}</a></p>` : '';

/* ---------- pages, routing, kiosk ---------- */
const CORE = {main: pMain, calendar: pCalendar, mail: pMail, machines: pMachines};
const api = () => ({data: D, detail: DD, config: CONF, owner: owner(), esc, lead, kick, figs, notes, rows, spark, mark, plural, hm, dayName, dkey, ago});
function render(id) {
  if (CORE[id]) return CORE[id]();
  const p = WALL.pages[id];
  if (!p) return `<section>${lead('This page is loading.', `local/pages/${id}.js has not registered itself yet.`)}</section>`;
  try { return p.render(api()); } catch (e) { return `<section>${lead('This page has an error.', `local/pages/${id}.js: ${e.message}`)}</section>`; }
}
let KIOSK = null, PAGES = [];
function fit() { if (!KIOSK || SMALL.matches) { $('main').style.zoom = ''; return; } const m = $('main'); m.style.zoom = 1; const r = m.clientHeight / m.scrollHeight; if (r < 1) m.style.zoom = Math.max(.55, r * .98); }
function redraw() { if (!current) return; const y = scrollY; $('main').innerHTML = render(current); fit(); if (!KIOSK || SMALL.matches) scrollTo({top: y}); }
function go(id) {
  if (!PAGES.some(p => p.id === id)) id = PAGES[0].id;
  if (id === current) return; current = id;
  $('main').innerHTML = render(id); fit();
  for (const a of document.querySelectorAll('#nav a,#pgl a')) { if (a.getAttribute('href') === '#' + id) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); }
  $('pgn').textContent = PAGES.find(p => p.id === id).title;
  scrollTo({top: 0});
}
function menu(open) { $('pgl').hidden = !open; $('pgb').setAttribute('aria-expanded', open); }
async function getJSON(url) { const r = await fetch(url, {cache: 'no-store', credentials: 'same-origin'}); return r.ok ? r.json() : null; }
async function pull() {
  try {
    const d = await getJSON('/data.json'); if (!d || !d.ok) return;
    if (d.site) { if (SITEV && d.site !== SITEV) { location.reload(); return; } SITEV = d.site; }
    D = d;
    try { DD = await getJSON('/detail.json'); } catch (e) { DD = null; }
    const sig = JSON.stringify([d.connectors, DD && DD.connectors, Math.floor(Date.now() / 60000)]);
    $('foot-live').textContent = `live ${hm(d.at)}${owner() ? ' · details: this device' : ' · counts only'}`;
    if (sig !== lastSig) { lastSig = sig; redraw(); }
  } catch (e) { $('foot-live').textContent = 'the server is not answering'; }
}
function tick() { const d = new Date(); $('clock').textContent = d.toLocaleTimeString('en-US', {hour: '2-digit', minute: '2-digit', hour12: false, timeZone: TZ}); $('day').textContent = d.toLocaleDateString('en-US', {weekday: 'long', month: 'long', day: 'numeric', timeZone: TZ}); }
async function start() {
  CONF = await getJSON('/api/config');
  if (!CONF) { $('main').innerHTML = `<section>${lead('The wall cannot read its configuration.', 'Check the server: bin/wall status')}</section>`; return; }
  TZ = CONF.timezone || 'UTC'; document.title = CONF.title; $('title').textContent = CONF.title;
  const screen = params.get('screen');
  KIOSK = screen ? (CONF.screens.find(s => s.name === screen) || {name: screen, pages: CONF.pages.map(p => p.id), rotate_seconds: 120}) : null;
  PAGES = KIOSK ? CONF.pages.filter(p => KIOSK.pages.includes(p.id)) : CONF.pages;
  for (const p of PAGES.filter(p => p.local)) { const s = document.createElement('script'); s.src = `/local/pages/${encodeURIComponent(p.id)}.js`; document.body.appendChild(s); }
  $('nav').innerHTML = PAGES.map(p => `<a href="#${esc(p.id)}">${esc(p.title)}</a>`).join('');
  $('pgl').innerHTML = PAGES.map(p => `<a href="#${esc(p.id)}">${esc(p.title)}</a>`).join('');
  $('pgb').addEventListener('click', () => menu($('pgl').hidden));
  $('pgl').addEventListener('click', e => { if (e.target.closest('a')) menu(false); });
  $('main').addEventListener('toggle', e => { const k = e.target.dataset && e.target.dataset.fold; if (k) e.target.open ? MOPEN.add(k) : MOPEN.delete(k); }, true);
  addEventListener('resize', fit);
  tick(); setInterval(tick, 30000);
  ready = true;
  await pull(); setInterval(pull, 20000);
  if (KIOSK) {
    document.documentElement.classList.add('kiosk', 'idle');
    let idleT, pauseUntil = 0, i = 0, left = KIOSK.rotate_seconds;
    addEventListener('mousemove', () => { document.documentElement.classList.remove('idle'); clearTimeout(idleT); idleT = setTimeout(() => document.documentElement.classList.add('idle'), 4000); pauseUntil = Date.now() + 120000; });
    const show = j => { i = (j + PAGES.length) % PAGES.length; left = KIOSK.rotate_seconds; go(PAGES[i].id); };
    addEventListener('hashchange', () => { const j = PAGES.findIndex(p => p.id === location.hash.slice(1)); if (j >= 0) show(j); });
    show(0);
    if (KIOSK.rotate_seconds > 0 && PAGES.length > 1) setInterval(() => {
      if (SMALL.matches) return;
      if (Date.now() < pauseUntil) { $('modeline').textContent = 'paused while you use the mouse'; return; }
      left--; $('modeline').textContent = `next page in ${left} s`; if (left <= 0) show(i + 1);
    }, 1000);
  } else {
    addEventListener('hashchange', () => go(location.hash.slice(1)));
    go(location.hash.slice(1) || PAGES[0].id);
  }
}
start();
