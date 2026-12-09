const icons = {
  route: '<circle cx="6" cy="18" r="2"/><path d="M9 18h6.5a3.5 3.5 0 0 0 0-7h-7a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="4" r="2"/>',
  map: '<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3V6Z"/><path d="M9 3v15M15 6v15"/>',
  chart: '<path d="M3 3v18h18M8 15v-3m5 3V7m5 8v-5"/>',
  history: '<path d="M3 12a9 9 0 1 0 2.7-6.4L3 8m0-5v5h5m4-1v5l3 2"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="m9.4 3-.7 2.3-2.2 1.3-2.4-.5-2 3.5 1.7 1.8v2.5l-1.7 1.8 2 3.5 2.4-.5 2.2 1.3.7 2.3h4.1l.7-2.3 2.2-1.3 2.4.5 2-3.5-1.7-1.8v-2.5l1.7-1.8-2-3.5-2.4.5-2.2-1.3-.7-2.3Z"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="m20 20-4-4"/>',
  pin: '<path d="M20 10c0 5-8 11-8 11s-8-6-8-11a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/>',
  radius: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2"/><path d="m14 10 4-4"/>',
  polygon: '<path d="m4 5 13-2 4 10-9 8-9-7Z"/><circle cx="4" cy="5" r="1"/><circle cx="17" cy="3" r="1"/><circle cx="21" cy="13" r="1"/><circle cx="12" cy="21" r="1"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',
  camera: '<path d="M3 6h4l2-2h6l2 2h4v13H3z"/><circle cx="12" cy="12" r="3"/>',
  activity: '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  target: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/>',
  warning: '<path d="M10.3 4.4 3.1 18A1.4 1.4 0 0 0 4.4 20h15.2a1.4 1.4 0 0 0 1.3-2L13.7 4.4a1.9 1.9 0 0 0-3.4 0ZM12 9v4m0 3h.01"/>',
  x: '<path d="m6 6 12 12M18 6 6 18"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/>',
};
export function icon(name) {
  return `<span class="icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${icons[name] ?? ""}</svg></span>`;
}
