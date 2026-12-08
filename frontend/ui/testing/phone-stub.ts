/** Makes matchMedia report a 390px phone (max-width queries up to 720px match). Returns a function that restores the original. */
export function stubPhone(width = 390): () => void {
  const old = window.matchMedia;
  window.matchMedia = ((q: string) => {
    const max = /max-width:\s*(\d+)px/.exec(q);
    return { matches: max ? width <= Number(max[1]) : false, media: q, addEventListener: () => undefined, removeEventListener: () => undefined, addListener: () => undefined, removeListener: () => undefined, onchange: null, dispatchEvent: () => false } as unknown as MediaQueryList;
  }) as typeof window.matchMedia;
  return () => { window.matchMedia = old; };
}
