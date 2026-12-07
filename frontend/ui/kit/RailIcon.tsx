/** Line icons for the rail: 16 px grid, 1.5 stroke, currentColor. Names mirror the Noon line navigation. */
const PATHS: Record<string, string> = {
  home: "M2.5 7.5 8 3l5.5 4.5V13h-11zM6.5 13V9.5h3V13", // i18n-ignore
  cube: "M8 2 13.5 5v6L8 14 2.5 11V5zM2.5 5 8 8l5.5-3M8 8v6", // i18n-ignore
  run: "M3 3.5v9l8-4.5z", // i18n-ignore
  flag: "M3.5 14V2.5M3.5 3h8l-1.5 2.5L11.5 8h-8", // i18n-ignore
  cycle: "M13 8a5 5 0 1 1-1.5-3.5M13 2.5v3h-3", // i18n-ignore
  wand: "M3 13 10 6M9 3l.7 1.3L11 5l-1.3.7L9 7l-.7-1.3L7 5l1.3-.7zM12.5 8.5l.5 1 1 .5-1 .5-.5 1-.5-1-1-.5 1-.5z", // i18n-ignore
  inbox: "M2.5 9.5 4 3h8l1.5 6.5v3.5h-11zM2.5 9.5h3.5l.5 1.5h3l.5-1.5h3.5", // i18n-ignore
  truck: "M1.5 4h8v7h-8zM9.5 6.5h3L14.5 9v2h-5zM4.5 12.5a1 1 0 1 0 0 .01M11.5 12.5a1 1 0 1 0 0 .01", // i18n-ignore
  graph: "M4 4a1.5 1.5 0 1 0 0 .01M12 4a1.5 1.5 0 1 0 0 .01M8 12a1.5 1.5 0 1 0 0 .01M5.2 5 7 10.6M10.8 5 9 10.6", // i18n-ignore
  flow: "M2.5 3h4v3h-4zM9.5 10h4v3h-4zM4.5 6v2.5h7V10", // i18n-ignore
  book: "M3 2.5h8.5a1 1 0 0 1 1 1V13H4a1 1 0 0 1-1-1zM3 12a1 1 0 0 1 1-1h8.5", // i18n-ignore
  shield: "M8 2 13 4v4c0 3-2 5-5 6-3-1-5-3-5-6V4z", // i18n-ignore
  pulse: "M1.5 8h3l2-4.5 3 9 2-4.5h3", // i18n-ignore
  spark: "M8 2v3M8 11v3M2 8h3M11 8h3M4 4l2 2M10 10l2 2M12 4l-2 2M6 10l-2 2", // i18n-ignore
  users: "M6 7.5a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4zM2 13c0-2.2 1.8-3.5 4-3.5s4 1.3 4 3.5M11 7a1.8 1.8 0 1 0 0-3.6M11.5 9.6c1.5.2 2.5 1.3 2.5 3.4", // i18n-ignore
  gear: "M8 10.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4zM8 1.8v1.6M8 12.6v1.6M1.8 8h1.6M12.6 8h1.6M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M3.6 12.4l1.1-1.1M11.3 4.7l1.1-1.1", // i18n-ignore
  help: "M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12zM6.2 6.3A1.9 1.9 0 1 1 8.6 8c-.4.2-.6.5-.6 1M8 11.2v.1", // i18n-ignore
  search: "M7 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM11 11l3 3", // i18n-ignore
  at: "M8 10.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM10.5 8v.8a1.5 1.5 0 0 0 3 0V8a5.5 5.5 0 1 0-2.2 4.4", // i18n-ignore
  check: "m3.5 8.5 3 3 6-7", // i18n-ignore
  down: "m4 6 4 4 4-4", // i18n-ignore
  right: "m6 4 4 4-4 4", // i18n-ignore
  lock: "M4 7.5h8V13H4zM5.5 7.5V5.5a2.5 2.5 0 0 1 5 0v2", // i18n-ignore
  clock: "M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12zM8 4.5V8l2.5 1.5", // i18n-ignore
  x: "m4 4 8 8M12 4l-8 8", // i18n-ignore
};

export function RailIcon({ name, size = 16 }: { name: string; size?: number }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d={PATHS[name] ?? PATHS.cube} /></svg>
  );
}
