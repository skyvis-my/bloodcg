export function jsfn(a) {
  let loc = a
  return jsfn2(loc)
}

export function jsfn2(a) {
  return a
}

export class JsClass {
  m(a) {
    return jsfn2(a)
}
  n() {
    return 1
}
}

export const JS_ARROW = (a) => a + 1

export const JS_TOP = 7
