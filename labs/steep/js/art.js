// Draws the deck into one atlas: 52 faces, two jokers and a back.
import { RANKS, SUITS } from './rules.js';
export const COLS = 10,
  ROWS = 6,
  RATIO = 1.4;
export const cellOf = (c) => (c === 'LJ' ? 52 : c === 'BJ' ? 53 : c === 'back' ? 54 : SUITS.indexOf(c[0]) * 13 + RANKS.indexOf(c.slice(1)));
const RED = '#b3231c',
  INK = '#1d1b1a',
  TWO = { S: INK, C: INK, H: RED, D: RED },
  FOUR = { S: INK, C: '#1f6a45', H: RED, D: '#1c5a96' };
export const PIP = {
  H: 'M50 90C44 80 8 58 8 32 8 16 19 8 30 8c10 0 17 7 20 15C53 15 60 8 70 8c11 0 22 8 22 24 0 26-36 48-42 58Z',
  S: 'M50 6C44 18 8 40 8 62c0 13 9 20 20 20 8 0 15-4 18-11-1 11-5 18-13 23h34c-8-5-12-12-13-23 3 7 10 11 18 11 11 0 20-7 20-20C92 40 56 18 50 6Z',
  D: 'M50 4C60 22 72 38 88 50 72 62 60 78 50 96 40 78 28 62 12 50 28 38 40 22 50 4Z',
  C: 'M50 6c12 0 21 9 21 20 0 6-2 11-6 15 3-2 7-3 11-3 11 0 19 9 19 20S86 78 75 78c-9 0-17-5-21-13 1 13 5 23 13 29H33c8-6 12-16 13-29-4 8-12 13-21 13C14 78 5 69 5 58s8-20 19-20c4 0 8 1 11 3-4-4-6-9-6-15C29 15 38 6 50 6Z',
};
const SPOTS = {
  2: [
    [0.5, 0],
    [0.5, 1],
  ],
  3: [
    [0.5, 0],
    [0.5, 0.5],
    [0.5, 1],
  ],
  4: [
    [0, 0],
    [1, 0],
    [0, 1],
    [1, 1],
  ],
  5: [
    [0, 0],
    [1, 0],
    [0.5, 0.5],
    [0, 1],
    [1, 1],
  ],
  6: [
    [0, 0],
    [1, 0],
    [0, 0.5],
    [1, 0.5],
    [0, 1],
    [1, 1],
  ],
  7: [
    [0, 0],
    [1, 0],
    [0.5, 0.25],
    [0, 0.5],
    [1, 0.5],
    [0, 1],
    [1, 1],
  ],
  8: [
    [0, 0],
    [1, 0],
    [0.5, 0.25],
    [0, 0.5],
    [1, 0.5],
    [0.5, 0.75],
    [0, 1],
    [1, 1],
  ],
  9: [
    [0, 0],
    [1, 0],
    [0, 0.333],
    [1, 0.333],
    [0.5, 0.5],
    [0, 0.667],
    [1, 0.667],
    [0, 1],
    [1, 1],
  ],
  10: [
    [0, 0],
    [1, 0],
    [0.5, 0.167],
    [0, 0.333],
    [1, 0.333],
    [0, 0.667],
    [1, 0.667],
    [0.5, 0.833],
    [0, 1],
    [1, 1],
  ],
};

export async function paintDeck(width, four = false) {
  const cv = document.createElement('canvas'),
    w = Math.floor(width / COLS),
    h = Math.round(w * RATIO);
  cv.width = w * COLS;
  cv.height = h * ROWS;
  const g = cv.getContext('2d'),
    col = four ? FOUR : TWO,
    U = w / 100; // 100 units per card width, 140 high
  const pip = (s, x, y, size, flip) => {
    g.save();
    g.translate(x, y);
    if (flip) g.rotate(Math.PI);
    g.scale(size / 100, size / 100);
    g.translate(-50, -50);
    g.fillStyle = col[s];
    g.fill(new Path2D(PIP[s]));
    g.restore();
  };
  const stroke = (d, lw, c) => {
    g.lineWidth = lw;
    g.strokeStyle = c;
    g.lineCap = g.lineJoin = 'round';
    g.stroke(new Path2D(d));
  };
  const fill = (d, c) => {
    g.fillStyle = c;
    g.fill(new Path2D(d));
  };
  const both = (f) => {
    for (const r of [0, 1]) {
      g.save();
      if (r) {
        g.translate(100, 140);
        g.rotate(Math.PI);
      }
      f(r);
      g.restore();
    }
  };
  const index = (r, s, c) =>
    both(() => {
      g.fillStyle = c;
      g.textAlign = 'center';
      g.textBaseline = 'alphabetic';
      g.font = '600 27px Rokkitt, Rockwell, serif';
      if (r === '10') {
        g.save();
        g.translate(12.4, 25.5);
        g.scale(0.74, 1);
        g.fillText('10', 0, 0);
        g.restore();
      } else g.fillText(r, 12, 25.5);
      pip(s, 12, 36.5, 14.5);
    });
  const GOLD = '#c99a3f',
    CLAY = '#8f3f26',
    INDIGO = '#223a63',
    CEL = '#9fc0ac',
    PALE = '#efe3c8';
  const leaf = (x, y, a, l, c) => {
    g.save();
    g.translate(x, y);
    g.rotate(a);
    g.scale(l, l);
    fill('M0 0C.25-.28.75-.25 1 0 .75.25.25.28 0 0Z', c);
    g.restore();
  };
  // Court figures are the tea table itself: cup, lidded bowl, pot. One half is drawn, then turned.
  const figure = {
    J: (c) => {
      // cup with a rising curl of steam
      stroke('M44 38c-5-5 5-8 0-14M52 40c-6-6 6-10 0-17M60 38c-5-5 5-8 0-14', 1.5, GOLD);
      fill('M27 44h50c0 13-9 22-17 24H44C36 66 27 57 27 44Z', CEL);
      fill('M27 44h50c0 2 0 4-1 6H28c-1-2-1-4-1-6Z', c);
      fill('M43 66h18v4H43Z', c);
      leaf(40, 57, -0.5, 11, INDIGO);
      leaf(52, 60, -2.4, 9, INDIGO);
      leaf(63, 56, -2.0, 10, INDIGO);
      stroke('M27 44h50c0 13-9 22-17 24H44C36 66 27 57 27 44Z', 1.3, INK);
    },
    Q: (c) => {
      // gaiwan: saucer, bowl, lid
      fill('M46 24h12v5H46Z', GOLD);
      fill('M33 41c1-9 10-13 19-13s18 4 19 13Z', c);
      stroke('M33 41c1-9 10-13 19-13s18 4 19 13Z', 1.3, INK);
      fill('M26 43h52c0 13-11 20-18 21H44c-7-1-18-8-18-21Z', PALE);
      for (let i = 0; i < 5; i++) {
        fill(`M${32 + i * 10} 46c3 3 3 8 0 11-3-3-3-8 0-11Z`, i % 2 ? INDIGO : c);
      }
      stroke('M26 43h52c0 13-11 20-18 21H44c-7-1-18-8-18-21Z', 1.3, INK);
      fill('M22 65c9 6 51 6 60 0v5H22Z', GOLD);
      stroke('M22 65c9 6 51 6 60 0', 1.3, INK);
      stroke('M46 24h12v5H46Z', 1.1, INK);
    },
    K: (c) => {
      // Yixing pot under a crown-like knob
      stroke('M33 46C21 40 17 62 34 63', 4.6, INK);
      stroke('M33 46C21 40 17 62 34 63', 2.6, CLAY);
      fill('M70 58c9-2 9-14 17-18l3 5c-5 5-6 17-18 21Z', CLAY);
      stroke('M70 58c9-2 9-14 17-18l3 5c-5 5-6 17-18 21Z', 1.3, INK);
      fill('M30 54c0-11 10-16 22-16s22 5 22 16c0 9-7 16-13 16H43c-6 0-13-7-13-16Z', CLAY);
      stroke('M30 54c0-11 10-16 22-16s22 5 22 16c0 9-7 16-13 16H43c-6 0-13-7-13-16Z', 1.3, INK);
      fill('M39 38c2-6 7-8 13-8s11 2 13 8Z', c);
      stroke('M39 38c2-6 7-8 13-8s11 2 13 8Z', 1.2, INK);
      fill('M52 19l3 4 5-2-2 9H46l-2-9 5 2Z', GOLD);
      stroke('M52 19l3 4 5-2-2 9H46l-2-9 5 2Z', 1.1, INK);
      stroke('M36 51c10 4 22 4 32 0', 1.4, GOLD);
      g.fillStyle = GOLD;
      for (const x of [42, 52, 62]) {
        g.beginPath();
        g.arc(x, 60, 2.1, 0, 7);
        g.fill();
      }
    },
  };
  const paper = () => {
    const p = g.createLinearGradient(0, 0, 100, 140);
    p.addColorStop(0, '#fbf7ec');
    p.addColorStop(1, '#f5efe0');
    g.fillStyle = p;
    g.fillRect(0, 0, 100, 140);
  };
  const cell = (i, f) => {
    g.save();
    g.beginPath();
    g.rect((i % COLS) * w, Math.floor(i / COLS) * h, w, h);
    g.clip();
    g.translate((i % COLS) * w, Math.floor(i / COLS) * h);
    g.scale(U, U);
    paper();
    f();
    g.restore();
  };
  for (const s of SUITS)
    for (const r of RANKS)
      cell(cellOf(s + r), () => {
        const c = col[s];
        index(r, s, c);
        if (r === 'A') {
          pip(s, 50, 70, s === 'S' ? 58 : 44);
          if (s === 'S') {
            g.save();
            g.translate(50, 66);
            g.scale(0.4, 0.4);
            g.translate(-52, -50);
            figure.K('#d9c9a4');
            g.restore();
          }
        } else if (figure[r]) {
          g.save();
          g.lineWidth = 0.9;
          g.strokeStyle = c;
          g.strokeRect(24, 13, 52, 114);
          g.beginPath();
          g.rect(24.5, 13.5, 51, 113);
          g.clip();
          g.fillStyle = '#f3e6c9';
          g.fillRect(24, 13, 52, 114);
          g.lineWidth = 0.55;
          g.strokeStyle = '#d8c290';
          for (let y = 0; y < 13; y++)
            for (let x = 0; x < 6; x++)
              for (const k of [5.4, 3.4, 1.5]) {
                g.beginPath();
                g.arc(24 + x * 11 + (y % 2) * 5.5, 17 + y * 9.4, k, Math.PI, 0);
                g.stroke();
              }
          both(() => {
            g.save();
            g.translate(50, 44);
            g.scale(0.8, 0.8);
            g.translate(-52, -43);
            figure[r](c);
            g.restore();
          });
          g.fillStyle = c;
          g.fillRect(24, 68.6, 52, 2.8);
          g.restore();
          both(() => pip(s, 32, 22, 11));
        } else {
          const n = +r,
            big = 21;
          for (const [x, y] of SPOTS[n]) pip(s, 32 + x * 36, 27 + y * 86, big, y > 0.5);
        }
      });
  for (const [code, c, word] of [
    ['LJ', INK, '小王'],
    ['BJ', RED, '大王'],
  ])
    cell(cellOf(code), () => {
      both(() => {
        g.fillStyle = c;
        g.textAlign = 'center';
        g.font = '600 13.5px Rokkitt, Rockwell, serif';
        [...'JOKER'].forEach((l, i) => g.fillText(l, 11.5, 18 + i * 11.6));
      });
      g.save();
      g.translate(50, 70);
      if (code === 'BJ') {
        g.fillStyle = RED;
        for (let i = 0; i < 24; i++) {
          g.save();
          g.rotate((i * Math.PI) / 12);
          g.beginPath();
          g.moveTo(-2.3, -21);
          g.lineTo(0, i % 2 ? -29 : -36);
          g.lineTo(2.3, -21);
          g.fill();
          g.restore();
        }
        g.beginPath();
        g.arc(0, 0, 18.5, 0, 7);
        g.fillStyle = '#d9822b';
        g.fill();
        g.lineWidth = 2.2;
        g.strokeStyle = RED;
        g.stroke();
      } else {
        g.fillStyle = INDIGO;
        g.beginPath();
        g.arc(0, 0, 31, 0, 7);
        g.fill();
        g.fillStyle = PALE;
        g.beginPath();
        g.arc(-3, 1, 21, 0, 7);
        g.fill();
        g.fillStyle = INDIGO;
        g.beginPath();
        g.arc(6, -3, 18, 0, 7);
        g.fill();
        g.fillStyle = PALE;
        for (const [x, y, r] of [
          [14, -12, 1.5],
          [20, 4, 1],
          [8, 8, 1.1],
          [-2, -25, 1],
          [18, 17, 1.4],
        ]) {
          g.beginPath();
          g.arc(x, y, r, 0, 7);
          g.fill();
        }
      }
      g.restore();
      g.fillStyle = c;
      g.font = '19px "Ma Shan Zheng", serif';
      g.textAlign = 'center';
      g.fillText(word, 50, 126);
      g.save();
      g.translate(50, 14);
      g.rotate(Math.PI);
      g.fillText(word, 0, 0);
      g.restore();
    });
  cell(54, () => {
    // back: indigo scale waves under a pale border
    g.fillStyle = '#f4eddc';
    g.fillRect(0, 0, 100, 140);
    g.beginPath();
    g.roundRect(6, 6, 88, 128, 4);
    g.fillStyle = '#24406f';
    g.fill();
    g.save();
    g.clip();
    g.lineWidth = 0.85;
    for (let y = 0; y < 26; y++)
      for (let x = -1; x < 9; x++) {
        const cx = x * 12.6 + (y % 2) * 6.3 + 6,
          cy = 8 + y * 5.6;
        g.beginPath();
        g.arc(cx, cy, 6.6, 0, 7);
        g.fillStyle = '#24406f';
        g.fill();
        g.strokeStyle = '#a9bcd6';
        for (const k of [6, 4, 2]) {
          g.beginPath();
          g.arc(cx, cy, k, 0, 7);
          g.stroke();
        }
      }
    g.restore();
    g.beginPath();
    g.arc(50, 70, 17, 0, 7);
    g.fillStyle = '#f4eddc';
    g.fill();
    g.beginPath();
    g.arc(50, 70, 15, 0, 7);
    g.fillStyle = '#a8322a';
    g.fill();
    g.fillStyle = '#f4eddc';
    g.font = '20px "Ma Shan Zheng", serif';
    g.textAlign = 'center';
    g.fillText('升', 50, 77);
  });
  return cv;
}
