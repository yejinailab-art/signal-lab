// Draws the demo clip from real program output.
//   node tools/capture.mjs OUT.mp4            full clip (needs ffmpeg)
//   node tools/capture.mjs --still 12.5 X.png one frame
import { execFileSync, spawn } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createCanvas, GlobalFonts } from '@napi-rs/canvas'

const here = dirname(fileURLToPath(import.meta.url))
const root = join(here, '..')
const dataFile = join(here, 'out', 'clip.json')
mkdirSync(dirname(dataFile), { recursive: true })
execFileSync(process.env.PYTHON ?? 'python3', [join(here, 'dump_clip_data.py'), dataFile], {
  env: { ...process.env, PYTHONPATH: join(root, 'src') },
  stdio: 'inherit',
})
const D = JSON.parse(readFileSync(dataFile, 'utf8'))

const fonts = join(dirname(createRequire(import.meta.url).resolve('pretendard/package.json')), 'dist/public/static')
for (const [file, name] of [['Medium', 'P5'], ['Bold', 'P7'], ['ExtraBold', 'P8']]) {
  GlobalFonts.registerFromPath(join(fonts, `Pretendard-${file}.otf`), name)
}

const W = 1080, H = 1350, FPS = 30, LENGTH = 23
const canvas = createCanvas(W, H)
const g = canvas.getContext('2d')
const C = { paper: '#EDF1F4', rule: '#DDE5EA', card: '#FFFFFF', ink: '#14212B', soft: '#51626F',
  line: '#B9C6CF', buy: '#2459D6', sell: '#E0621B', stop: '#B3261E' }

// Scene times in seconds.
const S1 = { from: 0, draw: 0.05, dur: 5.2, to: 6.1 }
const S2 = { from: 6.1, draw: 6.7, dur: 4.3, gap: 11.2, to: 14.9 }
const S3 = { from: 14.9, first: 15.4, second: 18.1, end: 21.4 }

const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x))
const prog = (t, a, d) => clamp((t - a) / d)
const out = (x) => 1 - (1 - x) ** 3
const inOut = (x) => (x < 0.5 ? 4 * x ** 3 : 1 - (-2 * x + 2) ** 3 / 2)
const back = (x) => 1 + 2.7 * (x - 1) ** 3 + 1.7 * (x - 1) ** 2
const mix = (a, b, x) => a + (b - a) * x
const pct = (x) => (x > 0 ? '+' : x < 0 ? '−' : '') + (Math.abs(x) * 100).toFixed(2) + '%'

function text(s, x, y, size, { font = 'P7', color = C.ink, align = 'left', alpha = 1 } = {}) {
  g.save()
  g.globalAlpha *= alpha
  g.font = `${size}px ${font}`
  g.fillStyle = color
  g.textAlign = align
  g.textBaseline = 'alphabetic'
  g.fillText(s, x, y)
  g.restore()
}
function line(points, color, width, dash = []) {
  if (points.length < 2) return
  g.save()
  g.strokeStyle = color
  g.lineWidth = width
  g.lineJoin = g.lineCap = 'round'
  if (dash.length) g.lineCap = 'butt'
  g.setLineDash(dash)
  g.beginPath()
  points.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)))
  g.stroke()
  g.restore()
}
function box(x, y, w, h, { fill = C.card, stroke = C.ink, width = 3, r = 14 } = {}) {
  g.beginPath()
  g.roundRect(x, y, w, h, r)
  g.fillStyle = fill
  g.fill()
  if (width) { g.strokeStyle = stroke; g.lineWidth = width; g.stroke() }
}
function paper() {
  g.fillStyle = C.paper
  g.fillRect(0, 0, W, H)
  for (let x = 54; x < W; x += 54) line([[x, 0], [x, H]], C.rule, 1.5)
  for (let y = 54; y < H; y += 54) line([[0, y], [W, y]], C.rule, 1.5)
}
function heading(t, from, title, sub) {
  const a = from === 0 ? 1 : out(prog(t, from + 0.1, 0.4))
  text(title, 64, 176 + (1 - a) * 24, 84, { font: 'P8', alpha: a })
  text(sub, 64, 240 + (1 - a) * 24, 40, { font: 'P5', color: C.soft, alpha: a })
}
const tag = () => text('signal-lab  ·  모의 실험  ·  합성 데이터', 64, 84, 34, { font: 'P7', color: C.soft })

/** Series clipped at a fractional index, with an interpolated tip. */
function upTo(values, pos, X, Y) {
  const n = Math.floor(pos), pts = []
  for (let i = 0; i <= n; i++) pts.push([X(i), Y(values[i])])
  if (n < values.length - 1) pts.push([X(pos), Y(mix(values[n], values[n + 1], pos - n))])
  return pts
}
function triangle(x, y, r, up, color) {
  const d = up ? -1 : 1
  g.beginPath()
  g.moveTo(x, y + d * r * 0.62)
  g.lineTo(x - r * 0.6, y - d * r * 0.42)
  g.lineTo(x + r * 0.6, y - d * r * 0.42)
  g.closePath()
  g.fillStyle = color
  g.fill()
}
/** Fills on the same bar and side share one marker, with a count. */
function markers(run) {
  const groups = new Map()
  for (const f of run.fills) {
    const key = f.i + f.side
    const m = groups.get(key) ?? { i: f.i, side: f.side, price: f.price, n: 0 }
    m.n++
    groups.set(key, m)
  }
  return [...groups.values()]
}
function drawMarkers(t, marks, scene, X, Y, n, r) {
  for (const m of marks) {
    const age = t - (scene.draw + (m.i / (n - 1)) * scene.dur)
    if (age < 0) continue
    const x = X(m.i), y = Y(m.price), color = m.side === 'buy' ? C.buy : C.sell
    const ring = prog(age, 0, 0.55)
    if (ring < 1) {
      g.save()
      g.globalAlpha = 1 - ring
      g.strokeStyle = color
      g.lineWidth = 5
      g.beginPath()
      g.arc(x, y, r + out(ring) * 44, 0, 7)
      g.stroke()
      g.restore()
    }
    const s = Math.max(0, back(prog(age, 0, 0.28))) * r
    g.beginPath()
    g.arc(x, y, s + 3, 0, 7)
    g.fillStyle = C.paper
    g.fill()
    g.beginPath()
    g.arc(x, y, s, 0, 7)
    g.fillStyle = color
    g.fill()
    triangle(x, y, s, m.side === 'buy', '#fff')
    if (m.n > 1) text(`×${m.n}`, x - r, y - r - 14, 34, { alpha: prog(age, 0.1, 0.2) })
  }
}
const countSide = (run, side, pos) => run.fills.filter((f) => f.side === side && f.i <= pos).length

function sideCount(x, y, side, count) {
  const color = side === 'buy' ? C.buy : C.sell
  g.beginPath()
  g.arc(x + 30, y - 24, 30, 0, 7)
  g.fillStyle = color
  g.fill()
  triangle(x + 30, y - 24, 30, side === 'buy', '#fff')
  text(side === 'buy' ? '산 칸' : '판 칸', x + 80, y - 7, 44, { font: 'P5', color: C.soft })
  text(String(count), x + 190, y, 76, { font: 'P8' })
}

function sceneRange(t) {
  const run = D.range, n = run.close.length
  const pos = clamp(((t - S1.draw) / S1.dur) * (n - 1), 0, n - 1)
  heading(t, S1.from, '그리드 봇, 횡보장', '내려오면 한 칸 사고, 올라가면 한 칸 판다')
  const top = 320, bottom = 1080, left = 64, right = 1000
  const lo = run.levels[0], hi = run.levels.at(-1)
  const X = (i) => mix(left, right, i / (n - 1))
  const Y = (p) => mix(bottom, top, (p - lo) / (hi - lo))
  run.levels.forEach((level, k) => {
    const a = out(prog(t, k * 0.03 - 0.35, 0.4))
    line([[left, Y(level)], [mix(left, right, a), Y(level)]], C.line, 3)
  })
  const pts = upTo(run.close, pos, X, Y)
  line(pts, C.ink, 5)
  drawMarkers(t, markers(run), S1, X, Y, n, 17)
  const tip = pts.at(-1)
  g.beginPath(); g.arc(...tip, 11, 0, 7); g.fillStyle = C.ink; g.fill()
  sideCount(64, 1200, 'buy', countSide(run, 'buy', pos))
  sideCount(440, 1200, 'sell', countSide(run, 'sell', pos))
}

function hatch(path, color) {
  g.save()
  g.beginPath()
  path()
  g.clip()
  g.globalAlpha = 0.5
  for (let x = -H; x < W + H; x += 20) line([[x, H], [x + H, 0]], color, 4)
  g.restore()
}

function sceneCrash(t) {
  const run = D.crash, n = run.close.length, sum = run.summary
  const pos = clamp(((t - S2.draw) / S2.dur) * (n - 1), 0, n - 1)
  heading(t, S2.from, '같은 봇, 급락장', '그리드 아래로 빠지면 못 팔고 들고만 있다')
  const left = 64, right = 1000
  const X = (i) => mix(left, right, i / (n - 1))

  // Upper panel: price and the grid it left behind.
  const pMin = Math.min(...run.close) * 0.95, pMax = run.levels.at(-1)
  const Y = (p) => mix(640, 300, (p - pMin) / (pMax - pMin))
  run.levels.forEach((level) => line([[left, Y(level)], [right, Y(level)]], C.line, 2.5))
  const price = upTo(run.close, pos, X, Y)
  line(price, C.ink, 5)
  drawMarkers(t, markers(run), S2, X, Y, n, 15)
  text('가격', right, Y(run.levels[0]) + 48, 34, { font: 'P5', color: C.soft, align: 'right', alpha: prog(t, S2.from + 0.2, 0.3) })

  // Lower panel: what the screen shows against what the account is worth.
  const shown = run.realized.map((v) => v / sum.initial_cash)
  const total = run.equity.map((v) => v / sum.initial_cash - 1)
  const worst = Math.min(...total)
  const Q = (v) => mix(1090, 760, (v - worst) / (0.05 - worst))
  line([[left, Q(0)], [right, Q(0)]], C.line, 3)
  const a = upTo(shown, pos, X, Q), b = upTo(total, pos, X, Q)
  const open = prog(t, S2.gap, 0.6)
  if (pos > 1) {
    g.save()
    g.globalAlpha = 0.35 + 0.65 * open
    hatch(() => { [...a, ...[...b].reverse()].forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y))); g.closePath() }, C.buy)
    g.restore()
  }
  line(a, C.sell, 7)
  line(b, C.ink, 7)

  const label = prog(t, S2.draw + 0.2, 0.4)
  const k = Math.floor(pos)
  if (label > 0) line([[left + 5, 714], [left + 5 + 36 * label, 714]], C.sell, 10)
  text('표시 수익률', left + 60, 728, 40, { font: 'P5', color: C.soft, alpha: label })
  text(pct(shown[k]), left + 272, 731, 60, { font: 'P8', alpha: label })
  // The big true number sits in the empty lower-left corner of the panel.
  if (label > 0) line([[left + 5, 986], [left + 5 + 36 * label, 986]], C.ink, 10)
  text('실제 총손익', left + 60, 1000, 40, { font: 'P5', color: C.soft, alpha: label })
  text(pct(total[k]), left, 1080, 84, { font: 'P8', alpha: label })

  if (open > 0) {
    const y = 1130 + (1 - back(open)) * 30
    g.save()
    g.globalAlpha = open
    box(64, y, 952, 126, { fill: C.ink, width: 0 })
    text(`차이 ${((sum.displayed_return - sum.total_return) * 100).toFixed(2)}%p`, 100, y + 82, 56, { font: 'P8', color: '#fff' })
    text(`= 못 판 ${run.open_cells}칸의 평가손실`, 980, y + 80, 44, { color: '#fff', align: 'right' })
    g.restore()
  }
}

function tick(x, y, s, ok, p, color) {
  const [q, r] = ok
    ? [[[-0.5, 0.05], [-0.12, 0.42]], [[-0.12, 0.42], [0.55, -0.4]]]
    : [[[-0.42, -0.42], [0.42, 0.42]], [[0.42, -0.42], [-0.42, 0.42]]]
  const seg = ([a, b], f) => f > 0 && line([[x + a[0] * s, y + a[1] * s], [x + mix(a[0], b[0], f) * s, y + mix(a[1], b[1], f) * s]], color, 8)
  seg(q, clamp(p * 2)); seg(r, clamp(p * 2 - 1))
}

function alertCard(x, y, tilt, alpha) {
  const { alert } = D.webhook
  g.save()
  g.globalAlpha = alpha
  g.translate(x + 330, y + 120)
  g.rotate(tilt)
  g.translate(-330, -120)
  box(0, 0, 660, 240)
  text(`id  ${alert.id}`, 36, 62, 38, { font: 'P5', color: C.soft })
  text(`${alert.symbol}  ${alert.side}`, 36, 138, 64, { font: 'P8' })
  text(`수량 ${alert.qty}   가격 ${alert.price}`, 36, 202, 42, { font: 'P5' })
  g.restore()
}

function sceneWebhook(t) {
  const { replies, account } = D.webhook
  const [ok, replay] = replies
  heading(t, S3.from, '웹훅 알림 검사', '같은 알림이 또 오면 한 번만 처리한다')
  const gateY = 690, cardX = 210, rest = 372
  const checks = ['서명', '시각', '중복']

  // One pass of the card: it drops in, is checked, then goes through or bounces.
  const pass = (from, accepted) => {
    const enter = out(prog(t, from, 0.45)), leave = prog(t, from + 1.35, 0.5)
    const c = checks.map((_, i) => prog(t, from + 0.5 + i * 0.26, 0.24))
    let y = mix(-280, rest, enter), tilt = 0, alpha = 1
    if (accepted) { y = mix(y, 860, inOut(leave)); alpha = 1 - prog(t, from + 1.6, 0.25) }
    else { const p = out(leave); y -= p * 34; tilt = -0.07 * back(p) }
    return { y, tilt, alpha, c }
  }
  const one = pass(S3.first, true), two = pass(S3.second, false)
  const second = t >= S3.second
  const now = second ? two : one

  // Ledger.
  const filled = back(prog(t, S3.first + 1.75, 0.35))
  text('모의 장부', 64, 948, 44, { font: 'P7' })
  text(`체결 ${t >= S3.first + 1.75 ? account.fills : 0}건`, 1016, 948, 44, { font: 'P8', align: 'right' })
  line([[64, 972], [1016, 972]], C.ink, 3)
  if (filled > 0 && t >= S3.first + 1.75) {
    g.save()
    g.globalAlpha = clamp(filled)
    g.translate(0, (1 - filled) * -30)
    g.beginPath(); g.arc(94, 1036, 26, 0, 7); g.fillStyle = C.buy; g.fill()
    triangle(94, 1036, 26, true, '#fff')
    text(`${D.webhook.alert.symbol} ${D.webhook.alert.qty}개 매수`, 142, 1052, 46)
    text(`체결가 ${Number(ok.body.fill.price).toFixed(2)}`, 1016, 1052, 46, { font: 'P5', align: 'right' })
    line([[64, 1092], [1016, 1092]], C.line, 3)
    g.restore()
  }

  // Card passes behind the gate.
  g.save()
  g.beginPath(); g.rect(0, 262, W, gateY + 80 - 262); g.clip()
  if (t >= S3.first && !second) alertCard(cardX, one.y, one.tilt, one.alpha)
  if (second) alertCard(cardX, two.y, two.tilt, 1)
  g.restore()

  box(64, gateY, 952, 160, { fill: C.ink, width: 0 })
  checks.forEach((name, i) => {
    const x = 64 + 952 * ((i + 0.5) / 3), bad = second && i === 2, p = now.c[i]
    g.beginPath(); g.arc(x - 62, gateY + 80, 38, 0, 7)
    g.fillStyle = p > 0 ? (bad ? C.stop : '#fff') : '#33434F'
    g.fill()
    if (p > 0) tick(x - 62, gateY + 80, 34, !bad, p, bad ? '#fff' : C.ink)
    text(name, x - 4, gateY + 98, 52, { color: '#fff', alpha: p > 0 ? 1 : 0.6 })
  })

  const stamp = (from, status, message, color) => {
    const p = prog(t, from, 0.22)
    if (p <= 0) return
    g.save()
    g.translate(540, 1196)
    g.scale(mix(1.25, 1, out(p)), mix(1.25, 1, out(p)))
    g.globalAlpha = p
    box(-476, -62, 952, 124, { fill: C.card, stroke: color, width: 5 })
    text(String(status), -436, 28, 76, { font: 'P8', color })
    text(message, 436, 18, 46, { align: 'right' })
    g.restore()
  }
  if (!second) stamp(S3.first + 1.85, ok.status, '모의 계좌에 체결', C.ink)
  else stamp(S3.second + 1.3, replay.status, replay.body.message, C.stop)
}

function endCard(t) {
  const p = out(prog(t, S3.end, 0.4))
  if (p <= 0) return
  g.save()
  g.beginPath(); g.rect(0, H * (1 - p), W, H); g.clip()
  g.fillStyle = C.ink
  g.fillRect(0, 0, W, H)
  const q = out(prog(t, S3.end + 0.2, 0.5))
  text('signal-lab', 64, 640 + (1 - q) * 40, 150, { font: 'P8', color: '#fff' })
  text('자동매매 로직을 모의로 배우는 실험실', 64, 752 + (1 - q) * 40, 52, { font: 'P7', color: '#fff' })
  text('실제 주문 기능 없음  ·  투자 조언 아님', 64, 826 + (1 - q) * 40, 44, { font: 'P5', color: '#B9C6CF' })
  g.restore()
}

function draw(t) {
  g.setTransform(1, 0, 0, 1, 0, 0)
  g.globalAlpha = 1
  paper()
  tag()
  if (t < S1.to) sceneRange(t)
  else if (t < S2.to) sceneCrash(t)
  else sceneWebhook(t)
  // Quick paper wipe between scenes.
  for (const cut of [S1.to, S2.to]) {
    const d = Math.abs(t - cut)
    if (d < 0.14) { g.globalAlpha = 1 - d / 0.14; g.fillStyle = C.paper; g.fillRect(0, 96, W, H); g.globalAlpha = 1 }
  }
  endCard(t)
}

const args = process.argv.slice(2)
if (args[0] === '--still') {
  draw(Number(args[1]))
  writeFileSync(args[2], canvas.toBuffer('image/png'))
} else {
  const target = args[0] ?? join(here, 'out', 'signal-lab.mp4')
  const ff = spawn('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', `${W}x${H}`,
    '-r', String(FPS), '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'slow', '-crf', '16', '-pix_fmt', 'yuv420p',
    '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-vf', 'scale=out_color_matrix=bt709',
    '-movflags', '+faststart', target], { stdio: ['pipe', 'inherit', 'inherit'] })
  const done = new Promise((resolve, reject) => ff.on('close', (c) => (c ? reject(new Error(`ffmpeg ${c}`)) : resolve())))
  for (let f = 0; f < LENGTH * FPS; f++) {
    draw(f / FPS)
    if (!ff.stdin.write(Buffer.from(canvas.data()))) await new Promise((r) => ff.stdin.once('drain', r))
  }
  ff.stdin.end()
  await done
  console.log(target)
}
