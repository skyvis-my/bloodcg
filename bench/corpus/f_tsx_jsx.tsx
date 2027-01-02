export function jsx_helper(n: number): number {
  return n
}

export function JsxComp(): JSX.Element {
  return <div onClick={() => jsx_helper(1)} />
}

export function jsx_plain(n: number): number {
  return n
}
