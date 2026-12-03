/** Wording shared by the pair evidence panel and the proximity layer's own surfaces. */

export function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function pendingSentence(count: number): string {
  return `Updating: ${count} ${count === 1 ? "transcript is" : "transcripts are"} being recomputed; counts may change.`;
}

export function failedDisclosure(count: number): string {
  return `${plural(count, "transcript", "transcripts")} could not be computed; counts may be incomplete`;
}

