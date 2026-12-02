import { readFile } from 'fs/promises';

export class Counter {
  constructor(start) {
    this.count = start;
  }

  increment() {
    this.count += 1;
    return this.count;
  }
}

const double = (n) => n * 2;

function sum(values) {
  let total = 0;
  for (const value of values) {
    if (value > 0) {
      total += value;
    }
  }
  return total;
}

console.log(sum([1, 2, 3]));
