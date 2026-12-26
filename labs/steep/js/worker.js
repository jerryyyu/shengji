import { Ordering } from './rules.js';
import { deep } from './ai.js';
onmessage = (e) => {
  const { id, view, seat, ms } = e.data;
  try {
    postMessage({ id, cards: deep(view, seat, new Ordering(view.suit, view.rank), ms) });
  } catch (x) {
    postMessage({ id, error: String(x) });
  }
};
