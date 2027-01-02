export function dyn_target(n: number): number {
  return n
}

export function dyn_eval(src: string): unknown {
  return eval(src)}

export function dyn_proxy(): object {
  return new Proxy({}, {})}

export function dyn_computed(o: any, k: string): any {
  return o[k]()}

export function dyn_cab(f: any): any {
  f.call(null)
  f.apply(null)
  f.bind(null)()
  return dyn_target(1)
}

export function dyn_plain(n: number): number {
  return n
}
