import { libfn, LIBCONST } from "./f_ts_lib";
export { libfn } from "./f_ts_lib";

export function useImport(): number {
  return libfn() + LIBCONST
}

export function localfn(): number {
  return 4
}
