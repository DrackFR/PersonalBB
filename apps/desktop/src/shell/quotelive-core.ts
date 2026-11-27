// The push topic of a security's running quote (quotelive.ts). Pure, so the test needs neither command.ts nor the DOM.

/** "quote:<ID>": the id /api/quotes takes for `sec` (macroId maps the macro aliases), upper-cased. */
export function quoteTopic(sec: string, macroId: (s: string) => string | null | undefined = () => null): string {
  return `quote:${(macroId(sec) ?? sec).toUpperCase()}`;
}
