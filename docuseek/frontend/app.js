/* Connects the page to Python.
   Python sends the whole screen as `state` (see Session.view in session.py), and draw() applies it.
   The page sends events back with send(). Text from files and answers is always added as plain
   text, never as HTML, so a document can't inject code into the page. */

let state = null;
const pick = id => document.getElementById(id);

/* ---------- Talking to Streamlit ---------- */
const post = (type, data) => parent.postMessage({ isStreamlitMessage: true, type, ...data }, '*');
const UPDATE_MS = 200;      // how often to ask for progress while something is running
let waiting = [];          // events Python hasn't confirmed yet
let lastEvent = Date.now(); // event numbers only go up, even after a reload

function send(type, data = {}) {
  lastEvent = Math.max(lastEvent + 1, Date.now());
  waiting.push({ n: lastEvent, type, ...data });
  sync();
  return lastEvent;
}

/* Every message makes Python handle the waiting events and send back the newest state */
function sync() {
  post('streamlit:setComponentValue', { value: { events: waiting, time: performance.now() }, dataType: 'json' });
}
setInterval(() => { if (state?.busy && !waiting.length) sync(); }, UPDATE_MS);

addEventListener('message', event => {
  if (event.source !== parent || event.data.type !== 'streamlit:render') return;
  state = event.data.args.state;
  const left = waiting.filter(e => e.n > state.ack);
  if (left.length < waiting.length) {
    waiting = left;
    sync(); // forget confirmed events, so an uploaded file isn't sent again
  }
  draw();
});

/* ---------- Documents ---------- */
const rows = new Map(); // document id -> its list item
const about = d => d.kind === 'PDF'
  ? `${d.a} ${d.a === 1 ? 'page' : 'pages'}, ${d.b} ${d.b === 1 ? 'passage' : 'passages'}`
  : `${d.b} rows, ${d.a} columns`;

function addRow(doc, fresh, before) {
  const li = el('li', fresh ? 'in' : ''), paper = el('div', 'paper', '<span class="t"><b></b><small></small></span>');
  const del = el('button', 'del fill', BIN), small = paper.querySelector('small');
  paper.querySelector('b').textContent = paper.title = doc.name;
  small.textContent = about(doc);
  del.type = 'button';
  del.setAttribute('aria-label', 'Hold to delete ' + doc.name);
  li.append(paper, del);
  before ? before.replaceWith(li) : fresh ? pick('docs').prepend(li) : pick('docs').append(li);
  rows.set(doc.id, li);

  let hint;
  holdToDelete(del, () => li.querySelector('.paper'), {
    tap() {
      small.textContent = 'Hold the bin to delete';
      clearTimeout(hint);
      hint = setTimeout(() => small.textContent = about(doc), 1800);
    },
    done() {
      rows.delete(doc.id);
      send('remove', { id: doc.id });
      li.innerHTML = '<div class="undo"><span></span><button type="button">Undo</button><i></i></div>';
      li.querySelector('span').textContent = doc.name + ' deleted';
      const gone = setTimeout(() => {
        send('forget', { id: doc.id });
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

const drawEmpty = () => pick('nodocs').hidden = pick('docs').children.length > 0;

function drawDocuments() {
  if (!waiting.length) { // otherwise Python's list doesn't include the latest click yet
    const ids = new Set(state.documents.map(d => d.id));
    for (const [id, li] of rows) if (!ids.has(id)) { li.remove(); rows.delete(id); }
    // a new document stays hidden until its upload animation ends
    const hidden = uploading && state.upload?.id === uploading ? state.upload.result : null;
    for (const doc of state.documents) if (!rows.has(doc.id) && doc.id !== hidden) addRow(doc, true);
  }
  drawEmpty();
  pick('sample').hidden = state.hasSample;
}

/* ---------- Uploads: one at a time, the rest wait in a queue ---------- */
const queue = [];
let uploading = 0; // the event number of the current upload
const uploader = new Uploader(pick('up'), { pick: () => pick('file').click(), drop: addFiles });
const kindOf = name => name.toLowerCase().endsWith('.pdf') ? 'PDF' : 'TABLE';

function addFiles(files) {
  queue.push(...files);
  nextUpload();
}

async function nextUpload() {
  if (uploading || !queue.length || !state) return;
  uploading = 1;
  const file = queue.shift(), entry = { name: file.name, kind: kindOf(file.name) };
  let ok = false;
  if (file.size > state.maxFileMb * 1024 * 1024) {
    uploader.open(entry);
    uploader.fail(`This file is larger than ${state.maxFileMb} MB.`);
  } else {
    uploading = file.sample ? send('sample') : send('upload', { name: file.name, data: await toBase64(file) });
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

pick('file').onchange = e => { addFiles([...e.target.files]); e.target.value = ''; };
pick('sample').onclick = () => addFiles([{ name: 'bluepeak_handbook.pdf', size: 0, sample: true }]);
uploader.box.querySelector('.up-retry').addEventListener('click', () => {
  queue.length ? nextUpload() : pick('file').click();
});

/* ---------- Chat ---------- */
const PAGE = '<svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h8l4 4v14H6zM9 12h6M9 16h4"/></svg>';
const PLUS = '<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6v12M6 12h12"/></svg>';
const asked = new Set(), answered = new Set(); // ids already on the page
const down = () => pick('scroll').scrollTo({ top: 1e6, behavior: calm.matches ? 'auto' : 'smooth' });

function addQuestion(id, text) {
  asked.add(id);
  pick('hello').hidden = true;
  const bubble = el('div', 'q');
  bubble.textContent = text;
  pick('thread').append(bubble);
  down();
}

function addAnswer(turn) {
  answered.add(turn.id);
  const { text, found, sources } = turn.answer, box = el('article', 'a'), say = el('p', 'say');
  say.textContent = text;
  if (found) box.append(el('span', 'badge', PAGE + 'From your documents'));
  box.append(say);
  if (sources.length) {
    const list = el('div', 'row');
    sources.forEach((source, i) => list.append(sourceRow(source, i === 0)));
    box.append(list, actions(turn));
  }
  pick('thread').append(box);
  down();
}

const sourceTitle = s => `[${s.number}] ${s.file_name}, page ${s.page}`;

function sourceRow(source, open) {
  const row = el('div', 'src', `<button type="button" aria-expanded="false">${PLUS}<span></span></button><div><div><p></p></div></div>`);
  const button = row.firstChild, [before, key, after] = source.excerpt, mark = el('mark');
  button.querySelector('span').textContent = sourceTitle(source);
  mark.textContent = key;
  row.querySelector('p').append(before && before + ' ', mark, after && ' ' + after);
  button.onclick = () => button.setAttribute('aria-expanded', row.classList.toggle('open'));
  if (open) setTimeout(() => { button.click(); setTimeout(down, 380); }, 350);
  return row;
}

function actions(turn) {
  const bar = el('div', 'acts'), download = el('div', 'dl'), copy = el('button', 'copy fill', '<span>Copy</span>');
  new Downloader(download, () => save(turn));
  copy.type = 'button';
  const label = copy.querySelector('span'), liquid = new Liquid(copy);
  copy.onclick = async () => {
    let result = 'Copied';
    try { await navigator.clipboard.writeText(turn.answer.text); } catch { result = 'Copy blocked'; }
    label.textContent = result;
    liquid.tint(result === 'Copied' ? '--doc' : '--bad').level(1);
    setTimeout(() => { label.textContent = 'Copy'; liquid.level(0); }, 1300);
  };
  bar.append(download, copy);
  return bar;
}

/* Save the answer and its sources as a text file */
function save(turn) {
  const sources = turn.answer.sources.map(s => `${sourceTitle(s)}\n${s.excerpt.filter(Boolean).join(' ')}`);
  const text = [`Question: ${turn.question}`, `Answer: ${turn.answer.text}`, 'Sources:', ...sources, `Answered in ${turn.mode} mode by DocuSeek.`].join('\n\n');
  const link = el('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  link.download = 'docuseek-answer.txt';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

const asker = new Asker(pick('ask'), {
  stop() { asker.halt(); send('stop'); },
  async ask(text) {
    const typing = document.activeElement === asker.input;
    const id = send('ask', { text });
    addQuestion(id, text);
    asker.input.value = '';
    await asker.follow(() => {
      if (state.question?.id !== id) return null;
      return { ...state.question, found: state.turns.find(t => t.id === id)?.answer.found };
    });
    drawTurns();
    if (typing) asker.input.focus({ preventScroll: true });
  },
});

function drawTurns() {
  if (asker.busy) return; // the answer appears when the search animation ends
  for (const turn of state.turns) {
    if (!asked.has(turn.id)) addQuestion(turn.id, turn.question);
    if (!answered.has(turn.id)) addAnswer(turn);
  }
}

function drawSuggestions() {
  const row = pick('try'), key = state.suggestions.join('\n');
  if (row.dataset.key === key) return;
  row.dataset.key = key;
  row.replaceChildren(...state.suggestions.map(text => {
    const button = el('button');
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
  Cloud: 'Gemini writes the answers.',
  Private: 'Answers are made on this laptop. Web searches still go online.',
};
const NOTE = {
  Cloud: 'Your question and the matching text are sent to Google.',
  Private: 'Your documents stay on this laptop. The first answer can take over a minute.',
};

function drawMode(mode = state.mode, problem = state.modeProblem) {
  for (const b of pick('mode').querySelectorAll('button')) b.setAttribute('aria-pressed', b.dataset.mode === mode);
  const hint = pick('modehint'), text = problem || HINT[mode];
  hint.classList.toggle('bad', !!problem);
  if (hint.textContent !== text) hint.textContent = text;
  pick('note').textContent = NOTE[mode];
}

segment(pick('mode'), 'aria-pressed');
pick('mode').onclick = e => {
  const mode = e.target.closest('button')?.dataset.mode;
  if (!mode || mode === state?.mode) return;
  send('mode', { mode });
  drawMode(mode, ''); // move the switch at once; Python confirms it a moment later
};

function draw() {
  drawDocuments();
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
  remember.set('sidebar', open ? 'open' : 'closed');
}
setSidebar(remember.get('sidebar') !== 'closed');
pick('side').onclick = () => setSidebar(document.body.classList.contains('closed'));

const dark = matchMedia('(prefers-color-scheme: dark)');
const isDark = () => root.dataset.theme ? root.dataset.theme === 'dark' : dark.matches;
const paint = () => document.body.classList.toggle('night', isDark());
if (remember.get('theme')) root.dataset.theme = remember.get('theme');
pick('theme').onclick = () => {
  root.dataset.theme = isDark() ? 'light' : 'dark';
  remember.set('theme', root.dataset.theme);
  paint();
};
dark.onchange = paint;
paint();

post('streamlit:componentReady', { apiVersion: 1 });
post('streamlit:setFrameHeight', { height: 800 }); // ui.py stretches the frame to fill the window
