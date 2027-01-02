export function tpl_helper(n: number): number {
  return n
}

export function tpl_other(n: number): number {
  return n + 1
}

export function tpl(n: number): string {
  return `v=${tpl_helper(n)} w=${tpl_other(n)}`
}

export class TplClass {
  m(n: number): number {
    return tpl_helper(n)
}
}
