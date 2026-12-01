"""画面を走査する JavaScript（`dom_scan.py` が `execute_script` で 1 回だけ流す）。

要素ごとに Selenium の往復をすると、候補が数百ある画面で数十秒かかる。DOM の走査・ラベルの
組み立て・XPath の組み立てと一意性の確認を、すべてブラウザの中で 1 回の呼び出しで済ませる。

Python の文字列に埋め込んでいるのは、パッケージに `.js` を同梱する設定（package-data）が
無いため。走査の規則は `dom_scan.py` の冒頭に書く。

引数: `arguments[0]` = mode（"candidates" / "groups" / "chunks" / "text"）、
`arguments[1]` = scope_xpath（null 可）、`arguments[2]` = 上限値の dict、
`arguments[3]` = 走査の前に外す層の属性名（`dom_scan.OVERLAY_ATTRIBUTE`）。
戻り値: `{"items": [...]}`（text は `{"text": "..."}`）、失敗は `{"error": "...", "message": "..."}`。
"""

DOM_SCAN_SCRIPT = r"""
const mode = arguments[0];
const scopeXpath = arguments[1];
const L = arguments[2];
const overlayAttribute = arguments[3];
const doc = document;

// 画面に重ねた層（OVERLAY_ATTRIBUTE が付く要素）が残っていれば、走査の前に外す
// （層の文字が走査の結果に混ざらないように）。層が無ければ何もしない。
doc.querySelectorAll('[' + overlayAttribute + ']').forEach(function (n) { n.remove(); });

// ---------------------------------------------------------------- 走査の起点
let root = doc.body || doc.documentElement;
let relative = false;
if (scopeXpath) {
  let found;
  try {
    found = doc.evaluate(scopeXpath, doc, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
  } catch (e) {
    return {error: 'invalid_scope', message: String(e)};
  }
  if (!found || found.nodeType !== 1) {
    return {error: 'scope_not_found', message: scopeXpath};
  }
  root = found;
  relative = true;
}
if (!root) {
  return {error: 'no_document', message: 'document has no body'};
}
const ctxNode = relative ? root : doc;
const PFX = relative ? './/' : '//';

// ---------------------------------------------------------------- 文字
// 表示用の正規化（全角空白・nbsp も含めて 1 つの空白に）。
function norm(s) { return (s || '').replace(/\s+/g, ' ').trim(); }
function clip(s, n) {
  s = norm(s);
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
}
// XPath の normalize-space() と同じ正規化（空白・タブ・改行だけを畳む）。XPath に埋める文字はこちら。
function xnorm(s) { return (s || '').replace(/[ \t\r\n]+/g, ' ').replace(/^ | $/g, ''); }
// XPath の文字列リテラル。' と " の両方を含むときは concat() で組む。
function lit(s) {
  if (s.indexOf("'") < 0) return "'" + s + "'";
  if (s.indexOf('"') < 0) return '"' + s + '"';
  return 'concat(' + s.split("'").map(function (p) { return "'" + p + "'"; }).join(", \"'\", ") + ')';
}
function usableText(s) { return !!s && s.length <= L.xpath_text; }

// ---------------------------------------------------------------- 要素の性質
function tagOf(el) { return el.tagName.toLowerCase(); }
function rendered(el) {
  if (typeof el.checkVisibility === 'function') {
    return el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
  }
  const cs = getComputedStyle(el);
  return cs.display !== 'none' && cs.visibility !== 'hidden';
}
function visible(el) {
  if (!rendered(el)) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}
// 自動生成らしい id / class（連番・ハッシュ・フレームワークの接頭辞）は手がかりにしない。
function stableToken(t) {
  if (!t || t.length > 40) return false;
  if (/\d{3,}/.test(t)) return false;
  if (/^[:_-]|:/.test(t)) return false;
  if (/^(css|sc|jsx|emotion|svelte|ng|ember|vue|mui|chakra)-/i.test(t)) return false;
  if (/[0-9a-f]{6,}/i.test(t) && /\d/.test(t)) return false;
  if (/__[A-Za-z0-9_-]{5}$/.test(t)) return false;
  return true;
}
const STATE_CLASS = /^(is-|has-)|^(active|selected|current|open|show|hover|focus|focused|disabled|checked|hidden|visible|odd|even|first|last|collapsed|expanded|in)$/i;
function stableClasses(el) {
  return Array.from(el.classList).filter(function (c) { return stableToken(c) && !STATE_CLASS.test(c); });
}
function clsPred(c) { return "[contains(concat(' ', normalize-space(@class), ' '), " + lit(' ' + c + ' ') + ')]'; }

// ---------------------------------------------------------------- XPath
function snap(xp, ctx) {
  try {
    return doc.evaluate(xp, ctx || ctxNode, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
  } catch (e) {
    return null;
  }
}
function uniqueIs(xp, el) {
  const s = snap(xp);
  return !!s && s.snapshotLength === 1 && s.snapshotItem(0) === el;
}
const BUTTONISH_INPUT = {submit: 1, button: 1, reset: 1, image: 1};
const TEXT_TAGS = {button: 1, a: 1, summary: 1, label: 1, legend: 1, option: 1};
const TEXT_ROLES = {button: 1, link: 1, tab: 1, menuitem: 1, option: 1, checkbox: 1, radio: 1, 'switch': 1};

// 要素そのものを表す手がかり（"tag[...]" の形）。壊れにくい順に並べる。
function localSteps(el, hints) {
  const t = tagOf(el);
  const out = [];
  function add(pred) { out.push(t + pred); }
  const id = el.getAttribute('id');
  if (id && stableToken(id)) add('[@id=' + lit(id) + ']');
  (hints || []).forEach(function (h) { out.push(h); });
  const name = el.getAttribute('name');
  const type = (el.getAttribute('type') || '').toLowerCase();
  const value = el.getAttribute('value');
  if (name && stableToken(name)) {
    if ((type === 'radio' || type === 'checkbox') && value !== null && usableText(value)) {
      add('[@name=' + lit(name) + '][@value=' + lit(value) + ']');
    }
    add('[@name=' + lit(name) + ']');
  }
  // ラベル文言
  if (id && el.labels) {
    Array.from(el.labels).forEach(function (lab) {
      if (lab.htmlFor !== id) return;
      const lt = xnorm(lab.textContent);
      if (usableText(lt)) add('[@id=//label[normalize-space(.)=' + lit(lt) + ']/@for]');
    });
  }
  const encl = el.parentElement ? el.parentElement.closest('label') : null;
  if (encl && (root.contains(encl) && encl !== root)) {
    const lt = xnorm(encl.textContent);
    if (usableText(lt)) out.push('label[normalize-space(.)=' + lit(lt) + ']//' + t);
  }
  ['aria-label', 'placeholder', 'title'].forEach(function (a) {
    const v = el.getAttribute(a);
    if (v && usableText(xnorm(v)) && v === xnorm(v)) add('[@' + a + '=' + lit(v) + ']');
  });
  // ボタン・リンクの文字
  if (TEXT_TAGS[t] || TEXT_ROLES[el.getAttribute('role')]) {
    const tx = xnorm(el.textContent);
    if (usableText(tx)) add('[normalize-space(.)=' + lit(tx) + ']');
  }
  if (t === 'input' && BUTTONISH_INPUT[type] && value && usableText(value)) {
    add('[@type=' + lit(type) + '][@value=' + lit(value) + ']');
  }
  // 安定したクラス
  stableClasses(el).forEach(function (c) { add(clsPred(c)); });
  return out;
}

// 手がかりを前に付けられる祖先（近い順）。id / form の name / 安定したクラス。
function anchorAncestors(el) {
  const out = [];
  let p = el.parentElement;
  while (p && p !== root && p !== doc.body && p !== doc.documentElement && out.length < L.max_anchors) {
    const t = tagOf(p);
    const id = p.getAttribute('id');
    if (id && stableToken(id)) {
      out.push({el: p, step: t + '[@id=' + lit(id) + ']', strong: true});
    } else if (t === 'form' && p.getAttribute('name') && stableToken(p.getAttribute('name'))) {
      out.push({el: p, step: 'form[@name=' + lit(p.getAttribute('name')) + ']'});
    } else {
      const cs = stableClasses(p);
      if (cs.length) out.push({el: p, step: t + clsPred(cs[0])});
    }
    p = p.parentElement;
  }
  return out;
}

// anc から el までの子の位置の並び（"/div[2]/input"）。
function childPath(anc, el) {
  const parts = [];
  let cur = el;
  while (cur && cur !== anc) {
    const t = tagOf(cur);
    const parent = cur.parentElement;
    if (!parent) return null;
    const same = Array.from(parent.children).filter(function (c) { return tagOf(c) === t; });
    parts.unshift(same.length > 1 ? t + '[' + (same.indexOf(cur) + 1) + ']' : t);
    cur = parent;
  }
  return cur === anc ? '/' + parts.join('/') : null;
}

const HEADING_XP = 'preceding::*[self::h1 or self::h2 or self::h3 or self::h4 or self::h5 or self::h6][1]';

// 1 要素だけに一致する XPath を組む。どの手がかりでも一意にならなければ null。
function buildXPath(el, hints) {
  if (relative && el === root) return './self::' + tagOf(el);
  if (!relative && el === doc.body) return '//body';
  const steps = localSteps(el, hints);
  let i, j, xp;
  for (i = 0; i < steps.length; i++) {
    xp = PFX + steps[i];
    if (uniqueIs(xp, el)) return xp;
  }
  const anchors = anchorAncestors(el);
  for (i = 0; i < anchors.length; i++) {
    for (j = 0; j < steps.length; j++) {
      xp = PFX + anchors[i].step + '//' + steps[j];
      if (uniqueIs(xp, el)) return xp;
    }
  }
  // id を持つ祖先からの子の位置は、見出しからの相対より壊れにくい。
  for (i = 0; i < anchors.length; i++) {
    if (!anchors[i].strong) continue;
    const cp = childPath(anchors[i].el, el);
    if (cp) {
      xp = PFX + anchors[i].step + cp;
      if (uniqueIs(xp, el)) return xp;
    }
  }
  // 近くの見出しからの相対。following:: は範囲の外に出るため、scope の中では使わない。
  if (!relative) {
    const hs = snap(HEADING_XP, el);
    const h = hs && hs.snapshotLength ? hs.snapshotItem(0) : null;
    const ht = h ? xnorm(h.textContent) : '';
    if (usableText(ht)) {
      const hx = '//' + tagOf(h) + '[normalize-space(.)=' + lit(ht) + ']';
      const following = snap('following::' + tagOf(el), h);
      if (following) {
        for (i = 0; i < following.snapshotLength && i < L.heading_follow; i++) {
          if (following.snapshotItem(i) === el) {
            xp = hx + '/following::' + tagOf(el) + '[' + (i + 1) + ']';
            if (uniqueIs(xp, el)) return xp;
            break;
          }
        }
      }
    }
  }
  // 最後に位置。手がかりのある祖先から、無ければ起点から。
  for (i = 0; i < anchors.length; i++) {
    if (anchors[i].strong) continue;
    const cp = childPath(anchors[i].el, el);
    if (cp) {
      xp = PFX + anchors[i].step + cp;
      if (uniqueIs(xp, el)) return xp;
    }
  }
  if (relative) {
    const cp = childPath(root, el);
    if (cp) {
      xp = '.' + cp;
      if (uniqueIs(xp, el)) return xp;
    }
    return null;
  }
  const all = snap('//' + tagOf(el));
  if (all) {
    for (i = 0; i < all.snapshotLength; i++) {
      if (all.snapshotItem(i) === el) {
        xp = '(//' + tagOf(el) + ')[' + (i + 1) + ']';
        return uniqueIs(xp, el) ? xp : null;
      }
    }
  }
  return null;
}

// ---------------------------------------------------------------- candidates
const INTERACTIVE = 'input, textarea, select, button, a[href], summary, [contenteditable=""], [contenteditable="true"],'
  + ' [role=button], [role=link], [role=checkbox], [role=radio], [role=tab], [role=menuitem], [role=option],'
  + ' [role=switch], [role=combobox], [role=textbox], [role=searchbox]';
const CLICKABLE = 'a[href], button, [role=button], [role=link]';
const FORM_CONTROL = {input: 1, textarea: 1, select: 1};

function labelOf(el) {
  const id = el.getAttribute('id');
  const labels = el.labels ? Array.from(el.labels) : [];
  const encl = el.parentElement ? el.parentElement.closest('label') : null;
  for (let i = 0; i < labels.length; i++) {
    if (id && labels[i].htmlFor === id && labels[i] !== encl) {
      const v = norm(labels[i].innerText || labels[i].textContent);
      if (v) return v;
    }
  }
  if (encl) {
    const c = encl.cloneNode(true);
    c.querySelectorAll('input, select, textarea, button').forEach(function (n) { n.remove(); });
    const v = norm(c.textContent);
    if (v) return v;
  }
  const aria = norm(el.getAttribute('aria-label'));
  if (aria) return aria;
  const by = el.getAttribute('aria-labelledby');
  if (by) {
    const v = norm(by.split(/\s+/).map(function (ref) {
      const n = doc.getElementById(ref);
      return n ? n.textContent : '';
    }).join(' '));
    if (v) return v;
  }
  const ph = norm(el.getAttribute('placeholder'));
  if (ph) return ph;
  const title = norm(el.getAttribute('title'));
  if (title) return title;
  const t = tagOf(el);
  const type = (el.getAttribute('type') || '').toLowerCase();
  if ((t === 'input' && BUTTONISH_INPUT[type]) || t === 'button') {
    const v = norm(el.getAttribute('value'));
    if (v) return v;
  }
  if (t === 'input' && type === 'image') {
    const alt = norm(el.getAttribute('alt'));
    if (alt) return alt;
  }
  if (FORM_CONTROL[t]) return nearText(el);
  return null;
}

// 見えている文字。画像の見出し（画像の読み込みを止めていても alt は DOM にある）は alt を使う。
function shownText(n) {
  const v = norm(n.innerText);
  if (v) return v;
  return norm(Array.from(n.querySelectorAll('img[alt]')).map(function (i) { return i.getAttribute('alt'); }).join(' '))
    || (tagOf(n) === 'img' ? norm(n.getAttribute('alt')) : '');
}
// 入力欄の手前にある短い文字（表の左の見出しセル・dt・見出し・直前の span など）。
// 要素自身と近い祖先それぞれの直前の兄弟を見て、操作できる要素を含む兄弟に当たったらそこで止める。
function nearText(el) {
  let cur = el;
  for (let depth = 0; cur && cur !== root && depth < L.near_label_depth; depth++) {
    let sib = cur.previousElementSibling;
    for (let k = 0; sib && k < 2; k++, sib = sib.previousElementSibling) {
      if (NO_TEXT[tagOf(sib)]) continue;
      if (sib.matches(INTERACTIVE) || sib.querySelector(INTERACTIVE)) return null;
      const v = shownText(sib);
      if (v) return v.length <= L.near_label ? v : null;
    }
    cur = cur.parentElement;
  }
  return null;
}

function textOf(el) {
  const t = tagOf(el);
  if (FORM_CONTROL[t]) return '';
  let v = norm(el.innerText);
  if (!v) {
    const img = el.querySelector('img[alt]');
    if (img) v = norm(img.getAttribute('alt'));
  }
  return v;
}

function attributesOf(el) {
  const t = tagOf(el);
  const out = {};
  const type = (el.getAttribute('type') || '').toLowerCase();
  function put(k, v) {
    if (v === null || v === undefined) return;
    v = clip(String(v), L.candidate_text);
    if (v) out[k] = v;
  }
  if (t === 'input' || t === 'button') put('type', type || (t === 'input' ? 'text' : 'submit'));
  put('name', el.getAttribute('name'));
  put('id', el.getAttribute('id'));
  put('role', el.getAttribute('role'));
  if (t === 'input' && type !== 'password' && type !== 'file') put('value', el.value);
  if (t === 'textarea') put('value', el.value);
  if (t === 'button') put('value', el.getAttribute('value'));
  if (t === 'input' && (type === 'checkbox' || type === 'radio')) put('checked', el.checked ? 'true' : 'false');
  if (el.readOnly) put('readonly', 'true');
  if (t === 'a') {
    const href = el.getAttribute('href') || '';
    put('href', /^javascript:/i.test(href) ? 'javascript' : href);
  }
  if (t === 'select') {
    const opts = Array.from(el.options);
    put('options', opts.slice(0, L.select_options).map(function (o) { return norm(o.text); }).join(' / ')
      + (opts.length > L.select_options ? ' / …（全 ' + opts.length + ' 件）' : ''));
    if (el.selectedIndex >= 0) put('selected', el.options[el.selectedIndex].text);
  }
  return out;
}

function candidates() {
  const els = Array.from(root.querySelectorAll(INTERACTIVE));
  if (root.matches(INTERACTIVE)) els.unshift(root);
  const out = [];
  for (let i = 0; i < els.length && out.length < L.max_candidates; i++) {
    const el = els[i];
    const t = tagOf(el);
    if (t === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'hidden') continue;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
    if (!visible(el)) continue;
    // リンクの中のボタンなど、外側の要素で操作できるものは外側だけを出す。
    if (!FORM_CONTROL[t] && el.parentElement) {
      const outer = el.parentElement.closest(CLICKABLE);
      if (outer && root.contains(outer)) continue;
    }
    const xp = buildXPath(el);
    if (!xp) continue;
    const label = labelOf(el);
    out.push({
      xpath: xp,
      tag: t,
      text: clip(textOf(el), L.candidate_text),
      label: label ? clip(label, L.candidate_text) : null,
      attributes: attributesOf(el),
    });
  }
  return out;
}

// ---------------------------------------------------------------- groups
// 表のセル・選択肢・見出し・dl の項目・フォームの部品は「繰り返す項目」として扱わない。
const NO_GROUP = {td: 1, th: 1, h1: 1, h2: 1, h3: 1, h4: 1, h5: 1, h6: 1, dt: 1, dd: 1, label: 1, button: 1,
  select: 1, textarea: 1, option: 1, optgroup: 1, br: 1, hr: 1, script: 1, style: 1, link: 1, meta: 1,
  noscript: 1, template: 1, source: 1, track: 1, col: 1, colgroup: 1, input: 1, param: 1, wbr: 1, img: 1};

function groups() {
  const all = Array.from(root.getElementsByTagName('*')).slice(0, L.max_elements);
  all.unshift(root);
  const found = [];
  all.forEach(function (parent) {
    if (parent.children.length < 2) return;
    const buckets = new Map();
    Array.from(parent.children).forEach(function (c) {
      const t = tagOf(c);
      if (NO_GROUP[t]) return;
      const cls = stableClasses(c).sort();
      const first = c.firstElementChild ? tagOf(c.firstElementChild) : '';
      const sig = t + '|' + cls.join('.') + '|' + first;
      if (!buckets.has(sig)) buckets.set(sig, {tag: t, cls: cls, first: first, members: []});
      buckets.get(sig).members.push(c);
    });
    buckets.forEach(function (b) {
      if (b.members.length < 2) return;
      const shown = b.members.filter(function (m) { return visible(m) && norm(m.innerText); });
      if (shown.length < 2) return;
      found.push({parent: parent, bucket: b});
    });
  });

  // 3 件以上並ぶ繰り返しの項目の内側にある繰り返し（各行の中のリストなど）は外側だけを出す。
  const kept = found.filter(function (g) {
    return !found.some(function (h) {
      return h !== g && h.bucket.members.length >= 3
        && h.bucket.members.some(function (m) { return m !== g.parent && m.contains(g.parent); });
    });
  });

  const out = [];
  kept.forEach(function (g) {
    const b = g.bucket;
    const parentXp = (relative && g.parent === root) ? '.' : buildXPath(g.parent);
    if (!parentXp) return;
    const base = b.tag + b.cls.map(clsPred).join('');
    const tries = [base];
    if (!b.cls.length) tries.push(base + "[not(normalize-space(@class))]");
    if (b.first) {
      tries.push(base + '[*[1][self::' + b.first + ']]');
      if (!b.cls.length) tries.push(base + "[not(normalize-space(@class))][*[1][self::" + b.first + ']]');
    }
    const memberSet = new Set(b.members);
    for (let i = 0; i < tries.length; i++) {
      const xp = parentXp + '/' + tries[i];
      const s = snap(xp);
      if (!s || s.snapshotLength !== b.members.length) continue;
      let same = true;
      for (let k = 0; k < s.snapshotLength; k++) {
        if (!memberSet.has(s.snapshotItem(k))) { same = false; break; }
      }
      if (!same) continue;
      out.push({
        order: all.indexOf(g.parent),
        item_xpath: xp,
        count: b.members.length,
        sample_texts: b.members.slice(0, L.sample_count).map(function (m) { return clip(m.innerText, L.sample_text); }),
      });
      return;
    }
  });
  let picked = out;
  if (picked.length > L.max_groups) {
    picked = picked.slice().sort(function (a, b) { return b.count - a.count; }).slice(0, L.max_groups);
  }
  picked.sort(function (a, b) { return a.order - b.order; });
  return picked.map(function (g) { return {item_xpath: g.item_xpath, count: g.count, sample_texts: g.sample_texts}; });
}

// ---------------------------------------------------------------- chunks
const BLOCK = 'address, article, aside, blockquote, details, dialog, dd, div, dl, dt, fieldset, figcaption, figure,'
  + ' footer, form, h1, h2, h3, h4, h5, h6, header, hgroup, li, main, nav, ol, p, pre, section, table, ul,'
  + ' tr, td, th, tbody, thead, tfoot, caption, legend';
const NO_TEXT = {script: 1, style: 1, noscript: 1, template: 1, svg: 1, canvas: 1, iframe: 1, select: 1,
  option: 1, head: 1, button: 1, textarea: 1};
const chunks = [];
let heading = null;

function isHeading(el) {
  return /^h[1-6]$/.test(tagOf(el)) || el.getAttribute('role') === 'heading' || tagOf(el) === 'legend';
}
function emit(el, text, head, hints) {
  if (chunks.length >= L.max_chunks) return;
  text = clip(text, L.chunk_text);
  if (!text) return;
  const xp = buildXPath(el, hints);
  if (!xp) return;
  const h = head ? clip(head, L.heading_text) : '';
  chunks.push({xpath: xp, text: text, heading: h || null});
}
function ownText(el) {
  const parts = [];
  el.childNodes.forEach(function (n) {
    if (n.nodeType === 3) parts.push(n.textContent);
    else if (n.nodeType === 1 && !NO_TEXT[tagOf(n)] && !n.matches(BLOCK) && !n.querySelector(BLOCK)) {
      parts.push(n.innerText);
    }
  });
  return norm(parts.join(' '));
}
function headerRow(tbl) {
  const rows = Array.from(tbl.rows).slice(0, 3);
  for (let i = 0; i < rows.length; i++) {
    const cells = Array.from(rows[i].cells);
    if (cells.length >= 2 && cells.every(function (c) { return tagOf(c) === 'th'; })) {
      return {row: rows[i], names: cells.map(function (c) { return norm(c.innerText); })};
    }
  }
  return null;
}
function table(tbl) {
  const cap = Array.from(tbl.children).find(function (c) { return tagOf(c) === 'caption'; });
  const tableHead = cap ? norm(cap.innerText) : heading;
  const header = headerRow(tbl);
  Array.from(tbl.rows).forEach(function (r) {
    if (header && r === header.row) return;
    if (r.closest('table') !== tbl || !rendered(r)) return;
    const cells = Array.from(r.cells);
    if (!cells.length) return;
    const allTh = cells.every(function (c) { return tagOf(c) === 'th'; });
    if (allTh && cells.length === 1) { heading = norm(cells[0].innerText); return; }
    if (tagOf(cells[0]) === 'th' && cells.length >= 2 && !allTh) {
      // 縦に「見出し | 値」が並ぶ表。見出しのセルを塊の見出しにする。
      const key = norm(cells[0].innerText);
      const xkey = xnorm(cells[0].textContent);
      const vals = cells.slice(1);
      if (vals.length === 1) {
        const hint = usableText(xkey)
          ? [tagOf(cells[0]) + '[normalize-space(.)=' + lit(xkey) + ']/following-sibling::' + tagOf(vals[0]) + '[1]'] : [];
        emit(vals[0], vals[0].innerText, key, hint);
      } else {
        const hint = usableText(xkey) ? ['tr[th[normalize-space(.)=' + lit(xkey) + ']]'] : [];
        emit(r, vals.map(function (c) { return norm(c.innerText); }).filter(Boolean).join(' | '), key, hint);
      }
      return;
    }
    const text = cells.map(function (c) { return norm(c.innerText); }).filter(Boolean).join(' | ');
    emit(r, text, header ? header.names.join(' | ') : tableHead);
  });
}
function dl(d) {
  let keys = [];
  let lastWasDd = false;
  Array.from(d.querySelectorAll(':scope > dt, :scope > dd, :scope > div > dt, :scope > div > dd')).forEach(function (n) {
    if (tagOf(n) === 'dt') {
      if (lastWasDd) keys = [];
      keys.push(n);
      lastWasDd = false;
      return;
    }
    lastWasDd = true;
    const key = keys.map(function (k) { return norm(k.innerText); }).join(' / ');
    const last = keys.length ? xnorm(keys[keys.length - 1].textContent) : '';
    const hint = usableText(last) && n.parentElement === keys[keys.length - 1].parentElement
      ? ['dt[normalize-space(.)=' + lit(last) + ']/following-sibling::dd[1]'] : [];
    emit(n, n.innerText, key || heading, hint);
  });
}
function cell(c) {
  // 範囲が表の 1 行のとき。列の見出しを塊の見出しにする。
  const tbl = c.closest('table');
  const header = tbl ? headerRow(tbl) : null;
  const head = header && header.row !== c.parentElement ? (header.names[c.cellIndex] || heading) : heading;
  emit(c, c.innerText, head);
}
function visit(c) {
  if (chunks.length >= L.max_chunks) return;
  const t = tagOf(c);
  if (NO_TEXT[t] || !rendered(c)) return;
  if (isHeading(c)) { heading = shownText(c) || heading; return; }
  if (t === 'table') { table(c); return; }
  if (t === 'dl') { dl(c); return; }
  if (t === 'td' || t === 'th') { cell(c); return; }
  if (!c.querySelector(BLOCK)) { emit(c, c.innerText, heading); return; }
  const own = ownText(c);
  if (own) emit(c, own, heading);
  Array.from(c.children).forEach(visit);
}
function textChunks() {
  const t = tagOf(root);
  if (relative && !root.querySelector(BLOCK) && t !== 'table' && t !== 'dl') {
    emit(root, root.innerText, null);
  } else if (relative) {
    // 範囲そのものも 1 つの要素として扱う（表・dl・行・ブロック）。
    if (t === 'table') table(root);
    else if (t === 'dl') dl(root);
    else {
      const own = ownText(root);
      if (own) emit(root, own, null);
      Array.from(root.children).forEach(visit);
    }
  } else {
    Array.from(root.children).forEach(visit);
  }
  return chunks;
}

// ---------------------------------------------------------------- page text
function pageText() {
  const lines = (root.innerText || '').split('\n').map(function (line) {
    return line.replace(/[ \t 　]+/g, ' ').trim();
  }).filter(Boolean);
  const text = lines.join('\n');
  return text.length > L.page_text ? text.slice(0, L.page_text) : text;
}

if (mode === 'candidates') return {items: candidates()};
if (mode === 'groups') return {items: groups()};
if (mode === 'chunks') return {items: textChunks()};
if (mode === 'text') return {text: pageText()};
return {error: 'unknown_mode', message: String(mode)};
"""
