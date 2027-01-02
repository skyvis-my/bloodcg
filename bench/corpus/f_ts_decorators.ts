export function dec(t: any): any {
  return t
}

@dec()
export class Decorated {
  @dec()
  method(): number {
    return 1
}
}

export function dec_plain(n: number): number {
  return n
}
