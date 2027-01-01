/** Without case and accents, so "Hop dong" finds "Hợp đồng". "đ" is a letter of its own, not a "d" with a mark, and is told apart by hand. */
const fold = (text: string) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replaceAll("đ", "d");

/** Whether every word that was typed is somewhere in the text. */
export function hasWords(text: string, query: string): boolean {
  const folded = fold(text);
  return fold(query).split(/\s+/).every((word) => folded.includes(word));
}
