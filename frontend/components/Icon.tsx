import type { CSSProperties } from "react";

const paths = {
  paperclip: "M21 11.5l-8.8 8.8a6 6 0 0 1-8.5-8.5l9.2-9.2a4 4 0 0 1 5.7 5.7L9.4 17.5a2 2 0 0 1-2.8-2.8l8.5-8.5",
  file: "M14 2H5v20h14V7l-5-5z M14 2v6h5 M8 12h8 M8 16h6",
  upload: "M12 16V3 M7 8l5-5 5 5 M4 16v5h16v-5",
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  chat: "M21 11.5a8.4 8.4 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.4 8.4 0 0 1-3.8-.9L3 21l1.9-5.7a8.4 8.4 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.4 8.4 0 0 1 3.8-.9h.5a8.5 8.5 0 0 1 8 8v.5z",
  database: "M20 6c0 2.2-3.6 4-8 4S4 8.2 4 6s3.6-4 8-4 8 1.8 8 4z M4 6v12c0 2.2 3.6 4 8 4s8-1.8 8-4V6 M4 12c0 2.2 3.6 4 8 4s8-1.8 8-4",
  book: "M12 5v16 M12 5C9 2 5 3 2 4v15c3-1 7-2 10 1 3-3 7-2 10-1V4c-3-1-7-2-10 1z",
  plus: "M12 5v14 M5 12h14", arrow: "M5 12h14 M12 5l7 7-7 7",
  upRight: "M6 18L18 6 M6 6h12v12", chevron: "M9 5l7 7-7 7",
  down: "M6 9l6 6 6-6", check: "M5 12l4 4L19 6",
  spark: "M12 3l2.6 6.4L21 12l-6.4 2.6L12 21l-2.6-6.4L3 12l6.4-2.6L12 3z",
  chart: "M4 3v17h17 M8 15l4-5 4 3 5-8", trend: "M3 7l6 6 4-4 8 8 M15 17h6v-6",
  target: "M20 12a8 8 0 1 1-8-8 M16 3h5v5 M21 3l-9 9 M16 12a4 4 0 1 1-4-4",
  shield: "M12 2l8 4v6c0 5-8 10-8 10S4 17 4 12V6l8-4z M8 12l3 3 5-6",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l3 2",
  code: "M8 6l-6 6 6 6 M16 6l6 6-6 6 M14 3l-4 18",
  copy: "M8 8h13v13H8z M16 8V3H3v13h5",
  download: "M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5",
  refresh: "M20 7a9 9 0 1 0 1 9 M20 2v6h-6",
  calendar: "M4 5h16v16H4z M4 10h16 M8 2v6 M16 2v6",
  globe: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M3 12h18 M12 3c5 5 5 13 0 18-5-5-5-13 0-18z",
  layers: "M12 3l10 5-10 5L2 8l10-5z M2 12l10 5 10-5 M2 16l10 5 10-5",
  box: "M12 2l9 5v10l-9 5-9-5V7l9-5z M3 7l9 5 9-5 M12 12v10 M7 4.5l10 5",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 11v6 M12 7v.1",
  close: "M6 6l12 12 M18 6L6 18", stop: "M6 6h12v12H6z",
  search: "M16 16l5 5 M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0",
};
export type IconName = keyof typeof paths;
export default function Icon({ name, size = 20, className, style }: { name: IconName; size?: number; className?: string; style?: CSSProperties }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" className={className} style={style} aria-hidden="true"><path d={paths[name]} /></svg>;
}
export function BrandMark({ small = false }: { small?: boolean }) {
  return <span className={small ? "brand-mark brand-mark--small" : "brand-mark"} aria-hidden="true"><svg viewBox="0 0 32 32" fill="none"><path d="M5 23L15 4l12 24-11-6-11 1z" fill="currentColor"/><path d="M15 4l1 18 11 6" stroke="#102d2c" strokeWidth="1.5"/><path d="M5 23l11-9" stroke="#102d2c" strokeWidth="1.5"/></svg></span>;
}
