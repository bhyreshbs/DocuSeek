/* The start screen: small shapes form pages, are read, gather into passages, and become an answer.
   It uses the same Scene class as the upload and search animations. */

const startSheets = (i, w, h, s, t) => {
  const page = i / 32 | 0, k = i % 32, line = k >> 2, col = k & 3, parts = PAT[(line + page) % 3];
  const gap = Math.min(170, w / 3), width = gap * .68, inner = width * (line % 4 === 3 ? .6 : 1);
  let left = w / 2 + (page - 1) * gap - width / 2;
  for (let j = 0; j < col; j++) left += parts[j] * inner;
  const size = parts[col] * inner - 4, x = left + size / 2;
  return { x, y: h / 2 + (line - 3.5) * 17, w: size, h: 5, r: 3, on: Math.abs(x - startLensX(w, t)) < 30 ? 1 : 0 };
};
const startLensX = (w, t) => w / 2 + Math.sin(t * 1.1) * Math.min(220, w / 2 - 46);
const startLens = (box, w, h, s, t, g) => {
  const x = startLensX(w, t), y = h / 2 + Math.cos(t * 1.7) * 14;
  g.strokeStyle = css('--ink'); g.lineWidth = 2.4; g.lineCap = 'round';
  g.beginPath(); g.arc(x, y, 34, 0, 7); g.moveTo(x + 25, y + 25); g.lineTo(x + 42, y + 42); g.stroke();
};
const startWave = (i, w, h, s, t) => {
  const n = i >> 2;
  return { x: w / 2 + (n - 11.5) * Math.min(20, w / 26), y: h / 2 + Math.sin(t * 2.4 + n * .42) * 26, w: 11, h: 11, r: 6, on: 1 };
};
const startAnswer = (i, w, h) => { // 4 lines of 6 words, each word made of 4 shapes
  const line = i / 24 | 0, word = i % 24 >> 2, part = i & 3, step = Math.min(440, w - 20) * (line === 3 ? .55 : 1) / 6;
  const size = (step - 7) / 4, left = w / 2 - Math.min(440, w - 20) / 2;
  return { x: left + word * step + (part + .5) * size, y: h / 2 + (line - 1.5) * 26, w: size + (part < 3 ? 5 : 0), h: 9, r: 3, on: line === 1 || (line === 2 && word < 2) ? 1 : 0 };
};

const startScene = new Scene(document.getElementById('startart'), 96);
let startTimer;
function playStart(step = 0) {
  clearTimeout(startTimer);
  const [shape, over, ms] = [[startSheets, startLens, 5200], [startWave, null, 2800], [startAnswer, null, 3000]][step % 3];
  startScene.show(shape, { over });
  if (!calm.matches) startTimer = setTimeout(playStart, ms, step + 1);
}
function stopStart() { clearTimeout(startTimer); startScene.stop(); }
