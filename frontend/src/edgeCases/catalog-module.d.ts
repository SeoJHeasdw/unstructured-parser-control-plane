declare module 'virtual:edge-case-tests' {
  export const sampleUrls: Record<string, string>;
  const excerpts: Record<string, { line: number; source: string }>;
  export default excerpts;
}
