/* Tables: the spreadsheet view in the document viewer, and the result, chart and SQL under an answer.
   Loaded after viewer.js. Rows arrive in parts while you scroll, so large files open at once. */

const grid = { sheets: [], sheet: 0, loaded: 0, pending: 0, body: null };

/* ---------- In the document viewer ---------- */
function layOutTables({ sheets, sheet }) {
  grid.sheets = sheets;
  showSheet(sheet);
}

function showSheet(number) {
  const { columns } = grid.sheets[number], table = el('table', 'grid'), head = el('tr');
  Object.assign(grid, { sheet: number, loaded: 0, pending: 0, body: el('tbody') });
  for (const column of columns) {
    const th = el('th', column.number ? 'num' : '');
    th.textContent = column.label;
    head.append(th);
  }
  table.append(el('thead'), grid.body);
  table.tHead.append(head);
  pagesBox.replaceChildren(table);
  pagesBox.scrollTo(0, 0);
  document.getElementById('viewpage').textContent = `${countRows(grid.sheets[number].rows)}, ${count(columns.length, 'column')}`;
  drawTabs();
  askForRows();
}

const countRows = n => `${n.toLocaleString('en-US')} ${n === 1 ? 'row' : 'rows'}`;

function drawTabs() {
  const tabs = document.getElementById('sheets');
  tabs.hidden = grid.sheets.length < 2;
  tabs.replaceChildren(...grid.sheets.map((sheet, i) => {
    const button = el('button');
    button.type = 'button';
    button.textContent = sheet.name;
    button.setAttribute('aria-pressed', i === grid.sheet);
    button.onclick = () => showSheet(i);
    return button;
  }));
}

function askForRows() {
  const { sheet, loaded, pending } = grid, nearEnd = pagesBox.scrollTop + pagesBox.clientHeight * 2.5 > pagesBox.scrollHeight;
  if (viewer.kind === 'TABLE' && viewer.id && !pending && nearEnd && loaded < grid.sheets[sheet].rows) {
    grid.pending = send('rows', { id: viewer.id, sheet, offset: loaded });
  }
}

function addRows({ n, rows }) {
  if (n !== grid.pending) return; // an answer for a sheet that isn't open any more
  grid.pending = 0;
  const { columns } = grid.sheets[grid.sheet];
  grid.body.append(...rows.map((row, i) => {
    const tr = el('tr');
    if (grid.loaded + i < 20) tr.style.setProperty('--i', grid.loaded + i); // only the first rows slide in
    else tr.className = 'still';
    tr.append(...row.map((value, c) => gridCell(value, columns[c].number)));
    return tr;
  }));
  // the first column stays in view while you scroll sideways, unless it is too wide for that
  if (!grid.loaded) { const table = grid.body.parentNode; table.classList.toggle('pin', table.tHead.rows[0].cells[0].offsetWidth < 190); }
  grid.loaded += rows.length;
  if (rows.length) askForRows();
}

function gridCell(value, number) {
  const td = el('td', number ? 'num' : '');
  td.textContent = value;
  if (value.length > 40) td.title = value;
  return td;
}

pagesBox.addEventListener('scroll', askForRows, { passive: true });

/* ---------- Under an answer ---------- */
const isNumber = value => typeof value === 'number';
const ID_COLUMN = /(^|_)(id|code|no|number|phone|zip|postcode|year)(_|$)/i; // never write these as 12,345
const show = (value, column = '') => value === null ? ''
  : isNumber(value) && Math.abs(value) >= 10000 && !ID_COLUMN.test(column) ? value.toLocaleString('en-US', { maximumFractionDigits: 4 }) : String(value);
const SHOWN_ROWS = 8;

/* A name and one number per row make a chart */
function bars(source) {
  const { rows, columns } = source;
  const fits = columns.length === 2 && rows.length > 1 && rows.length <= 12 && !source.more
    && rows.every(([name, value]) => name !== null && isNumber(value) && value >= 0);
  if (!fits) return null;
  const top = Math.max(...rows.map(row => row[1])), box = el('div', 'bars');
  if (!top) return null;
  // Sorted from the smallest up means the question was about the lowest, so highlight that one
  const lowestFirst = rows.every((row, i) => !i || rows[i - 1][1] <= row[1]);
  const answer = lowestFirst ? rows[0][1] : top;
  rows.forEach(([name, value], i) => {
    const line = el('div', value === answer ? 'top' : ''), label = el('span'), track = el('b'), bar = el('i'), number = el('span');
    label.textContent = label.title = name;
    number.textContent = show(value, columns[1]);
    bar.style.width = value / top * 100 + '%';
    bar.style.setProperty('--i', i);
    track.append(bar);
    line.append(label, track, number);
    box.append(line);
  });
  return box;
}

/* The query, and the rows it returned unless the chart already shows them */
function queryDetails(source) {
  const code = el('code');
  code.textContent = source.sql;
  if (bars(source)) return [code];
  const table = el('table', 'grid small'), wrap = el('div', 'wrap'), head = el('tr'), body = el('tbody');
  const numbers = source.columns.map((_, i) => source.rows.every(row => row[i] === null || isNumber(row[i])));
  head.append(...source.columns.map((name, i) => {
    const th = el('th', numbers[i] ? 'num' : '');
    th.textContent = name.replaceAll('_', ' ');
    return th;
  }));
  body.append(...source.rows.slice(0, SHOWN_ROWS).map(row => {
    const tr = el('tr', 'still');
    tr.append(...row.map((value, i) => gridCell(show(value, source.columns[i]), numbers[i])));
    return tr;
  }));
  table.append(el('thead'), body);
  table.tHead.append(head);
  wrap.append(table);
  const parts = [code, wrap], hidden = source.rows.length - SHOWN_ROWS;
  if (hidden > 0) {
    const more = el('p');
    more.textContent = source.more ? 'More rows are not shown.' : `And ${countRows(hidden).replace(/ /, ' more ')}.`;
    parts.push(more);
  }
  return parts;
}
