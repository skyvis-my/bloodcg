export function mem_target(a) {
  return a
}

export function mem_other(a) {
  return a + 1
}

export function mem_caller(obj) {
  obj.mem_target(1)
  obj.sub.mem_other(2)
  return mem_target(3)
}
