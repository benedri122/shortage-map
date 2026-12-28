// v54: updates open fullscreen immediately; smooth finger-following swipe.
// Run: node audit-bot/test-v54.js
const fs = require('fs');
const path = require('path');
const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const sw = fs.readFileSync(path.join(root, 'sw.js'), 'utf8');
let pass = 0, fail = 0;
function ok(name, cond) { if (cond) { pass++; console.log('PASS', name); } else { fail++; console.log('FAIL', name); } }

// Entering the updates area opens fullscreen with no extra tap.
ok('goPage feed opens viewer', /if\(id==='feed'\)\{renderFeed\(\);[\s\S]{0,160}openViewer\(/.test(html));
ok('hero swipe enters updates fullscreen', html.includes("VIEWER_I=0;goPage('feed')"));
ok('filters reopen fullscreen at first card', html.includes('const feedOpen=()=>{renderFeed();if((window.__feedItems||[]).length)openViewer(0)}'));
ok('copy says no extra tap', html.includes('נכנסים ישר למסך מלא, בלי לחיצה נוספת'));
ok('fullscreen button instead of swipe toggle', html.includes('id="feedSwipe">מסך מלא</button>'));

// Smooth swipe: track of all cards follows the finger, then settles.
ok('viewer track renders all slides', html.includes('class="viewer-track"') && html.includes('items.map(viewerSlide)'));
ok('track follows finger 1:1', html.includes("viewerPos(d)") && html.includes("calc('+(-VIEWER_I*100)+'% + '"));
ok('settle easing', html.includes('transition:transform .48s cubic-bezier(.22,1,.36,1)'));
ok('dragging disables transition', html.includes('.viewer-track.dragging{transition:none}'));
ok('velocity flick moves card', html.includes("vx<-.34") && html.includes("vx>.34"));
ok('distance threshold moves card', html.includes('dx<-w*.17') && html.includes('dx>w*.17'));
ok('edge resistance', html.includes('d=dx*.34'));
ok('axis lock', html.includes("axis=Math.abs(dx)>Math.abs(dy)*1.12?'x':'y'"));
ok('no single-card jump animation', !html.includes("dir>0?46:-46"));

// Swipe down exits, following the finger; body still scrolls vertically.
ok('swipe down follows finger', html.includes("inner.style.transform='translateY('+(closeDy*.92)+'px)"));
ok('swipe down threshold or flick closes', html.includes('closeDy>104||vy>.5'));
ok('vertical drag scrolls body', html.includes('b.scrollTop=startScroll-dy'));
ok('scroll momentum', html.includes('VIEWER_MOM') && html.includes('vel*=.94'));
ok('close animates out', html.includes("inner.style.transform='translateY(102%)'"));
ok('open animates in', html.includes("translateY(34px) scale(.985)"));

// Rails no longer snap-jerk.
ok('rails proximity snap', html.includes('.rail,.swipe-preview,#feedList.swipe{scroll-snap-type:x proximity'));

// Cache bump + syntax.
ok('sw v54', sw.includes('shortages-v54'));
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
let syntaxOk = true;
for (const code of scripts) { try { new Function(code); } catch (e) { syntaxOk = false; console.log(e.message); } }
ok('inline JS syntax', syntaxOk);

console.log(`\n${pass}/${pass + fail} passed`);
process.exit(fail ? 1 : 0);
