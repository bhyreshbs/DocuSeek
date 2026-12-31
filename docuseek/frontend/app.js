/* Connects the page to Python.
   Python sends the whole screen as `state` (see Session.view in session.py), and draw() applies it.
   The page sends events back with send(). Text from files and answers is always added as plain
   text, never as HTML, so a document can't inject code into the page. */

let state = null;
let shown = null; // the chat on the page. Every event names it, so nothing lands in another chat.
const small = matchMedia('(max-width: 820px)'), medium = matchMedia('(min-width: 821px) and (max-width: 1240px)');
const pick = id => document.getElementById(id);

/* ---------- Talking to Streamlit ---------- */
const post = (type, data) => parent.postMessage({ isStreamlitMessage: true, type, ...data }, '*');
const UPDATE_MS = 200;      // how often to ask for progress while something is running
const LOST_MS = 3000;       // how long to wait for an answer before asking again
let waiting = [];          // events Python hasn't confirmed yet
let partsSeen = 0;         // the last document parts received, so Python can drop them
let lastEvent = Date.now(); // event numbers only go up, even after a reload

/* A random ID that this browser keeps, so that a refresh finds the same files and chat again */
const sessionId = (() => {
  const fresh = [...crypto.getRandomValues(new Uint8Array(16))].map(n => n.toString(16).padStart(2, '0')).join('');
  try {
    const saved = localStorage.getItem('docuseek-session') || fresh;
    localStorage.setItem('docuseek-session', saved);
    return saved;
  } catch { return fresh; } // storage is blocked: works as before, but a refresh starts over
})();

/* Cloud and Private look different: CSS gives Private its own colours and locks. Known before Python answers, so a refresh doesn't flash. */
root.dataset.room = 'cloud';
try { root.dataset.room = localStorage.getItem('docuseek-room') || 'cloud'; } catch { /* private window */ }
const inPrivate = () => root.dataset.room === 'private';

function send(type, data = {}) {
  lastEvent = Math.max(lastEvent + 1, Date.now());
  waiting.push({ n: lastEvent, type, chat: shown, ...data });
  sync();
  return lastEvent;
}

/* True until Python confirms a click that opens another chat. Files and questions wait for it, or something
   added right after a click on Private would still go to the Cloud chat. */
const moving = () => waiting.some(e => ['mode', 'switch', 'new', 'delete'].includes(e.type));
async function arrived() { while (moving()) await wait(30); }

/* Every message makes Python handle the waiting events and send back the newest state */
let askedAt = 0; // when the last message was sent, or 0 once it is answered
function sync() {
  askedAt = performance.now();
  post('streamlit:setComponentValue', { value: { session: sessionId, events: waiting, partsSeen, time: performance.now() }, dataType: 'json' });
}
/* Streamlit drops the update it is working on when a new message arrives. So wait for each answer before asking
   again, or a busy laptop would never finish one and the screen would freeze. After 3 seconds the answer is lost. */
setInterval(() => {
  const limit = waiting.some(e => e.type === 'upload') ? 20 * LOST_MS : LOST_MS; // a large file needs time to arrive
  const lost = askedAt && performance.now() - askedAt > limit;
  if (lost || (state?.busy && !askedAt)) sync();
}, UPDATE_MS);

addEventListener('message', event => {
  if (event.source !== parent || event.data.type !== 'streamlit:render') return;
  askedAt = 0;
  if (!event.data.args.state) return sync(); // Python asks which session this is
  const opened = !state;
  state = event.data.args.state;
  const left = waiting.filter(e => e.n > state.ack), confirmed = left.length < waiting.length;
  waiting = left;
  if (state.chat !== shown) showChat();
  const newParts = drawViewer();
  partsSeen = Math.max(partsSeen, ...state.parts.map(part => part.n));
  if (confirmed || newParts) sync(); // forget confirmed events, so an uploaded file isn't sent again
  if (opened && state.modeProblem) send('mode', { mode: state.mode }); // check again, it may be solved by now
  draw();
});

/* ---------- Documents ---------- */
const rows = new Map(); // document id -> its list item
const EYE = '<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/></svg>';
const count = (n, word) => `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;
const about = d => d.kind === 'PDF' ? `${count(d.pages, 'page')}, ${count(d.passages, 'passage')}`
  : d.sheets > 1 ? `${count(d.sheets, 'sheet')}, ${count(d.rows, 'row')}` : `${count(d.rows, 'row')}, ${count(d.columns, 'column')}`;

const ICON = { // the shape differs too, for people who can't tell red from green
  PDF: '<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h4"/></svg>',
  TABLE: '<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M4 9.5h16M4 14.8h16M10 4v16"/></svg>',
};

function addRow(doc, fresh, before) {
  const li = el('li', fresh ? 'in' : ''), paper = el('div', 'paper', ICON[doc.kind] + '<span class="t"><b></b><small></small></span>');
  const del = el('button', 'del', BIN), open = el('button', 'icon open', EYE);
  paper.querySelector('b').textContent = paper.title = doc.name;
  paper.querySelector('small').textContent = about(doc);
  li.dataset.kind = doc.kind;
  del.type = 'button';
  del.setAttribute('aria-label', 'Delete ' + doc.name);
  open.type = 'button';
  open.title = 'Open';
  open.setAttribute('aria-label', 'Open ' + doc.name);
  open.onclick = paper.onclick = () => {
    showFiles(false);
    if (viewer.id !== doc.id) openDocument(doc.id);
  };
  li.append(paper, open, del);
  before ? before.replaceWith(li) : fresh ? pick('docs').prepend(li) : pick('docs').append(li);
  rows.set(doc.id, li);

  const chat = shown; // another chat may be open when the 5 seconds end
  del.onclick = () => askToDelete(li, del, doc.name, {
    done() {
      rows.delete(doc.id);
      if (viewer.id === doc.id) showViewer(false);
      send('remove', { id: doc.id });
      delete li.dataset.kind;
      li.innerHTML = '<div class="undo"><span></span><button type="button">Undo</button><i></i></div>';
      li.querySelector('span').textContent = doc.name + ' deleted';
      li.querySelector('button').focus({ preventScroll: true });
      const gone = setTimeout(() => {
        send('forget', { id: doc.id, chat });
        li.classList.add('gone');
        setTimeout(() => { li.remove(); drawEmpty(); }, 420);
      }, 5000);
      li.querySelector('button').onclick = () => {
        clearTimeout(gone);
        send('restore', { id: doc.id });
        addRow(doc, true, li);
      };
    },
  });
}

function drawEmpty() {
  const empty = !pick('docs').children.length, other = state.mode === 'Cloud' ? 'Private' : 'Cloud';
  pick('nodocs').hidden = !empty;
  drawFilesButton(empty);
  const text = 'No documents here yet. Add a PDF, CSV or Excel file to start.' + (state.otherChats ? ` Your ${count(state.otherChats, other + ' chat')} ${state.otherChats === 1 ? 'is' : 'are'} under ${other}.` : '');
  if (pick('nodocs').textContent !== text) pick('nodocs').textContent = text;
}

/* The button above the chat, and the list of this chat's files that it opens */
const STACK = '<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 3h7l4 4v10H8zM15 3v4h4M5 7v14h10"/></svg>';
let filesShown = 0;
function drawFilesButton(empty = pick('files').hidden) {
  const id = viewer.id ?? (rows.size === 1 ? [...rows.keys()][0] : null); // one name to show, or else a number
  const doc = state?.documents.find(d => d.id === id), label = doc?.name ?? count(rows.size, 'file'), kind = doc?.kind ?? '';
  if (empty) showFiles(false);
  pick('files').hidden = empty;
  if (pick('fileslabel').textContent !== label) pick('fileslabel').textContent = label;
  if (pick('fileskind').dataset.kind !== kind) {
    pick('fileskind').dataset.kind = kind;
    pick('fileskind').innerHTML = ICON[kind] ?? STACK;
  }
  if (rows.size > filesShown && !calm.matches) pick('filesbtn').animate([{ opacity: .4 }, { opacity: 1 }], { duration: 350, easing: 'ease-out' });
  filesShown = rows.size;
}

/* The button has the same place on the screen with and without an open document: above the chat, or above the document */
function placeFiles(viewing) {
  const files = pick('files'), home = viewing ? $('.view-bar') : pick('chat');
  if (files.parentNode !== home) {
    const focused = files.contains(document.activeElement);
    home.prepend(files);
    if (focused) pick('filesbtn').focus({ preventScroll: true }); // moving an element takes its focus away
  }
  drawFilesButton();
}

const filesOpen = () => pick('files').classList.contains('open');
function showFiles(open) {
  pick('files').classList.toggle('open', open);
  pick('filesbtn').setAttribute('aria-expanded', open);
  pick('filesmenu').inert = !open;
}
pick('filesbtn').onclick = () => showFiles(!filesOpen());
addEventListener('pointerdown', e => { if (filesOpen() && !e.target.closest('#files')) showFiles(false); });
pick('files').addEventListener('focusout', e => { if (e.relatedTarget && !e.relatedTarget.closest('#files')) showFiles(false); });
addEventListener('keydown', e => { // before the viewer sees the key, so Escape closes one thing at a time
  if (e.key !== 'Escape' || !filesOpen() || $('.docs .confirm:not(.out)')) return;
  e.stopPropagation();
  showFiles(false);
  pick('filesbtn').focus();
}, true);

function drawDocuments() {
  if (!waiting.length) { // otherwise Python's list doesn't include the latest click yet
    const ids = new Set(state.documents.map(d => d.id));
    for (const [id, li] of rows) if (!ids.has(id)) { li.remove(); rows.delete(id); }
    // a new document stays hidden until its upload animation ends
    const hidden = uploading && state.upload?.id === uploading ? state.upload.result : null;
    for (const doc of state.documents) if (!rows.has(doc.id) && doc.id !== hidden) addRow(doc, true);
  }
  drawEmpty();
  markOpenRow();
  pick('sample').hidden = state.documents.some(d => state.samples.includes(d.name)) || queue.some(({ file }) => file.sample) || (!small.matches && !pick('start').hidden); // the start screen has this button too
}

/* Red for PDFs, green for tables: the open file decides, or else all files together if they are one type */
function colourSidebar() {
  const kinds = new Set([...rows.values()].map(li => li.dataset.kind));
  const kind = inPrivate() ? undefined : rows.get(viewer.id)?.dataset.kind ?? (kinds.size === 1 ? [...kinds][0] : undefined); // Private keeps its own colour
  if (pick('aside').dataset.kind === kind) return;
  kind ? pick('aside').dataset.kind = kind : delete pick('aside').dataset.kind;
  dispatchEvent(new Event('themechange')); // the "Add documents" button has to draw itself again
}

/* ---------- Uploads: one at a time, the rest wait in a queue ---------- */
const queue = []; // { file, chat }: the chat was chosen when the file was picked
let uploading = 0; // the event number of the current upload
const uploader = new Uploader(pick('up'), { pick: () => choose(false) });
pick('up').querySelector('.up-btn').title = 'Starts a new chat with your files';
const kindOf = name => name.toLowerCase().endsWith('.pdf') ? 'PDF' : 'TABLE';

/* New files start a new chat, unless the open one is still empty or here is true. Files picked together stay together. */
async function addFiles(files, here = false) {
  if (!files.length || !state) return;
  await arrived();
  const empty = !state.documents.length && !state.turns.length && !asker.busy && !uploading && !queue.length;
  const chat = here || empty ? shown : send('new');
  queue.push(...files.map(file => ({ file, chat })));
  if (small.matches) go('documents'); // show the progress, wherever the files came from
  else setSidebar(true);
  nextUpload();
}

async function nextUpload() {
  if (uploading || !queue.length || !state) return;
  uploading = 1;
  const { file, chat } = queue.shift(), entry = { name: file.name, kind: kindOf(file.name) };
  let ok = false;
  if (file.size > state.maxFileMb * 1024 * 1024) {
    uploader.open(entry);
    uploader.fail(`This file is larger than ${state.maxFileMb} MB.`);
  } else {
    uploading = file.sample ? send('sample', { chat, name: file.name }) : send('upload', { chat, name: file.name, data: await toBase64(file) });
    ok = await uploader.follow(entry, () => state.upload?.id === uploading ? state.upload : null);
  }
  uploading = 0;
  drawDocuments();
  if (ok) nextUpload(); // after an error, wait until the message has been read
}

const toBase64 = file => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(reader.result.split(',')[1] ?? '');
  reader.onerror = reject;
  reader.readAsDataURL(file);
});

let here = false; // what the open file window is for: this chat, or a new one
function choose(forThisChat) { here = forThisChat; pick('file').click(); }
pick('file').onchange = e => { addFiles([...e.target.files], here); e.target.value = ''; };
pick('addhere').onclick = () => choose(true);
pick('sample').onclick = pick('startsample').onclick = () => addFiles(state.samples.map(name => ({ name, size: 0, sample: true })));
pick('startadd').onclick = () => choose(true);

/* Files can be dropped anywhere in the window */
const hasFiles = e => e.dataTransfer?.types.includes('Files');
function dragging(on) {
  document.body.classList.toggle('dragging', on);
  uploader.drag(on);
}
addEventListener('dragover', e => { if (hasFiles(e)) { e.preventDefault(); dragging(true); } });
addEventListener('dragleave', e => { if (!e.relatedTarget) dragging(false); });
addEventListener('drop', e => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragging(false);
  addFiles([...e.dataTransfer.files], true); // dropped on the open chat
});
uploader.box.querySelector('.up-retry').addEventListener('click', () => {
  queue.length ? nextUpload() : choose(true);
});

/* ---------- Chat ---------- */
const PAGE = '<svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h8l4 4v14H6zM9 12h6M9 16h4"/></svg>';
const GLOBE = '<svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18"/></svg>';
const PLUS = '<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6v12M6 12h12"/></svg>';
const asked = new Set(), answered = new Set(); // ids already on the page
const fromWeb = answer => !!answer?.sources.some(s => s.kind === 'web');
const down = () => pick('scroll').scrollTo({ top: 1e6, behavior: calm.matches ? 'auto' : 'smooth' });

function addQuestion(id, text) {
  asked.add(id);
  leaveStart();
  const box = el('div', 'mine'), bubble = el('div', 'q'), tools = el('div', 'tools');
  bubble.textContent = text;
  tools.append(tool('edit', PEN, 'Edit question', () => editQuestion(id, text, box)), copyQuestion(text));
  box.append(bubble, tools);
  pick('thread').append(box);
  down();
}

/* ---------- Copy or edit a question ---------- */
const COPY = '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2.5"/><path d="M15 9V6.5A2.5 2.5 0 0 0 12.5 4h-6A2.5 2.5 0 0 0 4 6.5v6A2.5 2.5 0 0 0 6.5 15H9"/></svg>';
const PEN = '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20l1-4.5L16 4.5l3.5 3.5L8.5 19 4 20zM13.5 7l3.5 3.5"/></svg>';
const TICK = '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 13l5 5 9-11"/></svg>';
const CROSS = '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7L7 17"/></svg>';

function tool(name, icon, label, click) {
  const button = el('button', 'icon ' + name, icon);
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.onclick = click;
  return button;
}

function copyQuestion(text) {
  const say = (icon, label) => { button.innerHTML = icon; button.title = label; button.setAttribute('aria-label', label); };
  const button = tool('copyq', COPY, 'Copy question', async () => {
    try { await navigator.clipboard.writeText(text); say(TICK, 'Copied'); } catch { say(CROSS, 'Copy blocked'); }
    setTimeout(() => say(COPY, 'Copy question'), 1300);
  });
  return button;
}

let closeEditor = () => {}; // only one question can be edited at a time

/* The new question takes the place of the old one. Everything after it goes too, because it was about the old question. */
function editQuestion(id, text, box) {
  if (asker.busy) return;
  closeEditor();
  const form = el('form', 'editor', '<textarea rows="1" aria-label="Edit your question"></textarea><div><p></p><button type="button" class="copy fill">Cancel</button><button type="submit" class="copy fill go">Ask again</button></div>');
  const input = form.querySelector('textarea'), fit = () => { input.style.height = 'auto'; input.style.height = input.scrollHeight + 'px'; };
  const later = [...box.parentNode.children].slice([...box.parentNode.children].indexOf(box) + 1);
  if (later.some(item => item.matches('.mine'))) form.querySelector('p').textContent = 'The questions below will be removed.';
  closeEditor = () => { form.remove(); box.classList.remove('editing'); closeEditor = () => {}; };
  const cancel = () => { closeEditor(); box.querySelector('.edit').focus(); };
  form.querySelector('[type=button]').onclick = cancel;
  input.oninput = () => { fit(); form.querySelector('.go').disabled = !input.value.trim(); };
  input.onkeydown = event => {
    if (event.key === 'Escape') cancel();
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); form.requestSubmit(); }
  };
  form.onsubmit = event => {
    event.preventDefault();
    const changed = input.value.trim();
    if (!changed || asker.busy || moving()) return;
    for (const item of [box, ...later]) item.remove();
    askQuestion(changed, id);
  };
  box.classList.add('editing');
  box.append(form);
  input.value = text;
  fit();
  input.focus({ preventScroll: true });
  form.scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
}

function addAnswer(turn, old = false, open = true) {
  answered.add(turn.id);
  const { text, found, sources } = turn.answer, web = fromWeb(turn.answer), box = el('article', web ? 'a web' : 'a'), say = el('p', 'say');
  if (old) box.classList.add('old'); // no animations after a refresh
  writeAnswer(say, text, sources);
  if (found) box.append(el('span', 'badge', !web ? PAGE + 'From your documents' : GLOBE + (sources.some(s => s.kind !== 'web') ? 'From your documents and the web' : 'From the web')));
  box.append(say);
  if (turn.note) {
    const note = el('p', 'backup');
    note.textContent = turn.note;
    box.append(note);
  }
  for (const source of sources) {
    const chart = source.kind === 'table' && bars(source);
    if (chart) box.append(chart);
  }
  if (sources.length) {
    const list = el('div', 'row');
    sources.forEach((source, i) => {
      const row = sourceRow(source, open && i === 0);
      row.style.setProperty('--i', i);
      list.append(row);
    });
    box.append(list, actions(turn));
  }
  pick('thread').append(box);
  down();
}

/* The answer appears word by word, and each [1] becomes a button that opens its source */
function writeAnswer(say, text, sources) {
  const words = text.split(/(\s+)/).filter(Boolean), delay = Math.min(22, 900 / words.length);
  words.forEach((word, i) => {
    if (/^\s+$/.test(word)) return say.append(word);
    const box = el('span', 'w');
    box.style.animationDelay = i * delay + 'ms';
    for (const part of word.split(/(\[\d+\])/).filter(Boolean)) { // "[1]." stays in one box, so the full stop can't wrap alone
      const source = sources.find(s => part === `[${s.number}]`);
      if (source) box.classList.add('has-cite');
      box.append(source ? citation(source) : part);
    }
    say.append(box);
  });
}

function citation(source) {
  const button = el('button', 'cite');
  button.type = 'button';
  button.textContent = source.number;
  button.title = placeOf(source);
  button.setAttribute('aria-label', `Open source ${source.number}: ${button.title}`);
  button.onclick = () => openSource(source);
  return button;
}

/* A PDF opens at the cited sentence, a table at the sheet that was used, a web page in a new tab */
function openSource(source, place = source.places?.[0]) {
  if (source.kind === 'web') return open(source.url, '_blank', 'noopener,noreferrer'), true;
  const doc = state.documents.find(d => d.name === (place ?? source).file_name);
  if (doc) openDocument(doc.id, place ? { sheet: place.sheet } : { page: source.page, text: source.excerpt[1] });
  return !!doc;
}

const placeOf = s => s.kind === 'table' ? s.places.map(p => p.title).join(' and ') : s.kind === 'web' ? s.site : `${s.file_name}, page ${s.page}`;
const sourceTitle = s => `[${s.number}] ${placeOf(s)}`;

function sourceRow(source, open) {
  const row = el('div', 'src', `<button type="button" aria-expanded="false">${PLUS}<span><i class="cite"></i></span></button><div><div></div></div>`);
  const button = row.firstChild, content = row.lastChild.firstChild;
  button.querySelector('.cite').textContent = source.number;
  button.querySelector('span').append(placeOf(source));
  if (source.kind === 'table') {
    content.append(...queryDetails(source), ...source.places.map(place => goTo('Open ' + place.title, () => openSource(source, place))));
  } else {
    const [before, key, after] = source.excerpt, mark = el('mark'), text = el('p');
    mark.textContent = key;
    text.append(before && before + ' ', mark, after && ' ' + after);
    if (source.kind === 'web') content.append(...(source.title === source.site ? [] : [heading(source.title)]), text, webLink(source));
    else content.append(text, goTo(`Open page ${source.page}`, () => openSource(source)));
  }
  button.onclick = () => button.setAttribute('aria-expanded', row.classList.toggle('open'));
  if (open) setTimeout(() => { button.click(); setTimeout(down, 380); }, 350);
  return row;
}

function heading(title) {
  const line = el('p', 'title');
  line.textContent = title;
  return line;
}

/* A real link, so its address can be seen, copied and opened like any other */
function webLink(source) {
  const link = el('a', 'goto');
  link.href = source.url; // web_search.py only lets http and https through
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.textContent = `Open ${source.site}`;
  return link;
}

function goTo(label, open) {
  const button = el('button', 'goto');
  button.type = 'button';
  button.textContent = label;
  button.onclick = () => { if (!open()) button.textContent = 'This document was deleted'; };
  return button;
}

function actions(turn) {
  const bar = el('div', 'acts'), copy = el('button', 'copy fill', '<span>Copy</span>');
  copy.type = 'button';
  const label = copy.querySelector('span'), liquid = new Liquid(copy);
  copy.onclick = async () => {
    let result = 'Copied';
    try { await navigator.clipboard.writeText(turn.answer.text); } catch { result = 'Copy blocked'; }
    label.textContent = result;
    liquid.tint(result === 'Copied' ? '--doc' : '--bad').level(1);
    setTimeout(() => { label.textContent = 'Copy'; liquid.level(0); }, 1300);
  };
  bar.append(copy);
  return bar;
}

/* ---------- Download the whole chat, with its sources, as one text file ---------- */
function turnAsText(turn, i) {
  const details = s => s.kind === 'table'
    ? [s.sql, '', s.columns.join(' | '), ...s.rows.map(row => row.map((value, i) => show(value, s.columns[i])).join(' | '))].join('\n')
    : [...(s.kind === 'web' ? [s.title, s.url] : []), s.excerpt.filter(Boolean).join(' ')].join('\n');
  const sources = turn.answer.sources.map(s => `${sourceTitle(s)}\n${details(s)}`);
  return [`Question ${i + 1}: ${turn.question}`, `Answer: ${turn.answer.text}`, ...(sources.length ? ['Sources:', ...sources] : []), turn.note || `Answered in ${state.mode} mode.`].join('\n\n');
}

function saveChat() {
  const now = new Date(), day = [now.getFullYear(), now.getMonth() + 1, now.getDate()].map(n => String(n).padStart(2, '0')).join('-');
  const text = [`DocuSeek chat, ${day}`, ...state.turns.map(turnAsText)].join(`\n\n${'-'.repeat(60)}\n\n`);
  const link = el('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  link.download = `docuseek-chat-${day}.txt`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
new Downloader(pick('download'), saveChat, 'Download chat');

const asker = new Asker(pick('ask'), {
  stop() { asker.halt(); send('stop'); },
  ask(text) {
    asker.input.value = '';
    askQuestion(text);
  },
});

/* edit is the ID of the question that this one replaces */
async function askQuestion(text, edit = null) {
  await arrived();
  const typing = edit || document.activeElement === asker.input;
  closeEditor();
  const id = send('ask', { text, edit });
  addQuestion(id, text);
  await followQuestion(id);
  if (typing) asker.input.focus({ preventScroll: true });
}

async function followQuestion(id) {
  const mark = el('div', 'running', '<canvas aria-hidden="true"></canvas>'); // shows under the question that the app is working
  pick('thread').append(mark);
  new Scene(mark.firstChild, 6).show(spark);
  down();
  await asker.follow(() => {
    if (state.question?.id !== id) return null;
    const answer = state.turns.find(t => t.id === id)?.answer;
    return { ...state.question, found: answer?.found, web: fromWeb(answer) };
  });
  mark.remove();
  drawTurns();
}

/* ---------- The open chat. Python decides which one it is, and this shows it from the start ---------- */
function showChat() {
  shown = state.chat;
  closeEditor();
  asker.halt(); // a question of the last chat keeps running in Python
  calmDown();
  emptyThread();
  rows.clear();
  pick('docs').replaceChildren();
  showFiles(false);
  showViewer(false);
  for (const turn of state.turns) {
    addQuestion(turn.id, turn.question);
    addAnswer(turn, true, turn === state.turns.at(-1));
  }
  const running = state.question?.state === 'running' && state.question;
  if (running) {
    addQuestion(running.id, running.name);
    followQuestion(running.id);
  }
  pick('scroll').scrollTo({ top: 1e6, behavior: 'instant' });
}

function emptyThread() {
  asked.clear();
  answered.clear();
  pick('thread').replaceChildren();
  pick('start').hidden = false;
  playStart();
}

/* ---------- The list of chats, for the mode that is on ---------- */
const BUBBLE = '<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h14a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 19 17h-7l-4.5 3.5V17H5a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 5 5z"/></svg>';

function drawChats() {
  const list = pick('chats'), key = JSON.stringify([state.chat, state.mode, state.chats]);
  if (list.dataset.key === key || list.querySelector('.confirm')) return; // don't redraw while a chat is being deleted
  list.dataset.key = key;
  pick('chatshead').hidden = !state.chats.length;
  pick('chatshead').textContent = `${state.mode} chats`;
  list.replaceChildren(...state.chats.map(chat => {
    const li = el('li'), kind = chat.kinds.length === 1 ? chat.kinds[0] : ''; // files of both types: no colour
    const open = el('button', 'open', (ICON[kind] ?? BUBBLE) + '<span class="t"><b></b><small></small></span>'), del = el('button', 'del', BIN);
    if (kind) li.dataset.kind = kind;
    open.type = del.type = 'button';
    open.querySelector('b').textContent = open.title = chat.name;
    open.querySelector('small').textContent = chat.running ? 'Answering' : count(chat.files, 'file') + (chat.questions ? `, ${count(chat.questions, 'question')}` : '');
    open.setAttribute('aria-current', chat.id === state.chat);
    open.onclick = () => {
      send('switch', { chat: chat.id }); // also for the open chat, because the last click may not have reached Python yet
      go('chat'); // on a phone, the list is on another page
    };
    del.setAttribute('aria-label', `Delete the chat ${chat.name}`);
    del.onclick = () => askToDelete(li, del, chat.name, {
      done() {
        send('delete', { chat: chat.id });
        const height = li.offsetHeight, gone = () => { li.remove(); drawChats(); };
        li.style.overflow = 'hidden';
        li.animate([{ height: `${height}px`, opacity: 1 }, { height: 0, opacity: 0 }], { duration: calm.matches ? 0 : 240, easing: 'ease-in-out', fill: 'forwards' }).finished.then(gone, gone);
      },
      closed: drawChats,
    });
    li.append(open, del);
    return li;
  }));
}

/* "Clear chat" keeps the documents. It asks once more, because the questions can't be brought back. */
let sure;
pick('clear').onclick = () => {
  const button = pick('clear');
  clearTimeout(sure);
  if (!button.classList.contains('sure')) {
    button.classList.add('sure');
    button.textContent = 'Clear this chat?';
    sure = setTimeout(calmDown, 3000);
    return;
  }
  calmDown();
  closeEditor();
  asker.halt();
  send('clear');
  emptyThread();
  draw();
};
function calmDown() {
  pick('clear').classList.remove('sure');
  pick('clear').textContent = 'Clear chat';
}

function drawTurns() {
  const clearing = waiting.some(e => e.type === 'clear');
  pick('clear').hidden = clearing || (!state.turns.length && !asker.busy);
  pick('download').hidden = clearing || !state.turns.length;
  if (asker.busy || clearing) return; // the answer appears when the search animation ends
  for (const turn of state.turns) {
    if (!asked.has(turn.id)) addQuestion(turn.id, turn.question);
    if (!answered.has(turn.id)) addAnswer(turn);
  }
}

function drawSuggestions() {
  const row = pick('try'), key = state.suggestions.join('\n');
  if (row.dataset.key === key) return;
  row.dataset.key = key;
  row.replaceChildren(...state.suggestions.map((text, i) => {
    const button = el('button');
    button.style.setProperty('--i', i);
    button.type = 'button';
    button.textContent = text;
    button.onclick = () => {
      if (asker.busy) return;
      asker.input.value = text;
      asker.live();
      pick('ask').requestSubmit();
    };
    return button;
  }));
}

/* ---------- Cloud or Private ---------- */
const HINT = {
  Cloud: () => `${state.cloud.name} writes the answers. If it fails, the model on this laptop takes over.`,
  Private: () => 'The model runs on this laptop. Only web searches go online.',
};
const NOTE = {
  Cloud: () => `Your question and the matching text or rows are sent to ${state.cloud.sentTo}.`,
  Private: () => "Your files never leave this laptop. Only questions they can't answer are searched online.",
};

/* from: the button that was clicked. The new look grows out of it. */
function setRoom(room, from) {
  if (root.dataset.room === room) return;
  remember.set('room', room);
  const change = () => {
    root.dataset.room = room;
    colourSidebar();
    furnish();
    dispatchEvent(new Event('themechange'));
  };
  from ? reveal(from, change) : change();
}
function furnish() { asker.input.placeholder = inPrivate() ? 'Ask in private' : 'Ask your documents'; }
furnish();

function drawMode(mode = state.mode, problem = state.modeProblem, from) {
  setRoom(mode === 'Private' ? 'private' : 'cloud', from);
  for (const b of pick('mode').querySelectorAll('button')) b.setAttribute('aria-pressed', b.dataset.mode === mode);
  const hint = pick('modehint'), text = problem || HINT[mode]();
  hint.classList.toggle('bad', !!problem);
  if (hint.textContent !== text) hint.textContent = text;
  pick('note').textContent = NOTE[mode]();
}

segment(pick('mode'), 'aria-pressed');
pick('mode').onclick = e => {
  const button = e.target.closest('button'), mode = button?.dataset.mode;
  if (!mode || !state || button.getAttribute('aria-pressed') === 'true') return; // state.mode can be one click behind
  send('mode', { mode });
  drawMode(mode, '', button); // move the switch at once; Python confirms it a moment later
};

/* ---------- Start screen ---------- */
for (const id of ['startadd', 'startsample']) new Liquid(pick(id), { level: id === 'startadd' ? 1 : 0 });
const START = { // without files, and with files
  cloud: [
    ['Ask your documents anything', 'Add a PDF, CSV or Excel file and see where every answer comes from.'],
    ['What do you want to know?', 'Ask a question below. Every answer shows where it came from.'],
  ],
  private: [
    ['Between you and this laptop', 'Add the files you would not upload anywhere. A model on this laptop reads them.'],
    ['Your files stay on this laptop', 'A model on this laptop reads them and writes the answers.'],
  ],
};

function drawStart() {
  const [head, text] = START[root.dataset.room][state.documents.length ? 1 : 0];
  if (pick('starthead').textContent !== head) {
    pick('starthead').textContent = head;
    pick('starttext').textContent = text;
    if (!calm.matches) for (const id of ['starthead', 'starttext']) pick(id).animate([{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }], { duration: 450, easing: 'ease-out' });
  }
  pick('startacts').hidden = state.documents.length > 0;
}

function leaveStart() {
  if (pick('start').hidden) return;
  pick('start').hidden = true;
  stopStart();
}
playStart();

function draw() {
  drawStart();
  drawDocuments();
  drawChats();
  drawTurns();
  drawSuggestions();
  if (!waiting.some(e => e.type === 'mode')) drawMode();
  nextUpload();
}

/* ---------- Views, sidebar and theme ---------- */
const remember = {
  get(key) { try { return localStorage.getItem('docuseek-' + key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem('docuseek-' + key, value); } catch { /* private window */ } },
};

function go(view) {
  document.body.dataset.view = view;
  for (const b of document.querySelectorAll('[data-go]')) b.setAttribute('aria-current', b.dataset.go === view);
}
for (const b of document.querySelectorAll('[data-go]')) b.onclick = () => go(b.dataset.go);
go('chat');
segment($('nav'), 'aria-current');

function setSidebar(open) {
  document.body.classList.toggle('closed', !open);
  pick('side').setAttribute('aria-expanded', open);
  pick('side').setAttribute('aria-label', open ? 'Close the sidebar' : 'Open the sidebar');
}
const sidebarOpen = () => !document.body.classList.contains('closed');
setSidebar(remember.get('sidebar') !== 'closed');
pick('side').onclick = () => {
  folded = false;
  setSidebar(!sidebarOpen());
  remember.set('sidebar', sidebarOpen() ? 'open' : 'closed');
};

/* On medium screens the sidebar folds away while a document is open, and comes back afterwards */
let folded = false;
function makeRoom(viewing) {
  if (viewing && medium.matches && sidebarOpen()) { folded = true; setSidebar(false); }
  if (!viewing && folded) { folded = false; setSidebar(true); }
}

/* Drag the line between the document and the chat, or use the arrow keys on it. CSS keeps room for the chat. */
const divider = pick('divider'), MIN_VIEW = 340;
function setViewWidth(width) {
  width ? document.body.style.setProperty('--wide', `${Math.max(MIN_VIEW, Math.round(width))}px`) : document.body.style.removeProperty('--wide');
  remember.set('view', width ? Math.max(MIN_VIEW, Math.round(width)) : '');
}
const viewWidth = () => pick('viewer').getBoundingClientRect().width;
setViewWidth(Number(remember.get('view')));
divider.onpointerdown = e => {
  if (e.button) return;
  divider.setPointerCapture(e.pointerId);
  document.body.classList.add('sizing');
};
divider.onpointermove = e => { if (divider.hasPointerCapture(e.pointerId)) setViewWidth(e.clientX - pick('viewer').getBoundingClientRect().left); };
divider.onlostpointercapture = () => document.body.classList.remove('sizing');
divider.ondblclick = () => setViewWidth(0);
divider.onkeydown = e => {
  const step = { ArrowLeft: -40, ArrowRight: 40 }[e.key];
  if (step) { e.preventDefault(); setViewWidth(viewWidth() + step); }
};

const dark = matchMedia('(prefers-color-scheme: dark)');
const isDark = () => root.dataset.theme ? root.dataset.theme === 'dark' : dark.matches;
const paint = () => document.body.classList.toggle('night', isDark());
if (remember.get('theme')) root.dataset.theme = remember.get('theme');
pick('theme').onclick = () => reveal(pick('theme'), () => {
  root.dataset.theme = isDark() ? 'light' : 'dark';
  remember.set('theme', root.dataset.theme);
  paint();
  dispatchEvent(new Event('themechange'));
});

/* A new look, for the theme or for Private, grows out of the button as a circle */
function reveal(button, change) {
  if (!document.startViewTransition || calm.matches) return change();
  const { left, top, width, height } = button.getBoundingClientRect(), x = left + width / 2, y = top + height / 2;
  const size = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  document.startViewTransition(change).ready.then(() => root.animate(
    { clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${size}px at ${x}px ${y}px)`] },
    { duration: 650, easing: 'cubic-bezier(.4,0,.2,1)', pseudoElement: '::view-transition-new(root)' },
  )).catch(() => {});
}
dark.onchange = paint;
paint();

post('streamlit:componentReady', { apiVersion: 1 });
post('streamlit:setFrameHeight', { height: 800 }); // ui.py stretches the frame to fill the window
