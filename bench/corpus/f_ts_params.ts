export function destructure({ a, b }: { a: number, b: number }): number {
  return a + b
}

export function objret(): { x: number } {
  return { x: 1 }
}

export function tail(n: number): number {
  return n
}

export function defbrace(cb = () => {}) {
  return tail(1)
}

export function generic<T>(x: T): T {
  return x
}

export function gencaller(): number {
  return generic<number>(1)
}
