// Paths use a 16-unit grid so small terminal marks do not depend on the system emoji font.
const paths = {
  pencil: '<path fill="#d1d1d1" d="M4.1 10.1 12.2 2l2.7 2.7-8.1 8.1zM3 11.2l2.7 2.7-4 1.2z"/>',
  row: '<path fill="none" stroke="#656565" stroke-width="1.35" stroke-linejoin="round" d="M1.5 1.5h13v13H7.8L1.5 8zM1.5 7.5h6.7v7"/>',
  header: '<path fill="#ddd" d="M1 1h14v14h-5V6H1z"/><path fill="#aaa" d="M1 8h7v7z"/>',
  bi: '<rect x=".9" y=".9" width="14.2" height="14.2" rx="1" fill="none" stroke="#989898" stroke-width="1.5"/><path fill="#ccc" fill-rule="evenodd" d="M3.5 4.5H7q3 0 1.3 3.2Q10.5 11.5 7 11.5H3.5zM5 6v1.2h1.5Q8 6.6 6.5 6zM5 8.6V10h1.7q1.5-.7 0-1.4zM9.5 4.5H13v1.3h-1v4.4h1v1.3H9.5v-1.3h1V5.8h-1z"/>',
  gear: '<path stroke="#aaa" stroke-width="3" fill="none" d="M8 0v3m0 10v3M0 8h3m10 0h3M2.3 2.3l2.2 2.2m7 7 2.2 2.2m0-11.4-2.2 2.2m-7 7-2.2 2.2"/><circle cx="8" cy="8" r="4" fill="none" stroke="#aaa" stroke-width="3"/>',
};

export function rvIcon(name: keyof typeof paths) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "rv-icon rv-icon-" + name);
  svg.innerHTML = paths[name];
  return svg;
}
