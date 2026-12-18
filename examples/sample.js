// PolyConvert example: a small JavaScript program.

import { helper } from "./util.js";

const MAX = 10;

export function total(items) {
  let sum = 0;
  for (const item of items) {
    if (typeof item === "number" && item < MAX) {
      sum += item;
    } else {
      continue;
    }
  }
  return sum;
}

export class Counter {
  constructor(start = 0) {
    this.value = start;
  }
  increment(step = 1) {
    this.value += step;
    return this.value;
  }
  get doubled() {
    return this.value * 2;
  }
}

const squares = (xs) => xs.map((x) => x * x);

async function load(url) {
  try {
    const res = await fetch(url);
    if (!res.ok) {
      throw new Error("bad status");
    }
    return await res.json();
  } catch (err) {
    console.error("failed", err);
    return null;
  } finally {
    console.log("done");
  }
}

function describe(name, times = 1) {
  for (let i = 0; i < times; i++) {
    console.log(`Hello, ${name}! ${i + 1}/${times}`);
  }
  return name.toUpperCase();
}
