// Display only. All instants, including chart category keys, stay in UTC.
const MarketTime = (() => {
  const zones = new Set([
    'Asia/Shanghai', 'Asia/Tokyo', 'America/New_York',
    'America/Los_Angeles', 'Europe/London', 'UTC'
  ]);
  const defaults = {zh: 'Asia/Shanghai', 'zh-Hant': 'Asia/Shanghai', ja: 'Asia/Tokyo', en: 'America/New_York'};
  const choice = value => zones.has(value) ? value : 'auto';
  const resolve = (lang, value) => zones.has(value) ? value : defaults[lang] || defaults.zh;

  function formatter(lang, timeZone) {
    const dt = new Intl.DateTimeFormat(lang, {
      timeZone, calendar: 'gregory', numberingSystem: 'latn', hourCycle: 'h23',
      year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit',
      minute: '2-digit', second: '2-digit', timeZoneName: 'shortOffset'
    });
    return (ms, precision = 'minute') => {
      if (!Number.isFinite(ms)) return '—';
      const p = Object.fromEntries(dt.formatToParts(ms).map(part => [part.type, part.value]));
      const date = p.year + '-' + p.month + '-' + p.day;
      const hm = p.hour + ':' + p.minute;
      const hms = hm + ':' + p.second;
      switch (precision) {
        case 'date': return date;
        case 'clock':
        case 'compact': return p.month + '/' + p.day + ' ' + hms;
        case 'short': return p.month + '-' + p.day + ' ' + hm;
        case 'second': return date + ' ' + hms;
        case 'tooltip': return date + ' ' + hm + ' ' + p.timeZoneName;
        default: return date + ' ' + hm;
      }
    };
  }

  // Old worker records contain text, not instants. Only parse the known timestamp
  // fields and keep raw JSON, stored reports and calendar dates untouched.
  function legacyTimes() {
    function instant(ms) {
      const el = document.createElement('time');
      el.dataset.utc = el.dateTime = new Date(ms).toISOString();
      el.dataset.precision = 'tooltip';
      return el;
    }
    for (const el of document.querySelectorAll('[data-research-cutoff]')) {
      const ms = Date.parse(el.textContent.trim().replace(' ', 'T') + ':00+08:00');
      if (Number.isFinite(ms)) el.replaceChildren(instant(ms));
    }
    const pattern = /(?:\d{4}-)?\d{2}-\d{2} \d{2}:\d{2} UTC\+8|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})|UTC\+8/g;
    for (const el of document.querySelectorAll('[data-delivery]')) {
      const sent = Date.parse(el.closest('.record').querySelector('[data-utc]').dataset.utc);
      const raw = el.textContent;
      const nodes = [];
      let start = 0;
      for (const match of raw.matchAll(pattern)) {
        const text = match[0];
        nodes.push(raw.slice(start, match.index));
        start = match.index + text.length;
        if (text === 'UTC+8') {
          const label = document.createElement('span');
          label.dataset.zoneLabel = '';
          nodes.push(label);
          continue;
        }
        const stamp = text.replace(' UTC+8', ':00+08:00').replace(' ', 'T');
        if (/^\d{2}-/.test(stamp)) {
          // A yearless heartbeat belongs to the most recent occurrence before delivery.
          const year = new Date(sent).getUTCFullYear();
          const dates = [year + 1, year, year - 1].map(y => Date.parse(y + '-' + stamp));
          const ms = dates.find(t => t <= sent);
          nodes.push(Number.isFinite(ms) ? instant(ms) : text);
        } else {
          const ms = Date.parse(stamp);
          nodes.push(Number.isFinite(ms) ? instant(ms) : text);
        }
      }
      if (start) el.replaceChildren(...nodes, raw.slice(start));
    }
  }

  if (typeof document === 'undefined') return {resolve, formatter};
  const picker = document.querySelector('#timezone');
  const lang = document.documentElement.lang;
  const clock = document.querySelector('[data-precision="clock"]');
  const start = performance.now();
  const epoch = clock ? Date.parse(clock.dataset.utc) : 0;
  let format;
  function tick() {
    if (clock) clock.textContent = format(epoch + performance.now() - start, 'clock');
  }
  function read() {
    try { return choice(localStorage.getItem('ms_tz')); }
    catch { return 'auto'; }
  }
  function apply(value) {
    const zone = resolve(lang, value);
    format = formatter(lang, zone);
    document.documentElement.dataset.tz = zone;
    picker.value = choice(value);
    const label = Array.from(picker.options).find(o => o.value === zone).text;
    picker.title = label;
    for (const el of document.querySelectorAll('[data-zone-label]')) el.textContent = label;
    for (const el of document.querySelectorAll('[data-utc]')) {
      if (el === clock) continue;
      const ms = Date.parse(el.dataset.utc);
      el.textContent = format(ms, el.dataset.precision);
      el.title = format(ms, 'tooltip') + ' · ' + el.dataset.utc;
    }
    tick();
    document.dispatchEvent(new Event('ms:timezonechange'));
  }
  if (picker) {
    legacyTimes();
    const auto = Array.from(picker.options).find(o => o.value === resolve(lang, 'auto'));
    picker.options[0].text += ' · ' + auto.text;
    apply(read());
    picker.disabled = false;
    picker.addEventListener('change', () => {
      const value = choice(picker.value);
      try {
        if (value === 'auto') localStorage.removeItem('ms_tz');
        else localStorage.setItem('ms_tz', value);
      } catch { /* Storage can be disabled. Still switch for this page. */ }
      apply(value);
    });
    window.addEventListener('storage', e => {
      if (e.key === 'ms_tz' || e.key === null) apply(read());
    });
    window.addEventListener('pageshow', e => { if (e.persisted) apply(read()); });
    if (clock) setInterval(tick, 1000);
  }
  return {format: (ms, precision) => format(ms, precision)};
})();
