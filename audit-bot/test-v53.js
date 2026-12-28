// v53: advantage at entry, swipe preview, shorter home, audit fixes.
// Run: node audit-bot/test-v53.js
const fs = require('fs');
const path = require('path');
const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const sw = fs.readFileSync(path.join(root, 'sw.js'), 'utf8');
let pass = 0, fail = 0;
function ok(name, cond) { if (cond) { pass++; console.log('PASS', name); } else { fail++; console.log('FAIL', name); } }

// Advantage immediately at entry, in Ben's words: accessible info in Hebrew,
// comfortable, light, fun, swipe experience; not a recommendation.
ok('hero advantage line', html.includes('כל מה שקורה בעולם ומשפיע על המניות שלך — בעברית פשוטה, במקום אחד'));
ok('hero no running between sites', html.includes('במקום לרוץ בין אתרים באנגלית'));
ok('hero chips', ['בעברית פשוטה', 'מקור רשמי ותאריך על כל ידיעה', 'החלקה קלה וכיפית', 'שווה בדיקה, לא המלצת קנייה'].every(x => html.includes(x)));
ok('hero swipe CTA', html.includes('id="heroSwipe"') && html.includes('התחל להחליק בעדכונים'));
ok('hero assistant + claim visible', html.includes('id="heroAsk"') && html.includes('id="heroClaim"') && html.includes('בדוק טענה'));
ok('hero freshness honest', html.includes('id="heroFresh"') && html.includes('אין היום עדכון רשמי. העדכון האחרון מ־'));

// Characterization before shortage list for a new user.
ok('prefs before shortage list', html.indexOf('id="prefsBox"') < html.indexOf('1 · רשימת המחסורים'));
ok('prefs only once', (html.match(/id="prefsBox"/g) || []).length === 1);

// Swipe preview on home, tap opens fullscreen viewer, swipe down exits (viewer).
ok('swipe preview section', html.includes('החלק בין עדכוני העולם') && html.includes('id="swipePreview"'));
ok('swipe snap css', html.includes('scroll-snap-type:x mandatory') && html.includes('.swipe-card'));
ok('preview opens viewer', html.includes('window.__feedItems=window.__previewItems;openViewer'));
ok('no duplicate homeNews list', !html.includes('id="homeNews"'));

// Shorter home: secondary blocks collapsed.
ok('domains+economy collapsed', html.includes('<summary>כל התחומים והכלכלה</summary>'));
ok('big events collapsed', html.includes('<summary>אירועים גדולים ודיווחים קרובים</summary>'));
ok('method collapsed', html.includes('<summary>השיטה והדיוק: האם צדקנו?</summary>'));

// Economy numbers: unit + rounding, never bare.
const fmtSrc = [(()=>{const ls=html.split('\n');const i=ls.findIndex(x=>x.startsWith('function fmtEconValue'));return ls.slice(i,i+3)})().join('\n')];
ok('fmtEconValue exists', !!fmtSrc);
if (fmtSrc) {
  const fmt = (n, d = 0) => Number(n).toLocaleString('he-IL', { maximumFractionDigits: d, minimumFractionDigits: d });
  const fmtEconValue = eval('(' + fmtSrc[0].replace('function fmtEconValue', 'function') + ')');
  ok('rate shows %', fmtEconValue({ value: 4.14, unitHe: '%' }) === '4.14 %');
  ok('copper rounded with unit', fmtEconValue({ value: 9876.5432, unitHe: 'דולר לטון' }) === '9,877 דולר לטון');
  ok('oil 2 decimals', fmtEconValue({ value: 71.234, unitHe: 'דולר לחבית' }) === '71.23 דולר לחבית');
}
ok('economy card uses fmtEconValue', html.includes('esc(fmtEconValue(x))'));
ok('feed economy title uses fmtEconValue', html.includes("title:ind.nameHe+': '+fmtEconValue(ind)"));

// Countdown off-by-one fixed: date-only diff.
const bigSrc = html.match(/function bigDays\(e\)\{[\s\S]*?'בעוד '\+n\+' ימים'\}/);
ok('bigDays exists', !!bigSrc);
if (bigSrc) {
  const bigDays = eval('(' + bigSrc[0].replace('function bigDays', 'function') + ')');
  const t = new Date(); const iso = d => { const x = new Date(t.getFullYear(), t.getMonth(), t.getDate() + d); return x.getFullYear() + '-' + String(x.getMonth() + 1).padStart(2, '0') + '-' + String(x.getDate()).padStart(2, '0'); };
  ok('today', bigDays({ dateIso: iso(0) }) === 'היום');
  ok('tomorrow', bigDays({ dateIso: iso(1) }) === 'מחר');
  ok('in 30 days exact', bigDays({ dateIso: iso(30) }) === 'בעוד 30 ימים');
}

// Stock search: Israel + US clear from the start, no price invented.
ok('stock page Israel+US', html.includes('בדוק מניה אחת — ישראל וארה״ב') && html.includes('כל 548 המניות בתל אביב'));
ok('stock no-price explained up front', html.includes('בלי מחיר, כי עוד לא אומת מחיר עם מקור, תאריך ויחידה'));

// Feed visible duplicates capped per topic.
ok('feed per-topic cap', html.includes('perTopic[tk]<=4'));

// Map filter gives visible feedback.
ok('map filter message', html.includes('id="mapFilterMsg"') && html.includes('מוצגים עכשיו '));

// Cache bump.
ok('sw v53', sw.includes("shortages-v53"));

// JS syntax of the whole inline script.
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
let syntaxOk = true;
for (const code of scripts) { try { new Function(code); } catch (e) { syntaxOk = false; console.log(e.message); } }
ok('inline JS syntax', syntaxOk);

console.log(`\n${pass}/${pass + fail} passed`);
process.exit(fail ? 1 : 0);
