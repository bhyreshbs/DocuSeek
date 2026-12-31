/* The document viewer. Python draws a PDF page only when it is about to scroll into view.
   table.js shows CSV and Excel files here. app.js, loaded last, provides send(), state and rows. */

const viewer = {
  id: null,           // the open document
  kind: 'PDF',        // or 'TABLE'
  request: 0,         // the event number of the last "open"
  drawn: 0,           // the last "open" that is on the page
  laidOut: null,      // the document whose pages are laid out
  sheets: [],
  zoom: 1,
  images: new Map(),  // "document/page" -> image
  wanted: new Set(),  // visible pages that still need an image
  pending: 0,         // the "pages" event being answered
};
const MAX_IMAGES = 60;
const pagesBox = document.getElementById('pages');
const imageKey = page => `${viewer.id}/${page}`;

function openDocument(id, { page = 1, text = '', sheet = 0 } = {}) {
  const doc = state.documents.find(d => d.id === id);
  if (!doc) return;
  if (viewer.id !== id) {
    pagesBox.replaceChildren(el('div', 'sheet blank'));
    Object.assign(viewer, { laidOut: null, sheets: [], pending: 0 });
    viewer.wanted.clear();
  }
  Object.assign(viewer, { id, kind: doc.kind });
  pagesBox.classList.toggle('table', doc.kind === 'TABLE');
  for (const button of ['zoomin', 'zoomout']) document.getElementById(button).hidden = doc.kind === 'TABLE';
  if (doc.kind === 'PDF') document.getElementById('sheets').hidden = true;
  document.getElementById('viewpage').textContent = doc.kind === 'PDF' ? `Page ${page} of ${doc.pages}` : about(doc);
  viewer.request = send('open', { id, page, text, sheet });
  showViewer(true);
}

function showViewer(open) {
  if (!open) viewer.id = null;
  document.body.classList.toggle('viewing', open);
  document.getElementById('viewer').inert = !open;
  makeRoom(open); // in app.js: folds the sidebar away on medium screens
  placeFiles(open); // in app.js: the files button becomes the title of the document
  markOpenRow();
}

function markOpenRow() {
  for (const [id, li] of rows) li.classList.toggle('active', id === viewer.id); // CSS hides the eye of the open file
  colourSidebar(); // in app.js
}

/* Called for every new state from Python. Returns true if new pages or rows arrived. */
function drawViewer() {
  const fresh = state.parts.filter(part => part.n > partsSeen);
  for (const image of fresh.filter(part => part.src)) {
    viewer.images.set(`${image.id}/${image.page}`, image.src);
    if (image.id === viewer.id) showImage(image.page);
  }
  if (fresh.some(image => image.n === viewer.pending)) viewer.pending = 0;
  forgetOldImages();

  const next = state.viewer;
  if (next && next.n === viewer.request && next.n !== viewer.drawn) {
    viewer.drawn = next.n;
    const sameDocument = viewer.laidOut === next.id;
    if (next.kind === 'TABLE') {
      viewer.laidOut = next.id;
      layOutTables(next);
    } else {
      if (!sameDocument) layOut(next);
      highlight(next, sameDocument);
    }
  }
  for (const part of fresh) if (part.rows && part.id === viewer.id) addRows(part);
  askForPages();
  return fresh.length > 0;
}

const seePages = new IntersectionObserver(entries => {
  for (const { target, isIntersecting } of entries) {
    const page = Number(target.dataset.page);
    target.near = isIntersecting;
    if (isIntersecting && !target.querySelector('img')) {
      viewer.images.has(imageKey(page)) ? showImage(page) : viewer.wanted.add(page);
    } else viewer.wanted.delete(page);
  }
  askForPages();
}, { root: pagesBox, rootMargin: '60% 0px' });

function layOut({ id, sizes }) {
  seePages.disconnect();
  viewer.laidOut = id;
  viewer.sheets = sizes.map(([width, height], i) => {
    const sheet = el('div', 'sheet');
    sheet.dataset.page = i + 1;
    sheet.style.aspectRatio = `${width} / ${height}`;
    sheet.style.setProperty('--i', Math.min(i, 4));
    return sheet;
  });
  pagesBox.replaceChildren(...viewer.sheets);
  viewer.sheets.forEach(sheet => seePages.observe(sheet));
}

function showImage(page) {
  const sheet = viewer.sheets[page - 1];
  if (!sheet || sheet.querySelector('img')) return;
  const image = el('img');
  image.alt = `Page ${page}`;
  image.draggable = false;
  image.src = viewer.images.get(imageKey(page));
  image.decode().catch(() => {}).then(() => sheet.classList.add('ready'));
  sheet.prepend(image);
  viewer.wanted.delete(page);
}

function askForPages() {
  if (viewer.pending || !viewer.wanted.size || !viewer.id) return;
  const pages = [...viewer.wanted].sort((a, b) => Math.abs(a - currentPage()) - Math.abs(b - currentPage())).slice(0, 2);
  viewer.pending = send('pages', { id: viewer.id, pages });
}

function forgetOldImages() {
  for (const key of viewer.images.keys()) {
    if (viewer.images.size <= MAX_IMAGES) return;
    const [id, page] = key.split('/'), sheet = id === viewer.id && viewer.sheets[page - 1];
    if (sheet?.near) continue;
    if (sheet) { sheet.querySelector('img')?.remove(); sheet.classList.remove('ready'); }
    viewer.images.delete(key);
  }
}

/* Scroll to the page and draw the highlight over the cited sentence, line by line */
function highlight({ page, boxes }, smooth) {
  pagesBox.querySelectorAll('.found').forEach(mark => mark.remove());
  const sheet = viewer.sheets[page - 1];
  if (!sheet) return;
  boxes.forEach(([left, top, width, height], i) => {
    const mark = el('i', 'found');
    mark.style.cssText = `left:${left * 100}%;top:${top * 100}%;width:${width * 100}%;height:${height * 100}%;--i:${i}`;
    sheet.append(mark);
  });
  const offset = boxes.length ? boxes[0][1] * sheet.offsetHeight - pagesBox.clientHeight * .3 : -16;
  pagesBox.scrollTo({ top: sheet.offsetTop + offset, behavior: smooth && !calm.matches ? 'smooth' : 'auto' });
}

function currentPage() {
  const middle = pagesBox.scrollTop + pagesBox.clientHeight / 2;
  const at = viewer.sheets.findIndex(sheet => sheet.offsetTop + sheet.offsetHeight >= middle);
  return at < 0 ? Math.max(1, viewer.sheets.length) : at + 1;
}

function setZoom(zoom) {
  const middle = (pagesBox.scrollTop + pagesBox.clientHeight / 2) / pagesBox.scrollHeight;
  viewer.zoom = clamp(zoom, 1, 2.5);
  pagesBox.style.setProperty('--zoom', viewer.zoom);
  pagesBox.scrollTop = middle * pagesBox.scrollHeight - pagesBox.clientHeight / 2;
  document.getElementById('zoomout').disabled = viewer.zoom <= 1;
  document.getElementById('zoomin').disabled = viewer.zoom >= 2.5;
}

pagesBox.addEventListener('scroll', () => {
  if (viewer.sheets.length) document.getElementById('viewpage').textContent = `Page ${currentPage()} of ${viewer.sheets.length}`;
}, { passive: true });
document.getElementById('zoomin').onclick = () => setZoom(viewer.zoom + .5);
document.getElementById('zoomout').onclick = () => setZoom(viewer.zoom - .5);
document.getElementById('viewclose').onclick = () => showViewer(false);
addEventListener('keydown', e => { if (e.key === 'Escape' && viewer.id) showViewer(false); });
setZoom(1);
